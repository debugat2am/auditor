"""[Proposal module M2/M3] Modular OCR provider abstraction for AUditor.

Engine order (M2/M3): RapidOCR (ONNX Runtime, primary) -> Tesseract
(pytesseract fallback) -> PaddleOCR (optional, only if installed).
Runs on Python 3.12 (rapidocr-onnxruntime has no Python 3.13 wheels).
"""

from __future__ import annotations

import importlib.util
import io
import platform
import shutil
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class OCRResult:
    """Normalized OCR extraction result for a page or cropped region."""

    text: str
    confidence: float
    lines: list[dict[str, Any]] = field(default_factory=list)
    provider: str = "none"


class OCRProvider(ABC):
    """Base interface that every OCR engine adapter must implement."""

    name: str = "base"

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if the provider runtime dependencies are usable."""

    @abstractmethod
    def extract_text(self, image_bytes: bytes) -> OCRResult:
        """Extract ordered text and mean confidence from PNG/JPEG bytes."""

    def get_status(self) -> dict[str, Any]:
        """Return diagnostic availability status without raising."""
        return {
            "provider": self.name,
            "available": self.is_available(),
            "python_version": platform.python_version(),
        }


class RapidOCRProvider(OCRProvider):
    """ONNX-based RapidOCR provider (CPU-only, no PyTorch required)."""

    name = "rapidocr"

    def __init__(self) -> None:
        self._engine: Any | None = None
        self._init_error: str | None = None

    def is_available(self) -> bool:
        return (
            importlib.util.find_spec("rapidocr_onnxruntime") is not None
            and importlib.util.find_spec("onnxruntime") is not None
        )

    def _get_engine(self) -> Any:
        if self._engine is None:
            try:
                from rapidocr_onnxruntime import RapidOCR

                self._engine = RapidOCR()
            except Exception as exc:  # pragma: no cover - runtime safety
                self._init_error = str(exc)
                raise RuntimeError(f"RapidOCR initialization failed: {exc}") from exc
        return self._engine

    def extract_text(self, image_bytes: bytes) -> OCRResult:
        from PIL import Image
        import numpy as np

        engine = self._get_engine()
        with Image.open(io.BytesIO(image_bytes)) as img:
            rgb_array = np.array(img.convert("RGB"))

        result, _elapse = engine(rgb_array)
        if not result:
            return OCRResult(text="", confidence=0.0, lines=[], provider=self.name)

        lines: list[dict[str, Any]] = []
        confidences: list[float] = []
        texts: list[str] = []
        for item in result:
            box, text_val, score = item[0], str(item[1]), float(item[2])
            lines.append({"bbox": box, "text": text_val, "confidence": round(score, 4)})
            texts.append(text_val)
            confidences.append(score)

        mean_conf = round(sum(confidences) / len(confidences), 4) if confidences else 0.0
        return OCRResult(
            text="\n".join(texts),
            confidence=mean_conf,
            lines=lines,
            provider=self.name,
        )


class TesseractProvider(OCRProvider):
    """Tesseract OCR fallback (CLI binary + pytesseract)."""

    name = "tesseract"

    @staticmethod
    def _find_binary() -> str | None:
        from app.config import settings

        if settings.TESSERACT_CMD and shutil.which(settings.TESSERACT_CMD):
            return settings.TESSERACT_CMD
        return shutil.which("tesseract")

    def is_available(self) -> bool:
        return (
            self._find_binary() is not None
            and importlib.util.find_spec("pytesseract") is not None
        )

    def extract_text(self, image_bytes: bytes) -> OCRResult:
        if not self.is_available():
            raise RuntimeError("Tesseract binary or pytesseract is not installed.")
        import pytesseract
        from PIL import Image

        with Image.open(io.BytesIO(image_bytes)) as img:
            pytesseract.pytesseract.tesseract_cmd = self._find_binary() or "tesseract"
            text = pytesseract.image_to_string(img)
        return OCRResult(
            text=text.strip(),
            confidence=0.75 if text.strip() else 0.0,
            lines=[],
            provider=self.name,
        )


class PaddleOCRProvider(OCRProvider):
    """Optional PaddleOCR adapter; usable only when `paddleocr` is installed."""

    name = "paddleocr"

    def __init__(self) -> None:
        self._engine: Any | None = None

    def is_available(self) -> bool:
        return (
            importlib.util.find_spec("paddleocr") is not None
            and importlib.util.find_spec("paddle") is not None
        )

    def extract_text(self, image_bytes: bytes) -> OCRResult:
        if not self.is_available():
            raise RuntimeError("PaddleOCR is not installed (optional engine).")
        import numpy as np
        from PIL import Image

        if self._engine is None:
            from paddleocr import PaddleOCR

            self._engine = PaddleOCR(use_angle_cls=True, lang="en", show_log=False)
        with Image.open(io.BytesIO(image_bytes)) as img:
            arr = np.array(img.convert("RGB"))
        raw = self._engine.ocr(arr, cls=True)
        lines: list[dict[str, Any]] = []
        texts: list[str] = []
        confs: list[float] = []
        for page in raw or []:
            for item in page or []:
                box, (txt, score) = item[0], item[1]
                lines.append({"bbox": box, "text": str(txt), "confidence": round(float(score), 4)})
                texts.append(str(txt))
                confs.append(float(score))
        mean_conf = round(sum(confs) / len(confs), 4) if confs else 0.0
        return OCRResult(text="\n".join(texts), confidence=mean_conf, lines=lines, provider=self.name)


def get_ocr_provider(preferred: str = "auto") -> OCRProvider:
    """Resolve an OCR provider according to preference and availability."""
    candidates: dict[str, OCRProvider] = {
        "rapidocr": RapidOCRProvider(),
        "tesseract": TesseractProvider(),
        "paddleocr": PaddleOCRProvider(),
    }
    pref = preferred.lower().strip()
    if pref in candidates and candidates[pref].is_available():
        return candidates[pref]

    for key in ("rapidocr", "tesseract", "paddleocr"):
        if candidates[key].is_available():
            return candidates[key]

    return RapidOCRProvider()


def get_alternate_ocr_provider(current: str) -> OCRProvider | None:
    """Return an available OCR engine different from `current` (for Re-OCR)."""
    for key, prov in (
        ("rapidocr", RapidOCRProvider()),
        ("tesseract", TesseractProvider()),
        ("paddleocr", PaddleOCRProvider()),
    ):
        if key != current and prov.is_available():
            return prov
    return None


def probe_ocr_providers(preferred: str = "auto") -> dict[str, Any]:
    """Inspect all registered OCR providers for `/api/health` diagnostics."""
    providers = [RapidOCRProvider(), TesseractProvider(), PaddleOCRProvider()]
    selected = get_ocr_provider(preferred=preferred)
    return {
        "selected": selected.name if selected.is_available() else "none",
        "preferred": preferred,
        "python_version": platform.python_version(),
        "providers": {p.name: p.is_available() for p in providers},
    }
