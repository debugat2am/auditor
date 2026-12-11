"""Office document automation bridge for DOCX->PDF and Excel recalculation.

Uses native Microsoft Word and Excel COM automation via `pywin32` on Windows,
and keeps LibreOffice headless conversion available as a non-Windows/Docker
optional fallback.
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from app.services.libreoffice_uno import find_uno_python, run_uno_export_script


class OfficeBridge(ABC):
    """Abstract interface for Office conversion and formula recalculation."""

    name: str = "base"

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if this Office backend can execute in the current host."""

    @abstractmethod
    def convert_docx_to_pdf(self, docx_path: Path, pdf_path: Path) -> Path:
        """Convert a generated IC Note DOCX file to a formatted PDF."""

    @abstractmethod
    def recalculate_workbook(self, xlsx_path: Path) -> Path:
        """Force full Excel formula recalculation so cached cell values exist."""

    def describe(self) -> dict[str, Any]:
        """Return capability details for diagnostics and health reporting."""
        return {"backend": self.name, "available": self.is_available()}


class OfficeCOMBridge(OfficeBridge):
    """Native Windows COM automation via Microsoft Word & Excel (`pywin32`)."""

    name = "com"

    @staticmethod
    def _has_com_progid(prog_id: str) -> bool:
        if sys.platform != "win32":
            return False
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, prog_id):
                return True
        except OSError:
            return False

    def is_available(self) -> bool:
        if sys.platform != "win32":
            return False
        if importlib.util.find_spec("win32com") is None:
            return False
        return self._has_com_progid("Word.Application") and self._has_com_progid("Excel.Application")

    def describe(self) -> dict[str, Any]:
        return {
            "backend": self.name,
            "available": self.is_available(),
            "pywin32_installed": importlib.util.find_spec("win32com") is not None,
            "word_registered": self._has_com_progid("Word.Application"),
            "excel_registered": self._has_com_progid("Excel.Application"),
        }

    def convert_docx_to_pdf(self, docx_path: Path, pdf_path: Path) -> Path:
        if not self.is_available():
            raise RuntimeError("Microsoft Word COM automation is unavailable on this host.")

        src = str(docx_path.resolve())
        dst = str(pdf_path.resolve())
        pdf_path.resolve().parent.mkdir(parents=True, exist_ok=True)

        script = (
            "import sys, pythoncom, win32com.client\n"
            "src, dst = sys.argv[1], sys.argv[2]\n"
            "pythoncom.CoInitialize()\n"
            "word = doc = None\n"
            "try:\n"
            "    word = win32com.client.DispatchEx('Word.Application')\n"
            "    word.Visible = False\n"
            "    word.DisplayAlerts = 0\n"
            "    doc = word.Documents.Open(src, ReadOnly=False)\n"
            "    doc.Repaginate()\n"
            "    doc.Fields.Update()\n"
            "    for toc in doc.TablesOfContents:\n"
            "        toc.Update()\n"
            "    for sec in doc.Sections:\n"
            "        for hdr in sec.Headers:\n"
            "            hdr.Range.Fields.Update()\n"
            "        for ftr in sec.Footers:\n"
            "            ftr.Range.Fields.Update()\n"
            "    doc.Repaginate()\n"
            "    for toc in doc.TablesOfContents:\n"
            "        toc.Update()\n"
            "    doc.Save()\n"
            "    doc.ExportAsFixedFormat(OutputFileName=dst, ExportFormat=17, OpenAfterExport=False, "
            "OptimizeFor=0, Range=0, Item=0, IncludeDocProps=True, KeepIRM=True, "
            "CreateBookmarks=1, DocStructureTags=True, BitmapMissingFonts=True, UseISO19005_1=False)\n"
            "finally:\n"
            "    try:\n"
            "        if doc is not None: doc.Close(False)\n"
            "    except Exception: pass\n"
            "    try:\n"
            "        if word is not None: word.Quit()\n"
            "    except Exception: pass\n"
            "    doc = word = None\n"
            "    pythoncom.CoUninitialize()\n"
        )
        subprocess.run([sys.executable, "-c", script, src, dst], check=True, capture_output=True, text=True, timeout=120)
        return Path(dst)

    def recalculate_workbook(self, xlsx_path: Path) -> Path:
        if not self.is_available():
            raise RuntimeError("Microsoft Excel COM automation is unavailable on this host.")

        target = str(xlsx_path.resolve())
        script = (
            "import sys, pythoncom, win32com.client\n"
            "target = sys.argv[1]\n"
            "pythoncom.CoInitialize()\n"
            "excel = wb = None\n"
            "try:\n"
            "    excel = win32com.client.DispatchEx('Excel.Application')\n"
            "    excel.Visible = False\n"
            "    excel.DisplayAlerts = False\n"
            "    wb = excel.Workbooks.Open(target)\n"
            "    wb.ForceFullCalculation = True\n"
            "    excel.CalculateFullRebuild()\n"
            "    wb.Save()\n"
            "finally:\n"
            "    try:\n"
            "        if wb is not None: wb.Close(SaveChanges=False)\n"
            "    except Exception: pass\n"
            "    try:\n"
            "        if excel is not None: excel.Quit()\n"
            "    except Exception: pass\n"
            "    wb = excel = None\n"
            "    pythoncom.CoUninitialize()\n"
        )
        subprocess.run([sys.executable, "-c", script, target], check=True, capture_output=True, text=True, timeout=120)
        return Path(target)


class LibreOfficeBridge(OfficeBridge):
    """Optional LibreOffice (`soffice`) bridge for Linux/Docker environments."""

    name = "libreoffice"

    def __init__(self) -> None:
        # Records which DOCX->PDF path ran last: "uno_toc_refresh" or "convert_to_fallback".
        self.last_pdf_method: str | None = None
        self.last_pdf_fallback_reason: str | None = None

    @staticmethod
    def _find_binary() -> str | None:
        from app.config import settings

        if settings.SOFFICE_PATH and Path(settings.SOFFICE_PATH).exists():
            return settings.SOFFICE_PATH
        return shutil.which("soffice") or shutil.which("libreoffice")

    def is_available(self) -> bool:
        return self._find_binary() is not None

    def _find_uno_python(self) -> str | None:
        """Interpreter that can `import uno` (see libreoffice_uno.find_uno_python), or None."""
        return find_uno_python(self._find_binary())

    def describe(self) -> dict[str, Any]:
        binary = self._find_binary()
        return {
            "backend": self.name,
            "available": binary is not None,
            "binary": binary,
            "uno_toc_refresh_available": binary is not None and self._find_uno_python() is not None,
        }

    @staticmethod
    def _profile_arg(profile_dir: Path) -> str:
        return f"-env:UserInstallation={profile_dir.resolve().as_uri()}"

    def convert_docx_to_pdf(self, docx_path: Path, pdf_path: Path) -> Path:
        """DOCX -> PDF with TOC/index and field refresh via UNO; `--convert-to` only as a fallback.

        `soffice --convert-to pdf` renders cached field results and never rebuilds a Table of Contents, so
        the UNO path is preferred. When no UNO-capable interpreter exists, or the UNO export fails, the
        previous `--convert-to` method runs instead; the exporter then validates the PDF and reports an
        un-refreshed TOC honestly (never as PASS).
        """
        import tempfile

        binary = self._find_binary()
        if not binary:
            raise RuntimeError("LibreOffice (`soffice`) is not installed.")
        out_dir = pdf_path.resolve().parent
        out_dir.mkdir(parents=True, exist_ok=True)

        uno_python = self._find_uno_python()
        if uno_python:
            try:
                with tempfile.TemporaryDirectory(prefix="lo_uno_profile_") as tmp_profile:
                    if pdf_path.exists():
                        pdf_path.unlink()
                    run_uno_export_script(
                        uno_python,
                        [binary, str(docx_path.resolve()), str(pdf_path.resolve()),
                         Path(tmp_profile).resolve().as_uri()],
                    )
                if pdf_path.exists() and pdf_path.stat().st_size > 0:
                    self.last_pdf_method = "uno_toc_refresh"
                    self.last_pdf_fallback_reason = None
                    return pdf_path.resolve()
                self.last_pdf_fallback_reason = "UNO export produced no PDF"
            except Exception as exc:  # fall back to the previous method; validation reports the outcome
                detail = getattr(exc, "stderr", "") or str(exc)
                self.last_pdf_fallback_reason = f"UNO export failed: {str(detail).strip()[-300:]}"
        else:
            self.last_pdf_fallback_reason = "No UNO-capable Python interpreter found (python3-uno absent)"

        self.last_pdf_method = "convert_to_fallback"
        with tempfile.TemporaryDirectory(prefix="lo_profile_") as tmp_profile:
            subprocess.run(
                [
                    binary,
                    "--headless",
                    "--norestore",
                    "--nodefault",
                    "--nofirststartwizard",
                    self._profile_arg(Path(tmp_profile)),
                    "--convert-to",
                    "pdf",
                    "--outdir",
                    str(out_dir),
                    str(docx_path),
                ],
                check=True,
                capture_output=True,
                text=True,
                timeout=120,
            )
        expected = out_dir / f"{docx_path.stem}.pdf"
        if expected != pdf_path.resolve() and expected.exists():
            expected.replace(pdf_path.resolve())
        return pdf_path.resolve()

    def recalculate_workbook(self, xlsx_path: Path) -> Path:
        import shutil
        import tempfile

        binary = self._find_binary()
        if not binary:
            raise RuntimeError("LibreOffice (`soffice`) is not installed.")
        target = xlsx_path.resolve()
        # Convert into an isolated staging directory so headless LibreOffice writes
        # evaluated cached values cleanly without colliding with target or user profile locks.
        with tempfile.TemporaryDirectory(prefix="lo_calc_") as tmp_dir:
            tmp_root = Path(tmp_dir)
            out_dir = tmp_root / "out"
            out_dir.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                [
                    binary,
                    "--headless",
                    "--norestore",
                    "--nodefault",
                    "--nofirststartwizard",
                    self._profile_arg(tmp_root / "profile"),
                    "--convert-to",
                    "xlsx",
                    "--outdir",
                    str(out_dir),
                    str(target),
                ],
                check=True,
                capture_output=True,
                text=True,
                timeout=120,
            )
            converted = out_dir / target.name
            if not converted.exists():
                raise RuntimeError(f"LibreOffice did not produce recalculated workbook at {converted}")
            shutil.copy2(converted, target)
        return target


class UnavailableOfficeBridge(OfficeBridge):
    """Fallback indicator returned only when neither COM nor LibreOffice exists."""

    name = "none"

    def is_available(self) -> bool:
        return False

    def convert_docx_to_pdf(self, docx_path: Path, pdf_path: Path) -> Path:
        raise RuntimeError("No Office backend (Windows COM or LibreOffice) is available.")

    def recalculate_workbook(self, xlsx_path: Path) -> Path:
        raise RuntimeError("No Office backend (Windows COM or LibreOffice) is available.")


def get_office_bridge(preferred: str = "auto") -> OfficeBridge:
    """Select the active Office automation bridge based on configuration and host."""
    com_bridge = OfficeCOMBridge()
    lo_bridge = LibreOfficeBridge()
    pref = preferred.lower().strip()

    if pref in {"com", "com_win32"}:
        return com_bridge
    if pref == "libreoffice":
        return lo_bridge
    if pref == "none":
        return UnavailableOfficeBridge()

    if sys.platform == "win32" and com_bridge.is_available():
        return com_bridge
    if lo_bridge.is_available():
        return lo_bridge
    if com_bridge.is_available():
        return com_bridge
    return UnavailableOfficeBridge()


def probe_office_backend(preferred: str = "auto") -> dict[str, Any]:
    """Return non-blocking diagnostic probe across Windows COM and LibreOffice."""
    com_info = OfficeCOMBridge().describe()
    lo_info = LibreOfficeBridge().describe()
    active = get_office_bridge(preferred=preferred)
    return {
        "preferred": preferred,
        "selected": active.name if active.is_available() else "none",
        "com": com_info,
        "libreoffice": lo_info,
    }
