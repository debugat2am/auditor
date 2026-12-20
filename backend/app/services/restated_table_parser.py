"""[Proposal module M4/M6] Multi-period restated-financials table parser for real RHP layouts.

Real RHP financial statements are usually *unruled* text tables: wrapped two-line column headers
("Three months ended" / "June 30, 2026"), latest period first, `(₹ in million)` unit captions,
separate Consolidated and Standalone statements and a stub period. This parser:

1. rebuilds text lines with x-positions (PyMuPDF words; plain-text fallback for OCR / no file),
2. finds period header groups and maps every numeric column to a normalised period
   (`Fiscal 2026` -> FY26, `Three months ended June 30, 2026` -> 3MFY27, `As at March 31, 2025` -> FY25),
3. reads the unit from the caption (million / lakh / crore / thousand / billion) and normalises to crore,
4. reads the accounting basis (CONSOLIDATED / STANDALONE) from the statement title,
5. maps row labels to catalog field names.

Deterministic regex + geometry only. No LLM.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

# ----------------------------------------------------------------------------- units
_UNIT_RULES: list[tuple[str, re.Pattern[str], Decimal]] = [
    ("INR_MILLION", re.compile(r"(?:₹|rs\.?|inr)?\s*(?:in\s+)?(?:\(?\s*)?(?:millions?|mn)\b", re.I), Decimal("0.1")),
    ("INR_LAKH", re.compile(r"(?:₹|rs\.?|inr)?\s*(?:in\s+)?\blakhs?\b|\blacs?\b", re.I), Decimal("0.01")),
    ("INR_BILLION", re.compile(r"(?:in\s+)?\bbillions?\b", re.I), Decimal("100")),
    ("INR_THOUSAND", re.compile(r"(?:in\s+)?\bthousands?\b", re.I), Decimal("0.0001")),
    ("INR_CRORE", re.compile(r"(?:in\s+)?\bcrores?\b|\bcr\b\.?", re.I), Decimal("1")),
]
_UNIT_CAPTION = re.compile(r"\(?\s*(?:all\s+(?:amounts?|figures?)\s+)?(?:are\s+)?(?:in\s+)?(?:₹|rs\.?|inr)\s*(?:in\s+)?(millions?|mn|lakhs?|lacs?|crores?|cr|thousands?|billions?)", re.I)
_UNIT_CAPTION2 = re.compile(r"\bin\s+(?:₹|rs\.?|inr)?\s*(millions?|mn|lakhs?|lacs?|crores?|cr|thousands?|billions?)\b", re.I)

_UNIT_WORD = {
    "million": ("INR_MILLION", Decimal("0.1")), "millions": ("INR_MILLION", Decimal("0.1")), "mn": ("INR_MILLION", Decimal("0.1")),
    "lakh": ("INR_LAKH", Decimal("0.01")), "lakhs": ("INR_LAKH", Decimal("0.01")), "lac": ("INR_LAKH", Decimal("0.01")), "lacs": ("INR_LAKH", Decimal("0.01")),
    "crore": ("INR_CRORE", Decimal("1")), "crores": ("INR_CRORE", Decimal("1")), "cr": ("INR_CRORE", Decimal("1")),
    "thousand": ("INR_THOUSAND", Decimal("0.0001")), "thousands": ("INR_THOUSAND", Decimal("0.0001")),
    "billion": ("INR_BILLION", Decimal("100")), "billions": ("INR_BILLION", Decimal("100")),
}


def detect_unit(text: str) -> tuple[str, Decimal] | None:
    """Return (unit_code, multiplier_to_crore) from a caption like `(₹ in million)`; None if absent."""
    for rx in (_UNIT_CAPTION, _UNIT_CAPTION2):
        m = rx.search(text or "")
        if m:
            return _UNIT_WORD[m.group(1).lower()]
    return None


def detect_page_unit(text: str) -> tuple[str, Decimal] | None:
    """Unit for a whole page: the caption near the top, else the single unit every caption on the page agrees on."""
    top = detect_unit((text or "")[:1500])
    if top:
        return top
    found = {_UNIT_WORD[m.group(1).lower()] for rx in (_UNIT_CAPTION, _UNIT_CAPTION2) for m in rx.finditer(text or "")}
    return found.pop() if len(found) == 1 else None


# --------------------------------------------------------------------------- periods
_MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"], 1)}
_MONTH_ABBR = {k[:3]: v for k, v in _MONTHS.items()}
_DATE_RX = re.compile(r"\b(?:(\d{1,2})\s+)?([A-Za-z]{3,9})\.?\s*(\d{1,2})?,?\s*(\d{4})\b")


def _month_no(name: str) -> int | None:
    n = name.lower()
    if n in _MONTHS:
        return _MONTHS[n]
    return _MONTH_ABBR.get(n[:3])


def _fy_of(month: int, year: int) -> int:
    return year if month <= 3 else year + 1


def _find_date(text: str) -> tuple[int, int] | None:
    # Day may carry an ordinal suffix: "As at March 31st 2025", "31st March, 2025".
    for m in re.finditer(r"([A-Za-z]{3,9})\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s*(\d{4})"
                         r"|\d{1,2}(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})", text):
        mon = m.group(1) or m.group(3)
        yr = int(m.group(2) or m.group(4))
        mn = _month_no(mon)
        if mn:
            return mn, yr
    return None


_STUB_WORDS = {"three": 3, "3": 3, "six": 6, "6": 6, "nine": 9, "9": 9, "twelve": 12, "12": 12}


def normalise_period(text: str) -> str | None:
    """`Fiscal 2026`->FY26, `Three months ended June 30, 2026`->3MFY27, `As at Mar 31, 2025`->FY25."""
    t = " ".join((text or "").split())
    short = re.fullmatch(r"\d{1,2}-([a-zA-Z]{3})-(\d{2}|\d{4})", t)
    if short:
        month = _month_no(short[1])
        if month in (3, 6, 9, 12):
            return {3: "", 6: "3M", 9: "6M", 12: "9M"}[month] + f"FY{_fy_of(month, int(short[2])) % 100:02d}"
    if not t:
        return None
    numeric = re.search(r"\b(\d{1,2})[-./](\d{1,2})[-./]((?:19|20)\d{2})\b", t)
    if numeric and int(numeric[1]) <= 31 and 1 <= int(numeric[2]) <= 12 and not re.search(r"[A-Za-z]{3,9}\.?\s+\d{1,2},", t):
        month, year = int(numeric[2]), int(numeric[3])
        if month in (3, 6, 9, 12):
            return {3: "", 6: "3M", 9: "6M", 12: "9M"}[month] + f"FY{_fy_of(month, year) % 100:02d}"
        return None
    mon_yy = re.fullmatch(r"([A-Za-z]{3})[-' ](\d{2})", t)
    if mon_yy and _month_no(mon_yy[1]) in (3, 6, 9, 12):
        month = _month_no(mon_yy[1])
        return {3: "", 6: "3M", 9: "6M", 12: "9M"}[month] + f"FY{_fy_of(month, 2000 + int(mon_yy[2])) % 100:02d}"
    m = re.search(r"\b(three|six|nine|twelve|3|6|9|12)\s*[- ]?\s*months?\s+(?:period\s+)?ended\s+(.*)", t, re.I)
    if m:
        d = _find_date(m.group(2))
        if d:
            months = _STUB_WORDS[m.group(1).lower()]
            fy = _fy_of(*d) % 100
            return f"FY{fy:02d}" if months == 12 else f"{months}MFY{fy:02d}"
    m = re.search(r"\bquarter\s+ended\s+(.*)", t, re.I)
    if m:
        d = _find_date(m.group(1))
        if d:
            q = {6: 1, 9: 2, 12: 3, 3: 4}.get(d[0])
            if q:
                return f"Q{q}FY{_fy_of(*d) % 100:02d}"
    m = re.search(r"\b(?:fiscal(?:\s+year)?|fy|f\.y\.?|financial\s+year)\s*'?\s*(\d{4}|\d{2})(?:\s*[-/]\s*(\d{2,4}))?\b", t, re.I)
    if m:
        a, b = m.group(1), m.group(2)
        yr = int(a)
        if len(a) == 4 and b and len(b) in (2, 4):  # 2025-26 style: FY ends in the later year
            yr = int(a) + 1
        return f"FY{yr % 100:02d}"
    m = re.search(r"\b(?:year|period)\s+ended\s+(.*)|\bas\s+(?:at|on|of)\s+(.*)", t, re.I)
    if m:
        d = _find_date(m.group(1) or m.group(2))
        if d:
            mon, yr = d
            kind = {6: "3M", 9: "6M", 12: "9M"}.get(mon)
            fy = _fy_of(mon, yr) % 100
            if mon == 3:
                return f"FY{fy:02d}"
            return f"{kind}FY{fy:02d}" if kind else None
    return None


# ----------------------------------------------------------------------------- basis
def detect_basis(text: str) -> str:
    low = (text or "").lower()
    cons, stand = "consolidated" in low, "standalone" in low
    if cons and not stand:
        return "CONSOLIDATED"
    if stand and not cons:
        return "STANDALONE"
    if cons and stand:
        # nearest-to-caption wins: caller passes closest lines first, so take whichever appears first
        return "CONSOLIDATED" if low.index("consolidated") < low.index("standalone") else "STANDALONE"
    return "NOT_APPLICABLE"


# ------------------------------------------------------------------------ geometry
@dataclass
class Cell:
    x0: float
    x1: float
    text: str

    @property
    def xc(self) -> float:
        return (self.x0 + self.x1) / 2


@dataclass
class Line:
    y: float
    cells: list[Cell]

    @property
    def text(self) -> str:
        return " ".join(c.text for c in self.cells)


_NUM_RX = re.compile(r"^\(?-?(?:₹|rs\.?)?\s*\d[\d,]*(?:\.\d+)?\)?%?$", re.I)
_DASH_RX = re.compile(r"^[-–—]+$")


def is_num_cell(t: str) -> bool:
    t = t.strip()
    return bool(_NUM_RX.match(t)) or bool(_DASH_RX.match(t))


def parse_amount(t: str) -> Decimal | None:
    t = t.strip()
    if _DASH_RX.match(t):
        return None
    neg = t.startswith("(") and t.endswith(")") or t.startswith("-")
    core = re.sub(r"[^\d.]", "", t)
    if not core:
        return None
    try:
        d = Decimal(core)
    except InvalidOperation:
        return None
    return -d if neg else d


def lines_from_pdf_page(pdf_page: Any, gap_pt: float = 6.0, y_tol: float = 2.5) -> list[Line]:
    """Words with coordinates -> y-grouped lines -> cells split on horizontal gaps."""
    words = pdf_page.get_text("words") or []
    rows: list[tuple[float, list[tuple[float, float, str]]]] = []
    for x0, y0, x1, _y1, txt, *_ in sorted(words, key=lambda w: (round(w[1], 1), w[0])):
        placed = False
        for r in rows:
            if abs(r[0] - y0) <= y_tol:
                r[1].append((x0, x1, txt))
                placed = True
                break
        if not placed:
            rows.append((y0, [(x0, x1, txt)]))
    out: list[Line] = []
    for y, ws in sorted(rows, key=lambda r: r[0]):
        ws.sort()
        cells: list[Cell] = []
        for x0, x1, txt in ws:
            if cells and x0 - cells[-1].x1 < gap_pt and not (is_num_cell(txt) and is_num_cell(cells[-1].text)):
                cells[-1].text += " " + txt
                cells[-1].x1 = x1
            else:
                cells.append(Cell(x0, x1, txt))
        out.append(Line(y=y, cells=cells))
    return out


def lines_from_text(page_text: str) -> list[Line]:
    """Plain-text fallback (OCR / no PDF): x = character offset; trailing numeric tokens become cells."""
    out: list[Line] = []
    for i, raw in enumerate((page_text or "").splitlines()):
        if not raw.strip():
            continue
        cells: list[Cell] = []
        # split on 2+ spaces first (keeps wrapped header cells together)
        pos = 0
        for m in re.finditer(r"\S+(?: \S+)*", raw):
            seg = m.group(0)
            start = m.start()
            toks = seg.split(" ")
            if all(is_num_cell(t) for t in toks) and len(toks) > 1:  # numbers separated by single spaces
                off = start
                for t in toks:
                    cells.append(Cell(off, off + len(t), t))
                    off += len(t) + 1
            else:
                # peel trailing numeric tokens off a label ("Revenue from operations 3,100.00 2,420.00")
                k = len(toks)
                while k > 1 and is_num_cell(toks[k - 1]):
                    k -= 1
                label = " ".join(toks[:k])
                cells.append(Cell(start, start + len(label), label))
                off = start + len(label) + 1
                for t in toks[k:]:
                    cells.append(Cell(off, off + len(t), t))
                    off += len(t) + 1
            pos = m.end()
        out.append(Line(y=float(i) * 12.0, cells=cells))
    return out


# --------------------------------------------------------------------- label map
# (field_name, kind, label regex, exclusion regex) - first match wins. kind: amount | inr | percent | ratio | days
FIN_LABEL_MAP: list[tuple[str, str, re.Pattern[str], re.Pattern[str] | None]] = [
    ("revenue_from_operations", "amount", re.compile(r"^(?:total\s+)?revenue\s+from\s+operations", re.I), None),
    ("ebitda", "amount", re.compile(r"^(?:adjusted\s+|restated\s+)?ebitda\b", re.I), re.compile(r"margin|%", re.I)),
    ("pat", "amount", re.compile(r"^(?:restated\s+)?(?:profit|loss)\b.*\b(?:for\s+the\s+(?:period|year)|after\s+tax)|^pat\b|^profit\s+after\s+tax", re.I), re.compile(r"before\s+tax|margin|%|other\s+comprehensive|attributable", re.I)),
    ("basic_eps_shares", "shares", re.compile(r"^number of equity shares used for calculation of basic earnings|^weighted average (?:number of )?(?:equity )?shares.*basic", re.I), None),
    ("period_end_shares", "shares", re.compile(r"^number of equity shares at the end of the (?:year|period)", re.I), None),
    ("diluted_eps", "inr", re.compile(r"^diluted earnings per share|^earnings per share\s*[-–]\s*diluted", re.I), None),
    ("total_income", "amount", re.compile(r"^total income(?:$| +\()", re.I), None),
    ("average_equity", "amount", re.compile(r"^average\s+(?:shareholders[’']?\s+funds?|equity)", re.I), None),
    ("net_worth", "amount", re.compile(r"^net\s+worth|^total\s+equity|^restated\s+net\s+worth", re.I), re.compile(r"liabilities", re.I)),
    ("total_debt", "amount", re.compile(r"^total\s+(?:borrowings|debt)|^total\s+financial\s+debt", re.I), None),
    ("cash_and_equivalents", "amount", re.compile(r"^cash\s+and\s+cash\s+equivalents", re.I), re.compile(r"other\s+bank|beginning|opening", re.I)),
    ("operating_cash_flow", "amount", re.compile(r"^net\s+cash\s+(?:generated\s+from|from|flows?\s+from|provided\s+by)\s+operating", re.I), None),
    ("eps_basic_or_diluted", "inr", re.compile(r"^basic\s+(?:eps|earnings)|^basic\s*\(|^earnings\s+per\s+(?:equity\s+)?share.*basic|^basic\b.*\beps\b", re.I), None),
    ("roe_ronw_pct", "percent", re.compile(r"^(?:ronw|return\s+on\s+net\s+worth|return\s+on\s+equity|roe)\b", re.I), None),
    ("roce_pct", "percent", re.compile(r"^(?:roce|return\s+on\s+capital\s+employed)\b", re.I), None),
    ("debt_to_equity", "ratio", re.compile(r"^debt[\s/-]*(?:to[\s/-]*)?equity", re.I), None),
    ("nav_per_share", "inr", re.compile(r"^(?:net\s+asset\s+value|nav)\b", re.I), None),
    ("working_capital_days", "days", re.compile(r"^(?:net\s+)?working\s+capital\s+days", re.I), None),
    ("asset_turnover", "ratio", re.compile(r"^asset\s+turnover", re.I), None),
]


def map_label(label: str) -> tuple[str, str] | None:
    lab = " ".join((label or "").split())
    # Restated annexures print a serial ("1", "(a)", "b.", "A:") before the caption and the note letter after it
    # ("1 Revenue From Operations P"); neither is part of the caption.
    lab = re.sub(r"^(?:\d{1,2}\.?|\(?[a-z]\)|[a-z]\.|[A-Z]:)\s+", "", lab)
    lab = re.sub(r"\s+[A-Z]{1,2}$", "", lab) if re.search(r"[a-z]", lab) else lab
    for fname, kind, rx, excl in FIN_LABEL_MAP:
        if rx.search(lab) and not (excl and excl.search(lab)):
            return fname, kind
    return None


# ------------------------------------------------------------------- table parse
@dataclass
class ParsedCellValue:
    field_name: str
    kind: str
    period: str
    basis: str
    raw_value: str          # as printed, e.g. "3,100.00"
    raw_unit: str           # INR_MILLION / INR / PERCENT / RATIO ...
    norm_dec: str           # crore for amounts; as-is otherwise
    norm_unit: str
    quote: str              # whole printed row (verbatim)
    label: str
    title: str
    y: float


@dataclass
class _HeaderGroup:
    first: int
    last: int
    lines: list[Line]


_PERIOD_VOCAB = re.compile(
    r"\b\d{1,2}-[A-Za-z]{3}-\d{2,4}\b|fiscal|\bfy\b|ended|as\s+at|as\s+on|as\s+of|financial\s+year|\b20\d{2}\b|\b\d{2}-\d{2}\b",
    re.I,
)
_BARE_YEAR = re.compile(r"(?:19|20)\d{2}")
# A header phrase without a year ("As of September 30,", "Financial Year", "Six month period ended") spans every
# column beneath it; it is completed by the bare year printed under each column.
_SPAN_FRAGMENT = re.compile(
    r"as\s+(?:at|of|on)\b|ended\b|financial\s+year|fiscal|(?:january|february|march|april|may|june|july|august|"
    r"september|october|november|december)\s+\d{1,2},?", re.I,
)


def _numeric_row(line: Line) -> tuple[str, list[Cell]] | None:
    cells = line.cells
    if len(cells) < 3:
        return None
    k = len(cells)
    while k > 0 and is_num_cell(cells[k - 1].text):
        k -= 1
    nums = cells[k:]
    label_cells = cells[:k]
    if len(nums) < 2 or not label_cells:
        return None
    label = " ".join(c.text for c in label_cells)
    if is_num_cell(label):
        return None
    if all(re.fullmatch(r"(?:19|20)\d{2}", c.text.strip()) for c in nums):
        return None  # second header line such as "June 30, 2026  2026  2025  2024"
    return label, nums


_MULTI_PERIOD_RX = re.compile(r"(?:fiscal(?:\s+year)?|fy|financial\s+year)\s*'?\s*\d{4}(?:\s*[-/]\s*\d{2,4})?"
                              r"|\b\d{1,2}[-./]\d{1,2}[-./](?:19|20)\d{2}\b|\b(?:Mar|Jun|Sep|Dec)-\d{2}\b", re.I)


def _split_multi_period_cell(cell: Cell) -> list[Cell]:
    """Tight columns can fuse headers ("Fiscal 2026 Fiscal 2025 Fiscal 2024"); split them by position."""
    ms = list(_MULTI_PERIOD_RX.finditer(cell.text))
    if len(ms) < 2:
        return [cell]
    n = max(len(cell.text), 1)
    width = cell.x1 - cell.x0
    out = []
    for m in ms:
        out.append(Cell(cell.x0 + width * m.start() / n, cell.x0 + width * m.end() / n, m.group(0)))
    return out


def _dist(h: Cell, n: Cell) -> float:
    return min(abs(h.x1 - n.x1), abs(h.x0 - n.x0), abs(h.xc - n.xc))


def _bare_year_line(line: Line) -> bool:
    """A header row of bare years under a spanning date ("As at March 31st" / "2025 2024 2023")."""
    return len(line.cells) >= 2 and all(_BARE_YEAR.fullmatch(c.text.strip()) for c in line.cells)


def parse_financial_tables(lines: list[Line], page_text: str = "", default_unit: tuple[str, Decimal] | None = None) -> list[ParsedCellValue]:
    """Return one `ParsedCellValue` per mapped (row label, period column)."""
    # 1) header groups
    groups: list[_HeaderGroup] = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        if _numeric_row(ln) is None and len(ln.cells) >= 2 and _PERIOD_VOCAB.search(ln.text):
            j = i
            while j + 1 < len(lines) and (_numeric_row(lines[j + 1]) is None or _bare_year_line(lines[j + 1])) \
                    and lines[j + 1].y - lines[j].y < 16 and (_PERIOD_VOCAB.search(lines[j + 1].text)
                    or re.fullmatch(r"(?:June|March|September|December)\s+\d+,?", lines[j + 1].text, re.I)):
                j += 1
            groups.append(_HeaderGroup(i, j, lines[i:j + 1]))
            i = j + 1
        else:
            i += 1

    out: list[ParsedCellValue] = []
    page_unit = detect_page_unit(page_text) or default_unit
    for gi, g in enumerate(groups):
        end_idx = groups[gi + 1].first if gi + 1 < len(groups) else len(lines)
        rows: list[tuple[int, str, list[Cell]]] = []
        for idx in range(g.last + 1, end_idx):
            nr = _numeric_row(lines[idx])
            if nr:
                rows.append((idx, nr[0], nr[1]))
        if not rows:
            continue
        # 2) column anchors from the widest numeric row
        anchor_row = max(rows, key=lambda r: len(r[2]))[2]
        # header cells -> anchors
        col_text: dict[int, list[str]] = {}
        spanned: set[int] = set()
        pitch = min((abs(anchor_row[k + 1].xc - anchor_row[k].xc) for k in range(len(anchor_row) - 1)), default=50.0)
        has_bare_years = any(_BARE_YEAR.fullmatch(c.text.strip()) for hl in g.lines for c in hl.cells)
        for hl in g.lines:
            for hc in [x for c in hl.cells for x in _split_multi_period_cell(c)]:
                if hc.text.lower().startswith("particulars"):
                    continue
                if has_bare_years and not re.search(r"\b(?:19|20)\d{2}\b", hc.text) and _SPAN_FRAGMENT.search(hc.text):
                    # Spanning fragment: attach to every column whose centre lies under it (nearest when none does).
                    under = [k for k, n in enumerate(anchor_row) if hc.x0 - pitch * 0.5 <= n.xc <= hc.x1 + pitch * 0.5]
                    if not under:
                        under = [min((abs(n.xc - hc.xc), k) for k, n in enumerate(anchor_row))[1]]
                    for k in under:
                        col_text.setdefault(k, []).append(hc.text)
                        spanned.add(k)
                    continue
                d, k = min((_dist(hc, n), k) for k, n in enumerate(anchor_row))
                if d <= max(pitch * 0.62, 8.0):
                    col_text.setdefault(k, []).append(hc.text)
        periods = {k: normalise_period(" ".join(v)) for k, v in col_text.items()}
        for k, parts in col_text.items():
            # A column headed by its own bare year must not take a period from a dated heading with another year
            # ("2024" under a stray "September 30, 2026"): the label is ambiguous, so the column is not read.
            bare = {p.strip() for p in parts if _BARE_YEAR.fullmatch(p.strip())}
            dated = {y for p in parts if not _BARE_YEAR.fullmatch(p.strip()) for y in re.findall(r"\b(?:19|20)\d{2}\b", p)}
            if bare and dated and not dated <= bare:
                periods[k] = None
        n_bare = sum(1 for hl in g.lines for c in hl.cells if _BARE_YEAR.fullmatch(c.text.strip()))
        if n_bare == len(anchor_row):
            # One bare year per column: a column that did not receive its year is misaligned; never label it from
            # a neighbouring dated heading.
            for k in range(len(anchor_row)):
                if not any(_BARE_YEAR.fullmatch(p.strip()) for p in col_text.get(k, [])):
                    periods[k] = None
        # A merged "Fiscal" or March year-end heading spans multiple bare years; never applied to a column that sits
        # under its own (for example "As at September 30,") heading, which would mislabel an interim column as a year.
        header = " ".join(line.text for line in g.lines)
        if re.search(r"Fiscal|March\s+31|31\s+March", header, re.I):
            for k, parts in col_text.items():
                if not periods[k] and k not in spanned and _BARE_YEAR.fullmatch(" ".join(parts)):
                    periods[k] = "FY" + parts[0][-2:]
        if not any(periods.values()):
            continue
        # 3) title / unit / basis context: lines just above the header group (nearest first)
        above = [lines[x] for x in range(g.first - 1, max(-1, g.first - 7), -1)]
        ctx_lines = [a.text for a in above if g.lines[0].y - a.y < 70] + [l.text for l in g.lines]
        ctx = " ".join(ctx_lines)
        title = next((a.text for a in above if re.search(r"statement|restated|basis|ratio|kpi|financial|assets", a.text, re.I)), "")
        unit = detect_unit(ctx) or page_unit
        basis = detect_basis(" ".join([title] + ctx_lines)) if title or ctx_lines else "NOT_APPLICABLE"
        if basis == "NOT_APPLICABLE":
            # A peer-comparison footnote ("financials of the listed peers are on a consolidated basis") says nothing
            # about the issuer's own statements.
            own = " ".join(x for x in re.split(r"(?<=[.;])\s+", page_text[:1200]) if not re.search(r"\bpeers?\b", x, re.I))
            basis = detect_basis(own)
        # 4) rows
        for idx, label, nums in rows:
            mapped = map_label(label)
            if not mapped:
                continue
            fname, kind = mapped
            quote = lines[idx].text
            for n in nums:
                _d, k = min((_dist(n, a), kk) for kk, a in enumerate(anchor_row))
                period = periods.get(k)
                if not period:
                    continue
                dec = parse_amount(n.text)
                if dec is None:
                    continue
                if kind == "amount":
                    if unit is None:
                        continue  # never guess scale: caller will raise the unit as missing
                    code, mult = unit
                    norm = (dec * mult).quantize(Decimal("0.0001"))
                    out.append(ParsedCellValue(fname, kind, period, basis, n.text.strip(), code, str(norm), "INR_CRORE", quote, label, title, lines[idx].y))
                elif kind == "shares":
                    if dec > 0 and dec == dec.to_integral_value():
                        out.append(ParsedCellValue(fname, kind, period, basis, n.text.strip(), "SHARES", str(dec), "SHARES", quote, label, title, lines[idx].y))
                elif kind == "inr":
                    out.append(ParsedCellValue(fname, kind, period, basis, n.text.strip(), "INR", str(dec), "INR", quote, label, title, lines[idx].y))
                elif kind == "percent":
                    out.append(ParsedCellValue(fname, kind, period, basis, n.text.strip().rstrip("%"), "PERCENT", str(dec), "PERCENT", quote, label, title, lines[idx].y))
                else:
                    unit_name = "DAYS" if kind == "days" else "RATIO"
                    out.append(ParsedCellValue(fname, kind, period, basis, n.text.strip(), unit_name, str(dec), unit_name, quote, label, title, lines[idx].y))
    return out
