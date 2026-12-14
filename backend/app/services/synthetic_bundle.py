"""Reusable synthetic IPO multi-document fixture generator for testing and demos.

All generated files are prominently labeled as SYNTHETIC TEST FIXTURES
(never Tonbo Imaging or AU Small Finance Bank real data).
"""

from __future__ import annotations

import io
from dataclasses import dataclass

import pymupdf
from PIL import Image, ImageDraw, ImageFont


@dataclass(frozen=True, slots=True)
class SyntheticDocSpec:
    file_name: str
    doc_type: str
    confidentiality: str
    version_dt: str
    content: bytes


def _draw_vector_table(
    page: pymupdf.Page,
    x0: float,
    y0: float,
    col_widths: list[float],
    row_height: float,
    rows: list[list[str]],
) -> float:
    """Draw a real ruled vector table so `pdfplumber.extract_tables()` extracts it cleanly."""
    cur_y = y0
    for r_idx, row in enumerate(rows):
        cur_x = x0
        for c_idx, w in enumerate(col_widths):
            rect = pymupdf.Rect(cur_x, cur_y, cur_x + w, cur_y + row_height)
            page.draw_rect(rect, color=(0.2, 0.2, 0.2), fill=(0.95, 0.95, 0.95) if r_idx == 0 else None, width=0.8)
            txt = row[c_idx] if c_idx < len(row) else ""
            page.insert_text((cur_x + 5, cur_y + 14), txt, fontsize=9, color=(0, 0, 0))
            cur_x += w
        cur_y += row_height
    return cur_y


def _build_text_pdf(
    pages_lines: list[list[str]],
    table_on_page_2: list[list[str]] | None = None,
) -> bytes:
    doc = pymupdf.open()
    for p_idx, page_lines in enumerate(pages_lines, start=1):
        page = doc.new_page(width=595, height=842)
        y = 50
        for line in page_lines:
            font_size = 11.5 if line.startswith("===") else 9.5
            page.insert_text((42, y), line, fontsize=font_size, color=(0, 0, 0))
            y += 18 if font_size > 10 else 15
        if p_idx == 2 and table_on_page_2:
            _draw_vector_table(
                page=page,
                x0=42,
                y0=y + 8,
                col_widths=[210, 95, 95, 95],
                row_height=22,
                rows=table_on_page_2,
            )
            page.insert_text((42, 795), "Page F-1", fontsize=9.5, color=(0, 0, 0))
    data = doc.tobytes()
    doc.close()
    return data


def _build_scanned_pdf_from_lines(lines: list[str]) -> bytes:
    """Render text strictly into a raster image PDF (0 embedded digital characters)."""
    img = Image.new("RGB", (1400, 900), color=(252, 251, 247))
    draw = ImageDraw.Draw(img)
    draw.rectangle([(36, 36), (1364, 864)], outline=(30, 30, 30), width=3)
    try:
        font_title = ImageFont.load_default(size=30)
        font_body = ImageFont.load_default(size=26)
    except TypeError:  # pragma: no cover
        font_title = ImageFont.load_default()
        font_body = ImageFont.load_default()

    y = 70
    for idx, line in enumerate(lines):
        draw.text((70, y), line, fill=(10, 10, 10), font=font_title if idx == 0 else font_body)
        y += 72 if idx == 0 else 58

    img_buf = io.BytesIO()
    img.save(img_buf, format="PNG")
    png_bytes = img_buf.getvalue()

    pdf = pymupdf.open()
    page = pdf.new_page(width=595, height=382)
    page.insert_image(page.rect, stream=png_bytes)
    out = pdf.tobytes()
    pdf.close()
    return out


def generate_synthetic_demo_bundle(issuer_name: str = "Synthetic Aero Optics Ltd (DEMO)") -> list[SyntheticDocSpec]:
    """Generate a realistic 5-document multi-format test bundle (zero Tonbo facts)."""
    fin_table = [
        ["Metric (INR Million)", "FY24", "FY25", "FY26"],
        ["Revenue from Operations", "1850.00", "2420.00", "3100.00"],
        ["EBITDA", "370.00", "510.00", "680.00"],
        ["Profit After Tax", "210.00", "315.00", "420.00"],
        ["Net Worth", "1180.00", "1520.00", "1950.00"],
        ["Total Debt", "310.00", "275.00", "240.00"],
        ["Cash and Equivalents", "140.00", "225.00", "310.00"],
    ]

    rhp_pdf = _build_text_pdf(
        pages_lines=[
            [
                f"=== SYNTHETIC TEST RHP — {issuer_name} (NOT REAL TONBO DATA) ===",
                f"Issuer Legal Name: {issuer_name}",
                "CIN: U31909KA2018PLC099999",
                "Sector / Industry: Synthetic Defence Electro-Optics Testing",
                "IPO Segment: MAINBOARD",
                "Issue Mode: MIXED (FRESH + OFS)",
                "Face Value: INR 10 per equity share",
                "Promoters: Synth Promoter Holdings Pvt Ltd",
                "Product Lines: Synthetic gimbal payloads and optical test modules",
                "Registered Office: Plot 99, Synthetic Tech Park, Bengaluru 560001",
                "Floor Price: [•]",
                "Cap Price: [•]",
                "Total Offer Shares: 12000000 shares",
                "Fresh Issue Shares: 8000000 shares",
                "Offer for Sale Shares: 4000000 shares",
                "Pre-Issue Equity Shares: 42000000 shares",
                "Post-Issue Total Shares: 50000000 shares",
                "BRLMs: Synthetic Capital Advisors Ltd",
                "Registrar to the Offer: Synthetic Link Registrar Pvt Ltd",
                "Page 1",
            ],
            [
                "=== Restated Financial Information (CONSOLIDATED) ===",
                "Accounting Basis: CONSOLIDATED",
                "Fiscal Periods: FY24, FY25, FY26",
                "All amounts in INR Million unless stated otherwise",
                "Basic EPS: INR 9.80",
                "RoNW: 21.54%",
                "ROCE: 24.10%",
                "Debt-to-Equity: 0.12x",
                "Peer P/E Ratio: 42.5x",
            ],
            [
                "=== Objects of the Offer, Risk Factors & Credit Rating ===",
                "Objects of the Offer: Synthetic R&D facility expansion and working capital",
                "Objects Total Amount: 176.00 INR Crore",
                "Top Risk Factors: Revenue concentration in top 3 institutional customers (68% in FY26)",
                "Material Litigations: 2 minor tax matters totaling INR 1.40 Crore",
                "Credit Rating: Issuer SYNTHETIC BBB+ (Stable)",
                "Rating Agency / Outlook: SynthRating Agency / Stable",
                "Page 42",
            ],
        ],
        table_on_page_2=fin_table,
    )

    # Scanned raster-only Price Band Ad (0 embedded chars -> forces RapidOCR!)
    price_band_scanned_pdf = _build_scanned_pdf_from_lines(
        [
            "SYNTHETIC FE PRICE BAND AD - NOT REAL DATA",
            f"Issuer Legal Name: {issuer_name}",
            "Price Band: Rs. 210 to Rs. 220",
            "Bid Lot Size: 65 shares",
            "Bid Opening Date: 2026-10-12",
            "Bid Closing Date: 2026-10-14",
            "Page 1",
        ]
    )

    # Official NSE notice reporting intentionally conflicting Cap Price (225 vs scanned Ad 220)
    nse_conflict_pdf = _build_text_pdf(
        [
            [
                "=== NSE ISSUE INFO NOTICE (SYNTHETIC CONFLICT TEST) ===",
                f"Issuer Legal Name: {issuer_name}",
                "IPO Segment: MAINBOARD",
                "Price Band: Rs. 210 to Rs. 225",
                "Bid Lot Size: 65 shares",
                "Total Offer Shares: 12000000 shares",
                "Post-Issue Total Shares: 50000000 shares",
                "Total Subscription: 18.40x",
                "QIB Subscription: 32.10x",
                "Issue Status: OPEN_FOR_BIDDING",
                "Page 1",
            ]
        ]
    )

    # Internal Policy Extract (confidentiality=INTERNAL_POLICY -> strictly local, never LLM)
    internal_policy_pdf = _build_text_pdf(
        [
            [
                "=== INTERNAL INVESTMENT POLICY EXTRACT (CONFIDENTIAL SYNTHETIC TEST) ===",
                "Sensitivity: INTERNAL_POLICY — Do NOT send outside bank environment",
                "Check 1 Minimum Credit Rating: BBB- (Stable)",
                "Check 2 Minimum Post-Issue Market Cap: INR 2000 Crore",
                "Check 3 Profitability: Profitable in preceding 3 consecutive FYs",
                "Check 4 Minimum Post-Issue Free Float: 10%",
                "Check 5 Bank Holding Cap: Strictly < 1%",
                "Check 6 Industry / Group Exposure Cap: <= INR 50 Crore",
                "Check 7 Post-Listing Stop-Loss: 5% below acquisition price",
                "Page 1",
            ]
        ]
    )

    # Restricted Exposure Summary dated 2026-09-30 (triggers stale/cutoff flag when deal is 2026-10-15)
    exposure_csv = (
        "as_of_date,sector_group_tag,existing_shares,existing_exposure_cr,issuer_limit_cr,annual_limit_cr,overall_limit_cr\n"
        "2026-09-30,SYNTHETIC_DEFENCE_GROUP,10000,12.50,25.00,100.00,500.00\n"
    ).encode("utf-8")

    return [
        SyntheticDocSpec(
            file_name="synthetic_rhp_draft.pdf",
            doc_type="RHP",
            confidentiality="PUBLIC_FILING",
            version_dt="2026-10-08",
            content=rhp_pdf,
        ),
        SyntheticDocSpec(
            file_name="synthetic_fe_price_band_scanned.pdf",
            doc_type="PRICE_BAND_AD",
            confidentiality="PUBLIC_FILING",
            version_dt="2026-10-11",
            content=price_band_scanned_pdf,
        ),
        SyntheticDocSpec(
            file_name="synthetic_nse_issue_info.pdf",
            doc_type="EXCHANGE_NSE_BSE",
            confidentiality="PUBLIC_FILING",
            version_dt="2026-10-12",
            content=nse_conflict_pdf,
        ),
        SyntheticDocSpec(
            file_name="synthetic_internal_policy_extract.pdf",
            doc_type="INVESTMENT_POLICY",
            confidentiality="INTERNAL_POLICY",
            version_dt="2026-04-01",
            content=internal_policy_pdf,
        ),
        SyntheticDocSpec(
            file_name="synthetic_exposure_summary_30sep.csv",
            doc_type="EXPOSURE_SUMMARY",
            confidentiality="RESTRICTED_EXPOSURE",
            version_dt="2026-09-30",
            content=exposure_csv,
        ),
    ]
