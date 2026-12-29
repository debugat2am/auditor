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
from itertools import combinations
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
# "five standalone cafés", "standalone products": the word describes a thing there, not the accounts.
_STANDALONE_THING = re.compile(r"\b(?:S|s)tand[-‐‑–\s]?alone\s+(?!(?:financials?|basis|bases|statements?|restated|audited|unaudited|figures?|information|results?|"
                               r"summary|accounts?|profits?|loss|balance|cash|revenues?|eps|ebitda|pat|net|and|or|as|for|in|of|on|at|to|from|unless|ind)\b)(?=[a-z])")


def detect_basis(text: str) -> str:
    low = re.sub(r"stand[-‐‑–\s]alone", "standalone", _STANDALONE_THING.sub("", text or "").lower())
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
    joined: bool = False  # put together from two half rows

    @property
    def text(self) -> str:
        return " ".join(c.text for c in self.cells)


_NUM_RX = re.compile(r"^\(?[-−–]?(?:₹|rs\.?)?\s*\d[\d,]*(?:\.\d+)?\s?%?\)?%?$", re.I)
_DASH_RX = re.compile(r"^[-–—]+$")


def is_num_cell(t: str) -> bool:
    t = t.strip()
    return bool(_NUM_RX.match(t)) or bool(_DASH_RX.match(t))


def parse_amount(t: str) -> Decimal | None:
    t = t.strip()
    if _DASH_RX.match(t):
        return None
    if t.count("(") != t.count(")"):
        return None  # one bracket was lost, so the sign is not known; the cell still holds its column
    bare = t.rstrip("% ")  # "(4.00)%" is as negative as "(4.00%)"
    neg = bare.startswith("(") and bare.endswith(")") or bare.startswith(("-", "−", "–")) or t.startswith("(") and t.endswith("%)")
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
    return _join_half_rows(out)


# What may stand beside a label at another height: its last word, "(%)" and footnote marks. Any other words name a second row.
_LABEL_END = re.compile(r"(?:ratio|margin|worth|days|times)?\s*(?:\((?:%|x|\d{1,2}|[a-z])\)\s*)*[*#^]*", re.I)


def _one_label(a: list[Cell], b: list[Cell]) -> bool:
    words = [[c for c in cells if not is_num_cell(c.text) or re.fullmatch(r"\(\d{1,2}\)", c.text.strip()) and c is cells[0]] for cells in (a, b)]
    if not words[0] or not words[1]:
        return True
    first, second = sorted(words, key=lambda cells: cells[0].x0)
    gap, end = second[0].x0 - first[0].x1, second[0].text.strip()
    return len(first) == len(second) == 1 and gap >= 0 and bool(_LABEL_END.fullmatch(end)) and (gap <= 12 or not re.search(r"[A-Za-z]{2}", end))


def _join_half_rows(lines: list[Line], max_gap: float = 3.5) -> list[Line]:
    """One printed row whose label and figures sit a few points apart in height is one row.

    Two lines of text can never be this close, so they are joined only when both hold something, at least one figure is
    among them, and no part of one stands over a part of the other.
    """
    out: list[Line] = []
    for ln in lines:
        above = out[-1] if out else None
        if (above and 0 < ln.y - above.y <= max_gap and any(is_num_cell(c.text) for c in [*above.cells, *ln.cells])
                and all(a.x1 <= b.x0 or b.x1 <= a.x0 for a in above.cells for b in ln.cells) and _one_label(above.cells, ln.cells)):
            out[-1] = Line(y=above.y, cells=sorted([*above.cells, *ln.cells], key=lambda c: c.x0), joined=True)
        else:
            out.append(ln)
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
# A label that divides or grows an amount names a ratio, whatever amount it starts with ("Total debt / equity",
# "Total borrowings to EBITDA", "Revenue from operations - Growth (%)").
_BASE = r"(?:total\s+|net\s+|average\s+|tangible\s+|shareholders[’']?\s+)*(?:equity|ebitda|net\s*worth|assets?|revenue|sales|debt|borrowings|capital|income|funds?)\b"
RATIO_LABEL = re.compile(
    rf"\bratio\b|\btimes\b|\bgrowth\b|\bcagr\b|\bmargin\b|%|\bdays\b|(?<!as )\bper\b|\bas\s+a\s+(?:share|percentage)\b"
    rf"|(?:/|\bto\b)\s*{_BASE}(?!\s*(?:share)?\s*(?:holders|owners))", re.I)


def _operating_cash() -> re.Pattern[str]:
    """"Net cash flow (used in) / generated from operating activities". A label that only says "used in" is left out: its
    figure may be printed without a sign."""
    word = r"(?:generated|used|utili[sz]ed|provided|inflow|outflow|from|in|by|and|or)"
    return re.compile(rf"^(?=.*\b(?:from|by)\b.*operating)net\s+cash\s*(?:(?:in|out)?flows?)?(?:[(/)\s]*{word})+[(/)\s]*operating\b", re.I)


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
    ("operating_cash_flow", "amount", _operating_cash(), None),
    ("eps_basic_or_diluted", "inr", re.compile(r"^basic\s+(?:eps|earnings)|^basic\s*\(|^earnings\s+per\s+(?:equity\s+)?share.*basic|^basic\b.*\beps\b", re.I), None),
    ("roe_ronw_pct", "percent", re.compile(r"^(?:ronw|return\s+on\s+net\s+worth|return\s+on\s+equity|roe)\b", re.I), None),
    ("roce_pct", "percent", re.compile(r"^(?:roce|return\s+on\s+capital\s+employed)\b", re.I), None),
    ("debt_to_equity", "ratio", re.compile(r"^(?:total\s+)?debt[\s/-]*(?:to[\s/-]*)?equity", re.I), None),
    ("nav_per_share", "inr", re.compile(r"^(?:net\s+asset\s+value|nav)\b", re.I), None),
    ("working_capital_days", "days", re.compile(r"^(?:net\s+)?working\s+capital\s+(?:days|cycle\s*\(?(?:in\s+)?days)", re.I), None),
    ("asset_turnover", "ratio", re.compile(r"^asset\s+turnover", re.I), None),
]


_RUNS_ON = re.compile(r"\b(?:from|in|by|of|for|and|operating)$|/$", re.I)


def map_label(label: str) -> tuple[str, str] | None:
    lab = " ".join((label or "").split())
    # Restated annexures print a serial ("1", "(a)", "b.", "A:", "(ii)", "V.") before the caption and the note letter after it
    # ("1 Revenue From Operations P"); neither is part of the caption.
    lab = re.sub(r"^(?:\d{1,2}\.?|\(?[a-z]\)|[a-z]\.|[A-Z]:|\(?[ivx]{1,5}\)|\(?[IVX]{1,5}[.)])\s+", "", lab)
    lab = re.sub(r"\s+[A-Z]{1,2}$", "", lab) if re.search(r"[a-z]", lab) else lab
    for fname, kind, rx, excl in FIN_LABEL_MAP:
        if rx.search(lab) and not (excl and excl.search(lab)) and not (kind == "amount" and RATIO_LABEL.search(lab)):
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
    primary: bool = False   # read from the restated statement itself
    scope_note: str = ""    # caption that leaves the owner of the figures uncertain
    basis_note: str = ""    # the source note under the table, when only that states the basis
    joined: bool = False    # the row was put together from two half rows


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
                              r"|\b\d{1,2}[-./]\d{1,2}[-./](?:19|20)\d{2}\b|\b(?:Mar|Jun|Sep|Dec)-\d{2}\b"
                              r"|(?:ended\s+|as\s+(?:at|on|of)\s+)?(?:January|February|March|April|May|June|July|August|September"
                              r"|October|November|December)\s+\d{1,2},?\s+(?:19|20)\d{2}\b", re.I)
# Whose figures a table holds is read from its caption before its accounting basis. Subsidiary, segment and
# hypothetical tables are printed inside the issuer's own document, often under a "consolidated" running header.
_GROUP_WORDING = re.compile(
    r"(?:\band|\bwith|\bincluding|\bexcluding|\bwithout|&)\s+(?:(?:its|our|the|their|all)\s+)?(?:\w+\s+){0,2}"
    r"(?:subsidiar\w+|associates?|joint\s+ventures?)(?:\s*(?:,|and|&)\s*(?:its\s+|our\s+)?(?:associates?|joint\s+ventures?))*", re.I)
_OTHER_SCOPE = re.compile(
    r"\bsubsidiar(?:y|ies)\b|\bassociate\s+compan(?:y|ies)\b|\bassociates?\s+(?:of|and\s+joint)\b|\bjoint\s+ventures?\b|non[- ]?controlling\s+interest"
    r"|\bsegment(?:al|[- ]?wise)?\s+(?:information|report(?:ing)?|revenues?|disclosures?|details|performance)\b|\bsegment\s+results?\b(?!\s+before)"
    r"|\b(?:operating|reportable|business|geographical)\s+segments?\s*$|(?<!sub-)(?<!sub )\bdivision\b(?!\s+bench)"
    r"|\bour\s+associates?\b|\bgroup\s+compan(?:y|ies)\b|\b(?:financial|results|revenue|performance)\b.*\b(?:corporate|our)\s+promoters?\b(?!\s+(?:group|and|sharehold))"
    r"|\b(?:industry|listed)\s+peers?\b|\btarget\s+(?:company|entity|business)\b|\bacquisition\s+of\b|\bbusiness\s+vertical\b"
    r"|\bpro[- ]?forma\b|\bcarve[- ]?out\b|\bproject(?:ed|ions)\b|\bforecasts?\b", re.I)
_ISSUER_SCOPE = re.compile(r"\brestated\b|key\s+performance\s+indicators"
    r"|(?=.*\b(?:financial|results?|statements?|revenue|profit|performance)\b).*\b(?:our|the)\s+(?:company|issuer|group)\b", re.I)
_STATEMENT_CAPTION = re.compile(r"\bstatements?\s+of\s+(?:profit|assets|cash)|\b(?:consolidated|stand[- ]?alone)\b.*\b(?:financial|results|statement)", re.I)
_NUMBERED_CAPTION = re.compile(r"^(?:note\s+)?\d{1,2}(?:\.\d{1,2})?[.):]?\s+[A-Z][A-Za-z]")
# A subsidiary's own profile page ("the shareholding pattern of ATBL is as follows") carries that company's figures,
# often in a table whose heading stayed on the previous page.
_OTHER_ENTITY_PROFILE = re.compile(
    r"(?:shareholding\s+pattern|capital\s+structure)\s+of\s+(?!(?:our|the|this)\s+(?:company|issuer))[^.\n]{2,80}?\s+is\s+as\s+follows", re.I)
_COMPANY_NAME = re.compile(r"\b(?:limited|ltd|llp|inc)\b", re.I)
ISSUER, UNCERTAIN, OTHER = "ISSUER", "UNCERTAIN", "OTHER"


def _names_other_scope(text: str) -> bool:
    return bool(_OTHER_SCOPE.search(_GROUP_WORDING.sub(" ", text)))


def _is_caption(text: str) -> bool:
    """A short heading, as opposed to a line of running prose."""
    return bool(text) and (text[0].isupper() or text[0].isdigit() or text[0] in "(“\"") and len(text) <= 95 and not text.endswith((".", ",", ";"))


def table_scopes(lines: list[Line], page_text: str = "") -> list[tuple[str, str, bool]]:
    """(scope, caption, primary statement) in force at every line. The nearest specific caption above wins.

    After another entity's caption only wording that names the issuer or "restated" returns to the issuer; a plain
    statement title or a new numbered note leaves the scope uncertain.
    """
    profile = bool(_OTHER_ENTITY_PROFILE.search(page_text))
    scope, caption, primary = (OTHER, "company profile page", False) if profile else (ISSUER, "", False)
    out: list[tuple[str, str, bool]] = []
    prose: tuple[float, str] | None = None
    for ln in lines:
        text = " ".join(ln.text.split())
        if _numeric_row(ln) is None and re.search(r"[A-Za-z]{3}", text):
            other = _names_other_scope(text)
            if _is_caption(text):
                if other:
                    scope, caption, primary, prose = OTHER, text, False, None
                elif _ISSUER_SCOPE.search(text):
                    scope, caption, primary, prose = ISSUER, text, bool(_PRIMARY_STATEMENT.search(text)), None
                elif _STATEMENT_CAPTION.search(text):
                    primary = False
                    scope = UNCERTAIN if scope == OTHER else scope
                elif _NUMBERED_CAPTION.search(text) and scope == OTHER and not profile and not _COMPANY_NAME.search(text):
                    scope = UNCERTAIN
            elif other:
                prose = (ln.y, text)
        near = prose if prose and scope == ISSUER and 0 <= ln.y - prose[0] < 45 else None
        out.append((UNCERTAIN, near[1], False) if near else (scope, caption, primary))
    return out


def rows_of_other_scopes(lines: list[Line], page_text: str = "") -> list[str]:
    """Printed rows that belong to another entity, a segment or a hypothetical: no reader may use them."""
    return [ln.text for ln, (scope, _c, _p) in zip(lines, table_scopes(lines, page_text)) if scope == OTHER and _DIGIT.search(ln.text)]


_DIGIT = re.compile(r"\d")
_PRIMARY_STATEMENT = re.compile(
    r"^(?:annexure\s+\S+\s*[-–:]?\s*)?restated\s+(?:consolidated\s+|standalone\s+)?(?:summary\s+)?statements?\s+of\s+"
    r"(?:profit|assets\s+and\s+liabilities|cash\s+flows?)", re.I)


def is_primary_statement(page_text: str) -> bool:
    """True on the restated statement itself, not on its notes, summaries or ratio tables."""
    return any(_PRIMARY_STATEMENT.search(" ".join(line.split())) for line in page_text.splitlines()[:12])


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


_OUR_COMPANY = re.compile(r"^(?:our|the)\s+company\b|^(?:the\s+)?issuer\b", re.I)
_BASIS_WORD = r"(un-?consolidated|consolidated|stand[-‐‑–\s]?alone)"
_BASIS_CELL = re.compile(rf"\(?(?:(?:restated|audited|unaudited)\s+)*{_BASIS_WORD}\)?(?:\s+(?:basis|financials?|information))?[*#^]*", re.I)


def company_key(name: str) -> str:
    """A company's name without its legal form, for comparing two printed names."""
    name = re.sub(r"\(\s*(?:formerly|earlier)[^)]*\)?", " ", name or "", flags=re.I)
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\b(?:the|private|pvt|limited|ltd|llp|inc)\b", " ", name.lower()))


def is_issuer_heading(text: str, issuer: str = "") -> bool:
    key = company_key(issuer)
    return bool(_OUR_COMPANY.search(text.strip()) or key and key == company_key(text))


def _above_columns(lines: list[Line], g: _HeaderGroup, left: float) -> list[list[Cell]]:
    """Heading cells that stand over the figure columns, line by line, nearest line first."""
    near = [ln for ln in lines[max(0, g.first - 5): g.last + 1] if ln.y >= g.lines[0].y - 60]
    while any(_numeric_row(ln) for ln in near[:-1]) and _numeric_row(near[-1]) is None:
        near = near[next(i for i, ln in enumerate(near) if _numeric_row(ln)) + 1:]  # nothing above an earlier table's rows
    return [[c for c in ln.cells if c.xc >= left] for ln in reversed(near)]


def _blocks(periods: list[str | None]) -> list[list[int]]:
    """Columns split where a period starts again: "FY26 FY25 | FY26 FY25"."""
    out: list[list[int]] = [[]]
    for k, period in enumerate(periods):
        if period and period in {periods[j] for j in out[-1]}:
            out.append([])
        out[-1].append(k)
    return out


def _shares(cells: list[Cell], anchors: list[Cell]) -> dict[int, int]:
    """Column -> heading cell, when each heading is centred over its own run of neighbouring columns; empty when unclear.

    "Consolidated" over three years and "Standalone" over the fourth: the third year can be nearer to the second heading,
    so distance alone is not enough. The split must fit well, and clearly better than any other split.
    """
    n, m = len(anchors), len(cells)
    if not 2 <= m <= n <= 12:
        return {}
    pitch = min(anchors[k + 1].xc - anchors[k].xc for k in range(n - 1))
    fits = []
    for cuts in combinations(range(1, n), m - 1):
        edges = [0, *cuts, n]
        miss = max(abs(c.xc - (anchors[a].xc + anchors[b - 1].xc) / 2) for c, a, b in zip(cells, edges, edges[1:]))
        fits.append((miss, edges))
    fits.sort()
    if pitch <= 0 or fits[0][0] > pitch * 0.25 or len(fits) > 1 and fits[1][0] - fits[0][0] < pitch * 0.2:
        return {}
    edges = fits[0][1]
    return {k: i for i in range(m) for k in range(edges[i], edges[i + 1])}


def _spread(cells: list[Cell], anchors: list[Cell], blocks: list[list[int]]) -> dict[int, int]:
    """Column -> heading cell. Columns that do not clearly stand under one heading are left out."""
    if len(cells) == len(anchors):
        return {k: k for k in range(len(anchors))}
    if len(cells) == len(blocks):
        return {k: i for i, block in enumerate(blocks) for k in block}
    if centred := _shares(cells, anchors):
        return centred
    out = {}
    for k, a in enumerate(anchors):
        order = sorted((abs(a.xc - c.xc), i) for i, c in enumerate(cells))
        if len(order) == 1 or order[0][0] < order[1][0] * 0.6:
            out[k] = order[0][1]
    return out


def _column_bases(rows: list[list[Cell]], anchors: list[Cell], blocks: list[list[int]]) -> dict[int, str] | None:
    """Basis printed over each column, when the columns of one table do not share it. None when they do."""
    for cells in rows:
        named = [(c, m) for c in cells if (m := _BASIS_CELL.fullmatch(c.text.strip()))
                 or len(c.text) <= 70 and _PERIOD_VOCAB.search(c.text) and (m := re.search(rf"\b{_BASIS_WORD}\b", c.text, re.I))]
        values = ["CONSOLIDATED" if m[1].lower() == "consolidated" else "STANDALONE" for _c, m in named]
        if len(set(values)) > 1:
            under = _spread([c for c, _m in named], anchors, blocks)
            return {k: values[under[k]] if k in under else _UNCLEAR for k in range(len(anchors))}
    return None


_UNCLEAR = "UNCLEAR"


@dataclass
class SplitStatement:
    """A restated statement whose columns are printed on two bases, whatever its title says."""
    heading: str                                             # the printed basis headings, "Consolidated Standalone"
    bases: dict[str, str]                                    # period -> basis printed over its column
    figures: dict[tuple[str, str], tuple[str, str, str]]     # (field, period) -> (printed figure, normalised figure, printed row)


def split_statement(lines: list[Line], page_text: str) -> SplitStatement | None:
    """The basis over each period of a restated statement with two basis headings. Periods that are not clear are left out."""
    if not is_primary_statement(page_text):
        return None
    scopes = table_scopes(lines, page_text)
    for at, ln in enumerate(lines):
        named = [(c, m) for c in ln.cells if (m := _BASIS_CELL.fullmatch(c.text.strip()))]
        values = ["CONSOLIDATED" if m[1].lower() == "consolidated" else "STANDALONE" for _c, m in named]
        if len(set(values)) < 2 or scopes[at][0] == OTHER:
            continue
        head = []
        for below in lines[at + 1:]:
            if _numeric_row(below) or below.y - ln.y > 80:
                break
            head.append(below)
        # One cell per column: the heading line with the most dates or years. The other lines complete it.
        dated = [[c for c in h.cells if re.search(r"\b(?:19|20)\d{2}\b|\b(?:March|June|September|December)\b", c.text, re.I)] for h in head]
        columns = max(dated, key=len, default=[])
        if len(columns) < 2:
            return None
        pitch = min(b.xc - a.xc for a, b in zip(columns, columns[1:]))
        words: dict[int, list[str]] = {}
        for h in head:
            for c in h.cells:
                d, k = min((abs(c.xc - a.xc), k) for k, a in enumerate(columns))
                if d <= pitch * 0.5:
                    words.setdefault(k, []).append(c.text)
        periods = {k: normalise_period(" ".join(w)) for k, w in words.items()}
        under = _spread([c for c, _m in named], columns, [])
        found: dict[str, set[str]] = {}
        for k, period in periods.items():
            if period:
                found.setdefault(period, set()).add(values[under[k]] if k in under else _UNCLEAR)
        bases = {p: b for p, (b, *more) in found.items() if not more and b != _UNCLEAR}
        figures = {}
        unit = detect_page_unit(page_text)
        for i in range(at + 1, len(lines)):
            row = _numeric_row(lines[i])
            mapped = map_label(row[0]) if row and scopes[i][0] != OTHER else None
            if not mapped or len(row[1]) < len(columns):
                continue
            for k, cell in enumerate(row[1][-len(columns):]):  # a note number can stand in front of the figures
                amount = parse_amount(cell.text)
                if periods.get(k) in bases and amount is not None and (unit or mapped[1] != "amount"):
                    norm = (amount * unit[1]).quantize(Decimal("0.0001")) if mapped[1] == "amount" else amount
                    figures.setdefault((mapped[0], periods[k]), (cell.text.strip(), str(norm), lines[i].text))
        return SplitStatement(ln.text, bases, figures) if bases else None
    return None


def _issuer_columns(rows: list[list[Cell]], anchors: list[Cell], periods: list[str | None], blocks: list[list[int]],
                    bases: dict[int, str] | None, issuer: str) -> tuple[set[int], str]:
    """Columns that hold the issuer's own figures, and a note when their owner stays uncertain.

    A comparison prints the same years once for the issuer and once for each peer. Its columns are read only under a heading
    that names the issuer. Without such headings a repeated year has no known owner, so no column is read. Two bases of one
    company also repeat the years; their own basis headings tell them apart.
    """
    every = set(range(len(anchors)))
    owners = next((cells for cells in rows if any(is_issuer_heading(c.text, issuer) for c in cells)), None) or next(
        ([c for c in cells if _COMPANY_NAME.search(c.text)] for cells in rows
         if any(_COMPANY_NAME.search(c.text) and len(c.text) <= 80 for c in cells)), [])
    own = [i for i, c in enumerate(owners) if is_issuer_heading(c.text, issuer)]
    if len(owners) > 1 or owners and not own:
        if len(own) != 1:
            # Another company's heading alone. Without the issuer's name on record it may still be the issuer itself.
            return (every, owners[0].text) if not own and not issuer and len(owners) == 1 and len(blocks) == 1 else (set(), "")
        if len(blocks) > 1 and len(owners) not in {len(blocks), len(anchors)}:
            return set(), ""
        return {k for k, i in _spread(owners, anchors, blocks).items() if i == own[0]}, ""
    if len(blocks) > 1:
        seen = [(p, (bases or {}).get(k)) for k, p in enumerate(periods) if p]
        if bases is None or len(set(seen)) < len(seen) or any(b == _UNCLEAR for _p, b in seen):
            return set(), ""
    return every, ""


# "Financials of our Company are taken from Restated Consolidated Financial Statements." Nothing else may stand in the note.
_SOURCE_NOTE = re.compile(
    r"\W*(?:sources?\s*:\s*)?(?:(?:the|all|above|aforesaid|said|these|key)\s+)*(?:financials?|(?:financial\s+)?(?:information|data|figures|details)|kpis?|key\s+performance\s+indicators)"
    r"(?:\s+(?:(?:of|for|relating\s+to)\s+(?:our|the)\s+(?:company|issuer)|(?:given|shown|presented|stated|set\s+out)?\s*(?:above|in\s+(?:the\s+)?(?:above\s+)?table(?:\s+above)?)))?"
    r"\s+(?:is|are|has\s+been|have\s+been)\s+(?:taken|derived|extracted|sourced|obtained)\s+from\s+(?:(?:our|the)\s+)?(?:company['’]?s\s+)?"
    rf"restated\s+{_BASIS_WORD}\s+(?:summary\s+)?financial\s+(?:statements?|information)\W*", re.I)


# Wording that takes a figure out of the source note. "Excluding" inside a definition ("... excluding other income") does not start a line's sentence.
_LIMITS = r"(?:except|excluding|other\s+than|save\s+(?:for|as)|apart\s+from|barring|but|however|unless|subject\s+to|provided|with\s+the\s+exception)\b"
_LIMIT_SENTENCE = re.compile(rf"(?:^|(?<=[.;])\s)\W*(?:(?:\d{{1,2}}|[a-z]|[ivx]{{1,4}})[.)]\s+)?(?-i:(?=[A-Z])){_LIMITS}", re.I)
_OTHER_SOURCE = re.compile(r"\b(?:management\s+(?:accounts?|information|estimates?)|unaudited|books\s+of\s+accounts?|previous\s+GAAP|special\s+purpose)\b", re.I)
_NEW_NOTE = re.compile(r"\W*(?:notes?\b|source\b|\(?(?:\d{1,2}|[a-z]|[ivx]{1,4})[.)]\s)|[*#^•]", re.I)
_QUALIFIED = "QUALIFIED"


def _source_note(lines: list[Line], end: float) -> tuple[str, str] | None:
    """The one basis stated by the source note directly under a table, with the note. `lines` follow its last figures, printed at `end`.

    The note belongs to the table only when nothing but other notes stands between them. Any other wording about the other
    basis among those notes leaves the question open. The whole note is read, over all its lines: when it is limited, on its
    own line or on the next one ("..., / except for EBITDA."), the basis is QUALIFIED and gives nothing.
    """
    texts, last = [], end
    for ln in lines:
        if ln.y - last > 30 or len(ln.cells) > 3 or _numeric_row(ln):
            break
        texts.append(" ".join(ln.text.split()))
        last = ln.y
    # Printed lines -> notes. A line goes on when it has no full stop and the next one does not open a note of its own.
    notes: list[str] = []
    for text in texts:
        above = notes[-1] if notes else ""
        goes_on = bool(above) and not above.endswith((".", ":")) and not _NEW_NOTE.match(text) and (
            text[:1].islower() or above.endswith(",") or not _SOURCE_NOTE.fullmatch(above))
        if goes_on:
            notes[-1] = f"{above} {text}"
        else:
            notes.append(text)
    plain = [(m, n) for n in notes if (m := _SOURCE_NOTE.fullmatch(n))]
    if not plain:
        return (_QUALIFIED, "") if any(_SOURCE_NOTE.search(n) and re.search(rf"\b{_LIMITS}", n, re.I) for n in notes) else None
    if any(_LIMIT_SENTENCE.search(n) or _OTHER_SOURCE.search(n) for n in notes):
        return _QUALIFIED, ""
    named = {"CONSOLIDATED" if w.lower() == "consolidated" else "STANDALONE" for w in re.findall(rf"\b{_BASIS_WORD}\b", " ".join(texts), re.I)}
    m, note = plain[0]
    return ("CONSOLIDATED" if m[1].lower() == "consolidated" else "STANDALONE", note) if len(named) == 1 else None


def _without_footnote_marks(rows: list[tuple[int, str, list[Cell]]]) -> list[tuple[int, str, list[Cell]]]:
    """"ROCE (%) (10)  7.02%  21.02%": the mark after the label is not a figure.

    It is dropped only when it makes its row one cell longer than every row without such a cell, and stands left of all
    their columns. A loss of ten printed "(10)" is in a column, so it stays.
    """
    marked = [bool(re.fullmatch(r"\(\d{1,2}\)", nums[0].text.strip())) for _i, _l, nums in rows]
    plain = [nums for (_i, _l, nums), m in zip(rows, marked) if not m]
    if not any(marked) or len(plain) < 2:
        return rows
    width, left = max(len(n) for n in plain), min(n[0].x0 for n in plain)
    return [(i, label, nums[1:]) if m and len(nums) == width + 1 and nums[0].x1 < left else (i, label, nums)
            for (i, label, nums), m in zip(rows, marked)]


def _undated_heading(line: Line, left: float) -> bool:
    """Column headings without a period: another table starts, and the dates above do not reach into it."""
    cells = [c for c in line.cells if c.xc >= left]
    return (_numeric_row(line) is None and len(cells) >= 3 and not _PERIOD_VOCAB.search(line.text)
            and all(re.search(r"[A-Za-z]{3}", c.text) and not re.fullmatch(r"\W*(?:nil|not\s+\w+|refer\b.*)\W*", c.text, re.I) for c in cells))


def parse_financial_tables(lines: list[Line], page_text: str = "", default_unit: tuple[str, Decimal] | None = None,
                           issuer: str = "") -> list[ParsedCellValue]:
    """Return one `ParsedCellValue` per mapped (row label, period column) that holds the issuer's own figure."""
    # 1) header groups
    groups: list[_HeaderGroup] = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        if _numeric_row(ln) is None and len(ln.cells) >= 2 and _PERIOD_VOCAB.search(ln.text):
            j = i
            while j + 1 < len(lines) and (_numeric_row(lines[j + 1]) is None or _bare_year_line(lines[j + 1])) \
                    and lines[j + 1].y - lines[j].y < 16 and (_PERIOD_VOCAB.search(lines[j + 1].text)
                    or re.fullmatch(r"(?:June|March|September|December)\s+\d+,?|particulars", lines[j + 1].text.strip(), re.I)):
                j += 1
            groups.append(_HeaderGroup(i, j, lines[i:j + 1]))
            i = j + 1
        else:
            i += 1

    out: list[ParsedCellValue] = []
    scopes = table_scopes(lines, page_text)
    page_unit = detect_page_unit(page_text) or default_unit
    for gi, g in enumerate(groups):
        end_idx = groups[gi + 1].first if gi + 1 < len(groups) else len(lines)
        rows: list[tuple[int, str, list[Cell]]] = []
        for idx in range(g.last + 1, end_idx):
            nr = _numeric_row(lines[idx])
            if nr:
                rows.append((idx, nr[0], nr[1]))
            elif rows and _undated_heading(lines[idx], max(rows, key=lambda r: len(r[2]))[2][0].x0 - 20):
                break
        # The scope at the first figure covers a caption printed above or inside the heading.
        scope, caption, primary = scopes[g.last]
        rows = [r for r in rows if scopes[r[0]][0] != OTHER]
        if not rows or scope == OTHER:
            continue
        scope_note = caption if scope == UNCERTAIN else ""
        rows = _without_footnote_marks(rows)
        # 2) column anchors from the widest numeric row
        anchor_row = max(rows, key=lambda r: len(r[2]))[2]
        # header cells -> anchors. Left-aligned years over right-aligned figures can sit nearer to the previous column,
        # so a line with one bare year per column is matched by order and the rest of the heading by those years.
        heads = next(([c for c in hl.cells if _BARE_YEAR.fullmatch(c.text.strip())] for hl in g.lines
                      if _bare_year_line(hl) and len(hl.cells) == len(anchor_row)), anchor_row)
        col_text: dict[int, list[str]] = {}
        spanned: set[int] = set()
        pitch = min((abs(heads[k + 1].xc - heads[k].xc) for k in range(len(heads) - 1)), default=50.0)
        has_bare_years = any(_BARE_YEAR.fullmatch(c.text.strip()) for hl in g.lines for c in hl.cells)
        for hl in g.lines:
            line_cells = [x for c in hl.cells for x in _split_multi_period_cell(c) if not x.text.lower().startswith("particulars")]
            # A line with one cell per column ("September 30, | September 30, | March 31, | ...") heads its own columns.
            own_column = len(line_cells) == len(anchor_row)
            for hc in line_cells:
                if len(line_cells) == 1 and re.fullmatch(r"as\s+(?:at|on|of)", hc.text.strip(), re.I):
                    for k in range(len(anchor_row)):  # a lone "As at" is the heading of the whole table
                        col_text.setdefault(k, []).append(hc.text)
                    continue
                if has_bare_years and not own_column and not re.search(r"\b(?:19|20)\d{2}\b", hc.text) and _SPAN_FRAGMENT.search(hc.text):
                    # Spanning fragment: attach to every column whose centre lies under it (nearest when none does).
                    under = [k for k, n in enumerate(heads) if hc.x0 - pitch * 0.5 <= n.xc <= hc.x1 + pitch * 0.5]
                    if not under:
                        under = [min((abs(n.xc - hc.xc), k) for k, n in enumerate(heads))[1]]
                    for k in under:
                        col_text.setdefault(k, []).append(hc.text)
                        spanned.add(k)
                    continue
                d, k = min((_dist(hc, n), k) for k, n in enumerate(heads))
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
        # Whose figures each column holds, and on which basis, before any figure is taken.
        by_column = [periods.get(k) for k in range(len(anchor_row))]
        blocks = _blocks(by_column)
        headings = _above_columns(lines, g, heads[0].xc - pitch * 0.75)
        bases = _column_bases(headings, anchor_row, blocks)
        own_columns, owner_note = _issuer_columns(headings, anchor_row, by_column, blocks, bases, issuer)
        scope_note = scope_note or owner_note
        # 3) title / unit / basis context: lines just above the header group (nearest first)
        above = [lines[x] for x in range(g.first - 1, max(-1, g.first - 7), -1)]
        ctx_lines = [a.text for a in above if g.lines[0].y - a.y < 70] + [l.text for l in g.lines]
        ctx = " ".join(ctx_lines)
        title = next((a.text for a in above if re.search(r"statement|restated|basis|ratio|kpi|financial|assets", a.text, re.I)), "")
        unit = detect_unit(ctx) or page_unit
        basis = detect_basis(" ".join([title] + ctx_lines)) if title or ctx_lines else "NOT_APPLICABLE"
        noted = _source_note(lines[rows[-1][0] + 1:end_idx], lines[rows[-1][0]].y) if basis == "NOT_APPLICABLE" and bases is None else None
        if basis == "NOT_APPLICABLE" and not (noted and noted[0] == _QUALIFIED):
            # A peer-comparison footnote ("financials of the listed peers are on a consolidated basis") says nothing
            # about the issuer's own statements.
            own = " ".join(x for x in re.split(r"(?<=[.;])\s+", page_text[:1200]) if not re.search(r"\bpeers?\b", x, re.I))
            basis = detect_basis(own)
        basis_note = ""
        if basis == "NOT_APPLICABLE" and noted and noted[0] != _QUALIFIED:
            basis, basis_note = noted
        table_basis, table_note = basis, scope_note
        # 4) rows
        for idx, label, nums in rows:
            mapped = map_label(label)
            quote = lines[idx].text
            if _RUNS_ON.search(label) and idx + 1 < end_idx and 0 < lines[idx + 1].y - lines[idx].y < 15 and len(lines[idx + 1].cells) == 1 \
                    and abs(lines[idx + 1].cells[0].x0 - lines[idx].cells[0].x0) < 4 and not is_num_cell(lines[idx + 1].text):
                # "Net cash generated from" beside the figures and "Operating Activities (A)" below them.
                label = f"{label} {lines[idx + 1].text}"
                mapped, quote = map_label(label), " ".join([label, *(n.text for n in nums)])
            if not mapped:
                continue
            fname, kind = mapped
            for n in nums:
                _d, k = min((_dist(n, a), kk) for kk, a in enumerate(anchor_row))
                period = periods.get(k)
                if not period or k not in own_columns:
                    continue
                basis, scope_note = table_basis, table_note
                if bases is not None:
                    basis = bases[k]
                    if basis == _UNCLEAR:
                        basis, scope_note = "NOT_APPLICABLE", scope_note or "columns on two accounting bases"
                dec = parse_amount(n.text)
                if dec is None:
                    continue
                if kind == "amount":
                    if unit is None or "%" in n.text:  # "100.00%" beside the amount is its share
                        continue  # never guess scale: caller will raise the unit as missing
                    code, mult = unit
                    norm = (dec * mult).quantize(Decimal("0.0001"))
                    out.append(ParsedCellValue(fname, kind, period, basis, n.text.strip(), code, str(norm), "INR_CRORE", quote, label, title, lines[idx].y, primary, scope_note, basis_note, lines[idx].joined))
                elif kind == "shares":
                    if dec > 0 and dec == dec.to_integral_value():
                        out.append(ParsedCellValue(fname, kind, period, basis, n.text.strip(), "SHARES", str(dec), "SHARES", quote, label, title, lines[idx].y, primary, scope_note, basis_note, lines[idx].joined))
                elif kind == "inr":
                    out.append(ParsedCellValue(fname, kind, period, basis, n.text.strip(), "INR", str(dec), "INR", quote, label, title, lines[idx].y, primary, scope_note, basis_note, lines[idx].joined))
                elif kind == "percent":
                    out.append(ParsedCellValue(fname, kind, period, basis, n.text.strip().rstrip("%"), "PERCENT", str(dec), "PERCENT", quote, label, title, lines[idx].y, primary, scope_note, basis_note, lines[idx].joined))
                else:
                    unit_name = "DAYS" if kind == "days" else "RATIO"
                    out.append(ParsedCellValue(fname, kind, period, basis, n.text.strip(), unit_name, str(dec), unit_name, quote, label, title, lines[idx].y, primary, scope_note, basis_note, lines[idx].joined))
    return out
