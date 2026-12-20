"""[Proposal module M2/M3] Modular document parser combining PyMuPDF, pdfplumber, and pluggable OCR."""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import openpyxl
import pdfplumber
import pymupdf
from pptx import Presentation
from PIL import Image, ImageDraw

from app.config import settings
from app.services.ocr_provider import OCRProvider, get_ocr_provider


class CorruptedDocumentError(ValueError):
    """Raised when an uploaded file cannot be parsed or fails integrity checks."""


@dataclass(slots=True)
class ParsedPage:
    """Extracted text, table grid, printed page label, and PNG render for one page."""

    pdf_page_index: int
    printed_page_label: str | None
    digital_text: str
    ocr_text: str
    combined_text: str
    char_count: int
    ocr_used: bool
    ocr_conf: float | None
    tables: list[list[list[str]]] = field(default_factory=list)
    ocr_lines: list[dict[str, Any]] = field(default_factory=list)
    png_bytes: bytes = b""
    page_width: float = 0.0
    page_height: float = 0.0


_PRINTED_PAGE_PATTERNS = (
    # "Page"/"Pg" must end the word ("PGIM INDIA" is a fund name, not page "IM").
    re.compile(r"(?:^|\s)(?:(?:Page|Pg)(?:\.|\b|(?=\d))|P\.)\s*([A-Za-z]-?\d+|\d+|[ivxlcdm]+)\b", re.IGNORECASE),
    re.compile(r"^\s*[-–|]?\s*([A-Z]-\d+|\d{1,4})\s*[-–|]?\s*$"),
)


def detect_printed_page_label(text: str) -> str | None:
    """Heuristically extract printed page numbers (e.g. 'F-12', 'Page 4') from headers/footers."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    if not lines:
        return None
    candidates = lines[:3] + lines[-3:]
    for line in reversed(candidates):
        if len(line) > 48:
            continue
        for pat in _PRINTED_PAGE_PATTERNS:
            m = pat.search(line)
            if m:
                # A bare number that recurs as its own line is a table cell (for example the anchor price
                # "127" repeated in every allocation row), never a page footer.
                if pat is _PRINTED_PAGE_PATTERNS[1] and sum(1 for ln in lines if ln == line) > 1:
                    continue
                return m.group(1).strip()
    return None


def _render_text_preview_png(title: str, text: str) -> bytes:
    """Create a legible PNG preview image for text/CSV/XLSX inputs so every page is visually inspectable."""
    img = Image.new("RGB", (1000, 700), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([(16, 16), (984, 684)], outline=(203, 213, 225), width=2)
    draw.text((32, 28), title[:110], fill=(15, 23, 42))
    y = 60
    for line in text.splitlines()[:34]:
        draw.text((32, y), line[:125], fill=(51, 65, 85))
        y += 18
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class DocumentParser:
    """Modular parser for digital PDFs, scanned PDFs/images, and structured CSV/TXT/XLSX."""

    def __init__(
        self,
        ocr_provider: OCRProvider | None = None,
        min_digital_chars_per_page: int = 40,
        digital_render_dpi: int = 150,
        ocr_render_dpi: int = 300,
    ) -> None:
        self.ocr_provider = ocr_provider or get_ocr_provider(settings.OCR_BACKEND)
        self.min_digital_chars = min_digital_chars_per_page
        self.digital_dpi = digital_render_dpi
        self.ocr_dpi = ocr_render_dpi

    def parse_bytes(
        self,
        file_name: str,
        content: bytes,
        allow_ocr: bool = True,
    ) -> list[ParsedPage]:
        """Validate and parse uploaded bytes into ordered `ParsedPage` entries."""
        if not content:
            raise CorruptedDocumentError("Uploaded file is empty (0 bytes).")

        ext = Path(file_name).suffix.lower()
        if ext == ".pdf":
            return self._parse_pdf(content, allow_ocr=allow_ocr)
        if ext in {".png", ".jpg", ".jpeg"}:
            return self._parse_image(file_name, content, allow_ocr=allow_ocr)
        if ext in {".csv", ".txt"}:
            return self._parse_delimited_or_text(file_name, content, is_csv=(ext == ".csv"))
        if ext == ".pptx":
            return self._parse_exposure_slides(file_name, content)
        if ext == ".xlsx":
            return self._parse_xlsx(file_name, content)
        raise CorruptedDocumentError(f"Unsupported file extension '{ext}'.")

    def _parse_pdf(self, content: bytes, allow_ocr: bool = True) -> list[ParsedPage]:
        if not content.lstrip()[:10].startswith(b"%PDF"):
            raise CorruptedDocumentError("File header is not a valid %PDF document.")

        try:
            fitz_doc = pymupdf.open(stream=content, filetype="pdf")
        except Exception as exc:
            raise CorruptedDocumentError(f"PyMuPDF could not open PDF: {exc}") from exc

        if fitz_doc.needs_pass:
            fitz_doc.close()
            raise CorruptedDocumentError("Encrypted password-protected PDFs are not supported without unlocking.")

        if fitz_doc.page_count == 0:
            fitz_doc.close()
            raise CorruptedDocumentError("PDF contains 0 pages.")

        plumber_tables_by_page: dict[int, list[list[list[str]]]] = {}
        try:
            with pdfplumber.open(io.BytesIO(content)) as pdf_plumb:
                for idx, p_page in enumerate(pdf_plumb.pages, start=1):
                    raw_tables = p_page.extract_tables() or []
                    cleaned_tables: list[list[list[str]]] = []
                    for tbl in raw_tables:
                        cleaned_rows = [
                            [("" if cell is None else str(cell).replace("\n", " ").strip()) for cell in row]
                            for row in tbl
                            if any(cell is not None and str(cell).strip() for cell in row)
                        ]
                        if cleaned_rows:
                            cleaned_tables.append(cleaned_rows)
                    plumber_tables_by_page[idx] = cleaned_tables
                    p_page.close()  # Release per-page layout caches on long prospectuses.
        except Exception as exc:
            fitz_doc.close()
            raise CorruptedDocumentError(f"pdfplumber validation failed: {exc}") from exc

        pages: list[ParsedPage] = []
        try:
            for idx in range(fitz_doc.page_count):
                page_num = idx + 1
                page = fitz_doc.load_page(idx)
                digital_text = (page.get_text("text") or "").strip()
                tables = plumber_tables_by_page.get(page_num, [])

                # Some scanned adverts carry a corrupt font layer made of control bytes.
                digital_text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", digital_text).strip()
                is_scanned = len(digital_text) < self.min_digital_chars
                render_dpi = self.ocr_dpi if is_scanned else self.digital_dpi
                # Bound pixel memory for full broadsheet newspaper pages.
                scale = min(render_dpi / 72.0, 4200 / max(page.rect.width, page.rect.height))
                pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
                png_bytes = pix.tobytes("png")

                ocr_used = False
                ocr_conf: float | None = None
                ocr_text = ""
                ocr_lines: list[dict[str, Any]] = []

                if is_scanned and allow_ocr and self.ocr_provider.is_available():
                    ocr_res = self.ocr_provider.extract_text(png_bytes)
                    ocr_used = True
                    ocr_conf = ocr_res.confidence
                    ocr_text = ocr_res.text
                    ocr_lines = ocr_res.lines

                combined_text = digital_text
                if ocr_used and ocr_text:
                    combined_text = f"{digital_text}\n{ocr_text}".strip() if digital_text else ocr_text

                printed_label = detect_printed_page_label(combined_text)

                # Append flattened table lines so verbatim quotes also match stitched table cells cleanly
                if tables:
                    table_text_lines = [
                        " | ".join(cell for cell in row if cell)
                        for tbl in tables
                        for row in tbl
                    ]
                    table_block = "\n".join(ln for ln in table_text_lines if ln.strip())
                    if table_block and table_block not in combined_text:
                        combined_text = f"{combined_text}\n{table_block}".strip() if combined_text else table_block

                pages.append(
                    ParsedPage(
                        pdf_page_index=page_num,
                        printed_page_label=printed_label,
                        digital_text=digital_text,
                        ocr_text=ocr_text,
                        combined_text=combined_text,
                        char_count=len(combined_text),
                        ocr_used=ocr_used,
                        ocr_conf=ocr_conf,
                        tables=tables,
                        ocr_lines=ocr_lines,
                        png_bytes=png_bytes,
                        page_width=float(page.rect.width),
                        page_height=float(page.rect.height),
                    )
                )
        finally:
            fitz_doc.close()
        return pages

    def _parse_image(self, file_name: str, content: bytes, allow_ocr: bool = True) -> list[ParsedPage]:
        try:
            with Image.open(io.BytesIO(content)) as img:
                img.verify()
            with Image.open(io.BytesIO(content)) as img2:
                rgb = img2.convert("RGB")
                width, height = rgb.size
                buf = io.BytesIO()
                rgb.save(buf, format="PNG")
                png_bytes = buf.getvalue()
        except Exception as exc:
            raise CorruptedDocumentError(f"Invalid or corrupted image '{file_name}': {exc}") from exc

        ocr_used = False
        ocr_conf: float | None = None
        ocr_text = ""
        ocr_lines: list[dict[str, Any]] = []
        if allow_ocr and self.ocr_provider.is_available():
            ocr_res = self.ocr_provider.extract_text(png_bytes)
            ocr_used = True
            ocr_conf = ocr_res.confidence
            ocr_text = ocr_res.text
            ocr_lines = ocr_res.lines

        return [
            ParsedPage(
                pdf_page_index=1,
                printed_page_label=detect_printed_page_label(ocr_text) or "IMG-1",
                digital_text="",
                ocr_text=ocr_text,
                combined_text=ocr_text,
                char_count=len(ocr_text),
                ocr_used=ocr_used,
                ocr_conf=ocr_conf,
                tables=[],
                ocr_lines=ocr_lines,
                png_bytes=png_bytes,
                page_width=float(width),
                page_height=float(height),
            )
        ]

    def _parse_delimited_or_text(self, file_name: str, content: bytes, is_csv: bool) -> list[ParsedPage]:
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError:
            try:
                text = content.decode("latin-1")
            except Exception as exc:
                raise CorruptedDocumentError(f"Could not decode text file '{file_name}': {exc}") from exc

        if not text.strip():
            raise CorruptedDocumentError(f"Text file '{file_name}' has no non-whitespace content.")

        tables: list[list[list[str]]] = []
        if is_csv:
            rows = [
                [cell.strip() for cell in row]
                for row in csv.reader(io.StringIO(text))
                if any(cell.strip() for cell in row)
            ]
            if rows:
                tables.append(rows)

        preview_png = _render_text_preview_png(f"AUditor Local Text View: {file_name}", text)
        return [
            ParsedPage(
                pdf_page_index=1,
                printed_page_label="1",
                digital_text=text.strip(),
                ocr_text="",
                combined_text=text.strip(),
                char_count=len(text.strip()),
                ocr_used=False,
                ocr_conf=None,
                tables=tables,
                png_bytes=preview_png,
                page_width=1000.0,
                page_height=700.0,
            )
        ]

    def _parse_exposure_slides(self, file_name: str, content: bytes) -> list[ParsedPage]:
        """Index editable slide text and tables locally, retaining original slide numbers."""
        pages = []
        try:
            deck = Presentation(io.BytesIO(content))
            for index, slide in enumerate(deck.slides, start=1):
                lines = []
                tables = []
                for shape in slide.shapes:
                    if shape.has_text_frame and shape.text.strip():
                        lines.append(shape.text.strip())
                    if shape.has_table:
                        rows = [[cell.text.strip() for cell in row.cells] for row in shape.table.rows]
                        tables.append(rows)
                        lines.extend(" | ".join(row) for row in rows)
                text = "\n".join(lines)
                if text.strip():
                    pages.append(ParsedPage(
                        pdf_page_index=index, printed_page_label=f"Slide {index}",
                        digital_text=text, combined_text=text, char_count=len(text),
                        ocr_text="", ocr_used=False, ocr_conf=None, tables=tables,
                        png_bytes=_render_text_preview_png(f"Slide {index} - text preview", text),
                        page_width=1000, page_height=700,
                    ))
        except Exception as exc:
            raise CorruptedDocumentError(f"Could not read exposure slides in {file_name}.") from exc
        if not pages:
            raise CorruptedDocumentError("No editable slide text or tables found. Upload a PDF for OCR.")
        return pages

    def _parse_xlsx(self, file_name: str, content: bytes) -> list[ParsedPage]:
        try:
            wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True, read_only=True)
        except Exception as exc:
            raise CorruptedDocumentError(f"Invalid Excel workbook '{file_name}': {exc}") from exc

        pages: list[ParsedPage] = []
        try:
            for idx, sheet_name in enumerate(wb.sheetnames, start=1):
                ws = wb[sheet_name]
                rows: list[list[str]] = []
                lines: list[str] = [f"[Sheet: {sheet_name}]"]
                for row in ws.iter_rows(values_only=True):
                    str_row = ["" if v is None else str(v).strip() for v in row]
                    if any(str_row):
                        rows.append(str_row)
                        lines.append(" | ".join(c for c in str_row if c))
                combined = "\n".join(lines)
                pages.append(
                    ParsedPage(
                        pdf_page_index=idx,
                        printed_page_label=sheet_name[:32],
                        digital_text=combined,
                        ocr_text="",
                        combined_text=combined,
                        char_count=len(combined),
                        ocr_used=False,
                        ocr_conf=None,
                        tables=[rows] if rows else [],
                        png_bytes=_render_text_preview_png(f"Workbook {file_name} :: {sheet_name}", combined),
                        page_width=1000.0,
                        page_height=700.0,
                    )
                )
        finally:
            wb.close()
        return pages
