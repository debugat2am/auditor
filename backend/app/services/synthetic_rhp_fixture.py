"""Realistic long-format *synthetic* RHP-style PDF generator (regression fixture for Phase 2).

Everything here is fictional and labelled `SYNTHETIC` (issuer `Synthetic Aero Optics Limited`).
It deliberately mimics the *layout problems* of a real ~550-page Indian RHP, without using any
real Tonbo Imaging content:

* 44 pages, real chapter names, PDF outline (bookmarks) optional;
* the financial statements are *unruled* text tables with monospaced columns (real RHPs rarely
  have ruled grids), amounts printed `(₹ in million)`, latest period first;
* a stub period ("Three months ended June 30, 2026"), `Fiscal 2026` style headings;
* both a *Restated Consolidated* and a *Restated Standalone* basis (different numbers);
* a Basis-for-Offer-Price table (EPS / RoNW / NAV / P/E) that self-reconciles with the statements;
* decoy figures in Risk Factors / MD&A that must NOT be picked up for mandatory fields.
"""

from __future__ import annotations

from dataclasses import dataclass

import pymupdf

ISSUER = "Synthetic Aero Optics Limited"
FIXTURE_NOTE = "SYNTHETIC TEST FIXTURE - fictional data - NOT Tonbo Imaging / AU Bank"

# --- Ground truth (INR million unless stated). Latest period first, as printed in real RHPs. ---
PERIODS = ["Three months ended June 30, 2026", "Fiscal 2026", "Fiscal 2025", "Fiscal 2024"]
PERIOD_CODES = ["3MFY27", "FY26", "FY25", "FY24"]

CONSOLIDATED = {
    "Revenue from operations": [905.00, 3100.00, 2420.00, 1850.00],
    "Other income": [14.00, 60.00, 52.00, 33.00],
    "Total income": [919.00, 3160.00, 2472.00, 1883.00],
    "EBITDA": [190.00, 680.00, 510.00, 370.00],
    "Restated profit for the period/year": [118.00, 420.00, 315.00, 210.00],
}
CONSOLIDATED_BS = {  # printed as at period end, same order
    "Total equity (Net worth)": [2068.00, 1950.00, 1520.00, 1180.00],
    "Total borrowings": [225.00, 240.00, 275.00, 310.00],
    "Cash and cash equivalents": [334.00, 310.00, 225.00, 140.00],
}
STANDALONE = {  # different numbers: must NOT leak into consolidated fields
    "Revenue from operations": [700.00, 2400.00, 1900.00, 1400.00],
    "Other income": [10.00, 40.00, 35.00, 20.00],
    "Total income": [710.00, 2440.00, 1935.00, 1420.00],
    "EBITDA": [150.00, 520.00, 400.00, 290.00],
    "Restated profit for the period/year": [90.00, 310.00, 240.00, 160.00],
}
STANDALONE_BS = {
    "Total equity (Net worth)": [1700.00, 1610.00, 1280.00, 990.00],
    "Total borrowings": [180.00, 200.00, 230.00, 260.00],
    "Cash and cash equivalents": [260.00, 240.00, 170.00, 100.00],
}
PRE_ISSUE_SHARES = 220_000_000
POST_ISSUE_SHARES = 250_000_000
WEIGHTED_SHARES = 220_000_000
FLOOR, CAP = 95, 100
GROUND_TRUTH = {
    # field_name -> {period: normalised crore value} for the CONSOLIDATED basis
    "revenue_from_operations": {"FY26": "310.0000", "FY25": "242.0000", "FY24": "185.0000", "3MFY27": "90.5000"},
    "pat": {"FY26": "42.0000", "FY25": "31.5000", "FY24": "21.0000", "3MFY27": "11.8000"},
    "net_worth": {"FY26": "195.0000", "FY25": "152.0000", "FY24": "118.0000"},
}


def _fmt(v: float) -> str:
    return f"({abs(v):,.2f})" if v < 0 else f"{v:,.2f}"


@dataclass
class _Writer:
    doc: pymupdf.Document
    running_header: str
    page: pymupdf.Page | None = None
    y: float = 0.0
    printed: int = 0

    def new_page(self, label: str | None = None) -> None:
        self.page = self.doc.new_page(width=595, height=842)
        self.printed += 1
        self.page.insert_text((42, 28), self.running_header, fontsize=7.5, fontname="helv", color=(0.35, 0.35, 0.35))
        self.page.insert_text((290, 812), label or str(self.printed), fontsize=9, fontname="helv")
        self.y = 62

    def line(self, text: str, *, size: float = 9.5, mono: bool = False, bold: bool = False, gap: float = 0) -> None:
        assert self.page is not None
        if self.y > 780:
            self.new_page()
        font = "cour" if mono else ("hebo" if bold else "helv")
        self.page.insert_text((42, self.y), text, fontsize=size, fontname=font)
        self.y += (size + 4.5) + gap

    def heading(self, text: str) -> None:
        self.line(text, size=14, bold=True, gap=8)

    def para(self, text: str, width: int = 98) -> None:
        words, cur = text.split(), ""
        for w in words:
            if len(cur) + len(w) + 1 > width:
                self.line(cur)
                cur = w
            else:
                cur = f"{cur} {w}".strip()
        if cur:
            self.line(cur)
        self.y += 3


_FILLER = (
    "The Company operates in a highly competitive and regulated industry and its results may fluctuate "
    "due to factors outside its control, including customer concentration, supply chain disruption and "
    "changes in government procurement policy. Prospective investors should read this section together "
    "with the financial information included in this Red Herring Prospectus. "
)


def _statement(w: _Writer, title: str, unit: str, rows: dict[str, list[float]], header_lines: list[list[str]]) -> None:
    """Unruled monospaced statement; column headers wrap over two lines like real RHPs."""
    w.line(title, size=11, bold=True, gap=2)
    w.line(f"({unit})", size=8.5)
    w.y += 4
    for hl in header_lines:
        w.line(f"{'Particulars' if hl is header_lines[0] else '':<30}" + "".join(f"{c:>20}" for c in hl), size=7.6, mono=True)
    w.y += 2
    for label, vals in rows.items():
        w.line(f"{label:<30}" + "".join(f"{_fmt(v):>20}" for v in vals), size=7.6, mono=True)
    w.y += 8


_PL_HEAD = [["Three months ended", "Fiscal", "Fiscal", "Fiscal"], ["June 30, 2026", "2026", "2025", "2024"]]
_BS_HEAD = [["As at", "As at", "As at", "As at"], ["June 30, 2026", "March 31, 2026", "March 31, 2025", "March 31, 2024"]]


def build_synthetic_rhp(*, with_outline: bool = True, pages_target: int = 44) -> bytes:
    """Return the bytes of a ~44-page synthetic RHP-style PDF."""
    doc = pymupdf.open()
    w = _Writer(doc, running_header=f"{ISSUER} | Red Herring Prospectus | {FIXTURE_NOTE}")
    toc: list[list] = []

    def chapter(title: str, level: int = 1, label: str | None = None) -> None:
        w.new_page(label)
        toc.append([level, title, doc.page_count])
        w.heading(title)

    # ---- p1 cover ----
    w.new_page("Cover")
    toc.append([1, "Cover Page", 1])
    w.line("RED HERRING PROSPECTUS", size=16, bold=True, gap=4)
    w.line("Please read Section 32 of the Companies Act, 2013 (this document is a SYNTHETIC FIXTURE)", size=8)
    w.line(ISSUER.upper(), size=15, bold=True, gap=6)
    w.line("Corporate Identity Number: U31909KA2018PLC099999")
    w.line("Registered Office: 14 Synthetic Park, Whitefield, Bengaluru 560066, Karnataka, India")
    w.line("Promoters: Synthetic Founder Holdings Private Limited and Mr. Fictional Founder")
    w.y += 6
    w.para(
        "OFFER OF UP TO 40,000,000 EQUITY SHARES OF FACE VALUE OF Rs. 10 EACH (THE EQUITY SHARES) COMPRISING A "
        "FRESH ISSUE OF UP TO 30,000,000 EQUITY SHARES BY THE COMPANY AND AN OFFER FOR SALE OF UP TO 10,000,000 "
        "EQUITY SHARES BY THE SELLING SHAREHOLDERS (THE OFFER)."
    )
    w.line("Face value per Equity Share: Rs. 10")
    w.line(f"PRICE BAND: Rs. {FLOOR} TO Rs. {CAP} PER EQUITY SHARE", bold=True)
    w.line("Bid lot: 150 Equity Shares and in multiples of 150 Equity Shares thereafter")
    w.line("BID/OFFER OPENS ON: Monday, October 19, 2026")
    w.line("BID/OFFER CLOSES ON: Wednesday, October 21, 2026")
    w.line("BOOK RUNNING LEAD MANAGERS: Synthetic Capital Limited; Fictional Securities Limited")
    w.line("REGISTRAR TO THE OFFER: Synthetic Registrars Private Limited")
    w.line("Listing segment: Mainboard")

    # ---- p2-3 definitions + TOC ----
    chapter("Definitions and Abbreviations", label="i")
    for _ in range(3):
        w.para(_FILLER * 2)
    chapter("Table of Contents", label="ii")
    contents = [
        ("Section I - General Information", 4), ("Section II - Risk Factors", 6), ("Section III - The Offer", 16),
        ("Capital Structure", 17), ("Objects of the Offer", 19), ("Basis for Offer Price", 20),
        ("Our Business", 22), ("Our Promoters and Promoter Group", 32),
        ("Restated Financial Information", 34), ("Management's Discussion and Analysis", 43),
        ("Legal and Other Information", 44),
    ]
    for name, pg in contents:
        w.line(f"{name:<70}{pg:>6}", mono=True, size=8.5)

    # ---- General information ----
    chapter("Section I - General Information")
    w.para("Name of the Company: " + ISSUER)
    w.line("Statutory Auditor: Fictional Assurance LLP, Chartered Accountants")
    w.line("Sector / Industry: Aerospace and defence optics")
    w.para(_FILLER * 3)
    w.new_page()
    w.para(_FILLER * 4)

    # ---- Risk factors (10 pages w/ decoys) ----
    chapter("Section II - Risk Factors")
    w.para("Internal risk factors: " + _FILLER * 2)
    w.para("1. We depend on a limited number of customers. Our top five customers contributed a substantial share of revenue.")
    w.para("Decoy: In an unrelated case the Registrar: Fictional Peer Registrars Limited was named in a peer filing. Net worth: 999.00 (illustrative decoy).")
    w.line("Material litigations: 3 outstanding civil proceedings aggregating Rs. 12.40 million (illustrative).")
    for _ in range(9):
        w.new_page()
        w.para(_FILLER * 4)
        w.para("Our net worth: 999.00 and our EBITDA: 111.00 in an illustrative sensitivity scenario (decoy, not reported figures).")

    # ---- The Offer ----
    chapter("Section III - The Offer")
    w.line("Total offer shares: 40,000,000 Equity Shares")
    w.line("Fresh issue shares: 30,000,000 Equity Shares")
    w.line("Offer for sale shares: 10,000,000 Equity Shares")
    w.line("Pre-Offer Equity Shares outstanding: 220,000,000 Equity Shares")
    w.line("Post-Offer Equity Shares outstanding: 250,000,000 Equity Shares")
    w.line("Issue mode: Fresh Issue and Offer for Sale")

    # ---- Capital structure ----
    chapter("Capital Structure")
    w.para(_FILLER)
    w.line("Equity Shares outstanding prior to the Offer: 220,000,000")
    w.line("Equity Shares outstanding after the Offer: 250,000,000")
    w.new_page()
    w.para(_FILLER * 3)

    # ---- Objects of the offer ----
    chapter("Objects of the Offer")
    w.para("The Net Proceeds will be utilised towards the objects set out below.")
    w.line("(Rs. in million)", size=8.5)
    w.line(f"{'Object':<46}{'Amount':>14}", mono=True, size=7.8)
    for name, amt in (("Capacity expansion at Bengaluru facility", 1350.00), ("Repayment of borrowings", 600.00),
                      ("General corporate purposes", 450.00)):
        w.line(f"{name:<46}{_fmt(amt):>14}", mono=True, size=7.8)
    w.line("Pure OFS objects flag: No - the Offer includes a Fresh Issue")

    # ---- Basis for offer price ----
    chapter("Basis for Offer Price")
    w.para("Qualitative factors: " + _FILLER)
    w.line("Quantitative factors (Rs. per share unless stated). Restated Consolidated basis.", size=8.5)
    w.y += 4
    w.line(f"{'Particulars':<34}" + "".join(f"{p:>12}" for p in ("Fiscal 2026", "Fiscal 2025", "Fiscal 2024")), size=7.6, mono=True)
    pat = CONSOLIDATED["Restated profit for the period/year"][1:]
    nw = CONSOLIDATED_BS["Total equity (Net worth)"][1:]
    eps = [round(p * 1e6 / WEIGHTED_SHARES, 2) for p in pat]
    ronw = [round(p / n * 100, 2) for p, n in zip(pat, nw)]
    nav = [round(n * 1e6 / PRE_ISSUE_SHARES, 2) for n in nw]
    w.line(f"{'Basic EPS (Rs.)':<34}" + "".join(f"{_fmt(v):>12}" for v in eps), size=7.6, mono=True)
    w.line(f"{'RoNW (%)':<34}" + "".join(f"{_fmt(v):>12}" for v in ronw), size=7.6, mono=True)
    w.line(f"{'Net Asset Value per share (Rs.)':<34}" + "".join(f"{_fmt(v):>12}" for v in nav), size=7.6, mono=True)
    w.y += 4
    w.line(f"P/E at Floor Price (Fiscal 2026): {FLOOR / eps[0]:.2f}")
    w.line(f"P/E at Cap Price (Fiscal 2026): {CAP / eps[0]:.2f}")
    w.new_page()
    w.para("Comparison with listed industry peers (synthetic peers only).")
    w.line("Peer companies: Fictional Optronics Limited; Imaginary Defence Systems Limited")
    w.line("Peer P/E ratio: 38.40")
    w.line("Peer RoNW (%): 17.20")

    # ---- Our business (10 pages) ----
    chapter("Our Business")
    w.line("Product lines: Thermal imaging cores, night-vision sights and electro-optical payloads")
    w.line("Subsidiaries: Synthetic Aero Optics Systems Private Limited")
    w.para(_FILLER * 3)
    for _ in range(9):
        w.new_page()
        w.para(_FILLER * 4)

    # ---- Promoters ----
    chapter("Our Promoters and Promoter Group")
    w.para(_FILLER * 2)
    w.new_page()
    w.para(_FILLER * 2)

    # ---- Restated financial information ----
    chapter("Restated Financial Information")
    w.para("Examination report on the Restated Consolidated Financial Information of " + ISSUER)
    w.para("The financial statements below are the Restated Consolidated Financial Information prepared in accordance with Ind AS.")
    w.new_page()
    _statement(w, "Restated Consolidated Statement of Assets and Liabilities", "Rs. in million", CONSOLIDATED_BS, _BS_HEAD)
    w.new_page()
    _statement(w, "Restated Consolidated Statement of Profit and Loss", "Rs. in million", CONSOLIDATED, _PL_HEAD)
    w.line("Earnings per equity share (Rs.) - basic", size=8)
    w.line(f"{'Basic EPS (Rs.)':<30}" + "".join(f"{_fmt(round(v * 1e6 / WEIGHTED_SHARES, 2)):>20}" for v in CONSOLIDATED["Restated profit for the period/year"]), size=7.6, mono=True)
    w.new_page()
    w.para(_FILLER * 3)
    w.new_page()
    _statement(w, "Restated Standalone Statement of Assets and Liabilities", "Rs. in million", STANDALONE_BS, _BS_HEAD)
    w.new_page()
    _statement(w, "Restated Standalone Statement of Profit and Loss", "Rs. in million", STANDALONE, _PL_HEAD)
    for _ in range(3):
        w.new_page()
        w.para("Notes to the Restated Financial Information. " + _FILLER * 3)
    w.new_page()
    w.para("Note: the Company has not annualised the three-month stub period; stub values are not comparable with full fiscal years.")

    # ---- MD&A with decoys in a different unit ----
    chapter("Management's Discussion and Analysis")
    w.para("Illustrative commentary (Rs. in crore): revenue growth of about 28% year on year. " + _FILLER)
    w.line("Net worth: 888.00 (illustrative decoy outside the restated statements)")

    # ---- Legal & ratings ----
    chapter("Legal and Other Information")
    w.line("Credit rating: BBB+ (Stable)")
    w.line("Rating agency / outlook: Synthetic Ratings Limited, Stable outlook")
    w.para(_FILLER)

    while doc.page_count < pages_target:
        w.new_page()
        w.para(_FILLER * 2)

    if with_outline:
        doc.set_toc(toc)
    data = doc.tobytes()
    doc.close()
    return data
