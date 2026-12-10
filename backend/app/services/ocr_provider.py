"""Modular OCR provider abstraction for TraceNote.

Supports RapidOCR (ONNX Runtime) on Python 3.13+ by default while keeping
Tesseract and PaddleOCR pluggable via a shared interface.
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
    """Modular placeholder for Tesseract OCR fallback (CLI + pytesseract)."""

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
            text = pytesseract.image_to_string(img)
        return OCRResult(
            text=text.strip(),
            confidence=0.75 if text.strip() else 0.0,
            lines=[],
            provider=self.name,
        )


class PaddleOCRProvider(OCRProvider):
    """Modular placeholder for PaddleOCR (future optional engine)."""

    name = "paddleocr"

    def is_available(self) -> bool:
        return importlib.util.find_spec("paddleocr") is not None

    def extract_text(self, image_bytes: bytes) -> OCRResult:
        raise NotImplementedError(
            "PaddleOCR adapter stub is reserved for optional Phase 2+ GPU/CPU setups."
        )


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


# --- GAP-10 (Unit 4B): strictly guarded external Vision fallback -------------------------------
# Vision is OFF by default. `is_enabled()` is the single source of truth for whether any external
# call may be made; the extraction route additionally restricts eligibility to PUBLIC_FILING
# PRICE_BAND_AD documents BEFORE this provider is ever consulted. In CI/pytest the provider (or
# `get_vision_provider`) is monkeypatched so no real network egress occurs.
class VisionFallbackProvider:
    """External multimodal (Vision) OCR adapter, disabled unless explicitly configured."""

    name = "vision_external"

    def is_enabled(self) -> bool:
        from app.config import settings

        provider = (settings.LLM_PROVIDER or "offline").strip().lower()
        if provider == "offline" or not settings.VISION_FALLBACK_ENABLED:
            return False
        # Require the matching credential for the configured external provider.
        if provider in {"gemini"}:
            return bool(settings.GEMINI_API_KEY.strip())
        if provider in {"openai_compat"}:
            return bool(settings.OPENAI_API_KEY.strip())
        return False

    def run_vision_ocr(self, image_bytes: bytes, *, mime: str = "image/png") -> OCRResult:
        """Run external vision OCR on an eligible public-ad crop.

        Raises RuntimeError when not enabled so the route never performs egress in offline mode.
        The concrete provider SDK call is intentionally left unimplemented here; it is supplied by an
        explicitly configured deployment (and mocked in tests). This keeps the default build fully
        offline with zero outbound calls.
        """
        if not self.is_enabled():
            raise RuntimeError("Vision fallback is disabled; no external call is permitted.")
        raise NotImplementedError(
            "External Vision provider SDK is not wired in this offline build. Configure an approved "
            "provider deployment to enable PUBLIC_FILING price-band-ad vision extraction."
        )


def get_vision_provider() -> VisionFallbackProvider:
    """Return the guarded Vision fallback provider (disabled by default)."""
    return VisionFallbackProvider()
