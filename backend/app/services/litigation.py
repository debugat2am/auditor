"""The litigation summary table and the company's own litigation headings, quoted from the prospectus.

SEBI's disclosure format gives every offer document the same table: one row per party, with counts of criminal, tax, regulatory,
disciplinary and civil matters and one amount. Rows are kept as printed. "Nil" and "N.A." are what the issuer wrote, never an
inference from a missing row.
"""

from __future__ import annotations

import re

from app.services.business_claims import Claims, _flat, _sentences

COLUMNS = ("Criminal", "Tax", "Statutory or regulatory", "Disciplinary (SEBI or exchange)", "Material civil", "Amount")
_CELL = r"(?:Nil|N\.?\s?/?\s?A\.?|[-–—]|(?:₹|Rs\.?)?\s?\d[\d,]*(?:\.\d+)?)[#*@^$~&]*"
_NO = r"(?:(?:Total )?(?:Number|No\.?) of )?"
_HEADER = re.compile(
    rf"{_NO}(?:outstanding )?Criminal (?:proceedings?|cases|litigations?|matters)\W{{1,4}}{_NO}Tax (?:proceedings?|matters|cases|litigations?)\W{{1,4}}"
    rf"{_NO}(?:Actions? (?:taken )?by )?(?:Statutory|Regulatory).{{4,60}}?{_NO}Disciplinary .{{10,190}}?civil (?:litigations?|proceedings|matters|cases).{{0,70}}?"
    r"Aggregate amount(?: involved)?.{0,80}?(?:in )?(?:(?:₹|Rs\.?|INR)\s?)?(?:in )?(?:million|crores?|lakhs?|lacs?)", re.I)
_ROW = re.compile(rf"\b((?:Against|By) (?:our|the) [A-Z][A-Za-z()’' -]{{2,60}}?) ((?:{_CELL} ){{5}}{_CELL})(?= |$)")
_ANY_ROW = re.compile(rf"\b(?:Against|By) (?:our|the) [A-Z][^.\d]{{2,60}}? {_CELL}(?= )")
_MAX_ROWS = 16

_COMPANY = re.compile(r"\W*(?:\(?\w{1,4}[.)]\s*)?litigations? (?:involving|against|relating to) (?:our|the) company\W*", re.I)
_OTHER_PARTY = re.compile(r"\W*(?:\(?\w{1,4}[.)]\s*)?litigations? (?:involving|against|relating to) (?:our|the) (?!company\b).{4,90}", re.I)
_BY_COMPANY = re.compile(r"\W*(?:\(?\w{1,4}[.)]\s*)?(?:litigations?|(?:outstanding )?proceedings) (?:initiated |filed )?by (?:our|the) company\W*", re.I)
_KINDS = {
    "REGULATORY": re.compile(r"\W*(?:\(?\w{1,4}[.)]\s*)?(?:outstanding )?actions? (?:taken |initiated )?by (?:the )?(?:statutory|regulatory) .{0,70}", re.I),
    "CIVIL": re.compile(r"\W*(?:\(?\w{1,4}[.)]\s*)?(?:(?:other )?material )?civil (?:litigations?|proceedings).{0,40}|\W*(?:\(?\w{1,4}[.)]\s*)?other (?:pending )?material (?:litigations?|proceedings).{0,40}", re.I),
    "OTHER": re.compile(r"\W*(?:\(?\w{1,4}[.)]\s*)?(?:outstanding )?(?:criminal (?:litigations?|proceedings)|(?:material |outstanding )*tax (?:litigations?|proceedings|matters)|other matters|disciplinary actions?).{0,60}", re.I),
}


def _table(texts: dict[int, str]) -> tuple[list[tuple[int, str, str, str]], int | None]:
    """The rows, and the page of a table that is there but could not be read in full."""
    best: list[tuple[int, str, str, str]] = []
    unread = None
    for n in sorted(texts):
        flat = _flat(texts[n])
        head = _HEADER.search(flat)
        rows = list(_ROW.finditer(flat, head.end()))[:_MAX_ROWS] if head else []
        if not rows:
            continue
        # A row that has a cell too few would be missed without a trace, so then no row is taken from this page.
        if len(_ANY_ROW.findall(flat, head.end(), rows[-1].end())) != len(rows) or not re.fullmatch(r"(?:Against|By) (?:our|the) Company", rows[0][1], re.I):
            unread = unread or n
        elif len(rows) + 1 > len(best):
            best = [(n, "material_litigations", words, f"SUMMARY_{i:02}") for i, words in enumerate([head[0], *(r[0] for r in rows)])]
    return best, None if best else unread


def summary_rows(texts: dict[int, str]) -> list[tuple[int, str, str, str]]:
    """The table from the page where it is most complete: its column heads with the unit, then one row per party."""
    return _table(texts)[0]


def parse_row(words: str) -> list[str] | None:
    """["Against our Company", "Nil", "6", ...] from a printed row."""
    m = _ROW.fullmatch(_flat(words))
    return [m[1], *(c.strip() for c in re.findall(_CELL, m[2]))] if m else None


def amount_unit(head: str) -> str:
    m = re.search(r"(million|crores?|lakhs?|lacs?)$", head, re.I)
    return f"₹ {m[1].lower()}" if m else "as printed"


def _heading(line: str) -> str | None:
    if len(line.split()) > 16 or line.endswith((".", ",", ";")):
        return None
    return next((kind for kind, pattern in _KINDS.items() if pattern.fullmatch(line)), None)


def _opening(lines: list[str], flat: str) -> str | None:
    """The first sentences below a heading, or "Nil" as printed. A case is quoted from its start, not summarised."""
    text = re.sub(r"^(?:\(?\w{1,4}[.)]\s+)", "", _flat(" ".join(lines)))
    kept = ""
    for sentence in _sentences(text):
        if kept and len(kept) + len(sentence) > 500:
            break
        kept = f"{kept} {sentence}".strip()
        if len(kept) > 200 or re.search(r"\bthere (?:is|are) no\b", kept, re.I):
            break
    return kept if kept.endswith(".") and 30 <= len(kept) <= 900 and kept in flat else None


def company_matters(texts: dict[int, str]) -> list[tuple[int, str, str, str]]:
    """What the prospectus says under its headings on actions by authorities and civil cases against the company."""
    start = next((n for n in sorted(texts) if any(_COMPANY.fullmatch(ln.strip()) for ln in texts[n].splitlines())), None)
    if start is None:
        return []
    lines: list[tuple[int, str]] = []
    inside = False
    for n in range(start, start + 8):
        for line in (ln.strip() for ln in texts.get(n, "").splitlines()):
            if not line:
                continue
            if not inside:
                inside = bool(_COMPANY.fullmatch(line))
            elif _BY_COMPANY.fullmatch(line) or _OTHER_PARTY.fullmatch(line):
                return _matters(lines, texts)
            else:
                lines.append((n, line))
    return _matters(lines, texts)


def _matters(lines: list[tuple[int, str]], texts: dict[int, str]) -> list[tuple[int, str, str, str]]:
    out = []
    marks = [(i, kind) for i, (_n, line) in enumerate(lines) if (kind := _heading(line))]
    for (name, period, kind) in (("statutory_regulatory_flags", "IPO_OFFER", "REGULATORY"), ("material_litigations", "CIVIL_CASE", "CIVIL")):
        at = next((i for i, k in marks if k == kind), None)
        if at is None:
            continue
        end = next((i for i, _k in marks if i > at), len(lines))
        body = lines[at + 1:end]
        if not body:
            continue
        page, flat = body[0][0], _flat(texts[body[0][0]])
        if re.fullmatch(r"nil\W*", body[0][1], re.I):
            words = f"{lines[at][1]} {body[0][1]}"
            words = words if words in flat else None
        else:
            words = _opening([line for n, line in body if n == page], flat)
        if words:
            out.append((page, name, words, period))
    return out


def litigation(texts: dict[int, str]) -> Claims:
    rows, unread = _table(texts)
    return Claims([*rows, *company_matters(texts)],
                  f"The litigation summary table on PDF p.{unread} could not be read in full. Add its counts from that page." if unread else None)
