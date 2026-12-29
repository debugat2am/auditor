"""The schedule on which the issuer plans to use the money it raises, row by row as printed.

The table has one row per object, the total first and then one column per year. It is read only when its own heading shows that
order, every decided row adds up, and the printed total agrees. A sum alone never proves which year a column is. An offer document without a readable table may state one date for all objects.
"""

from __future__ import annotations

import re
from decimal import Decimal

from app.services.business_claims import Claims, _flat
from app.services.restated_table_parser import detect_unit, parse_amount

FIELD = "deployment_schedule"
_CAPTION = re.compile(r"\b(?:schedule of (?:implementation|deployment|utili[sz]ation)|(?:implementation|deployment|utili[sz]ation) schedule)\b", re.I)
_YEAR = re.compile(r"\b(?:Fiscal(?: Year)?|Financial Year|FY)\s*(20\d\d(?:\s*[-–]\s*(?:20)?\d\d)?)\b", re.I)
_UNIT = re.compile(r"\([^()\n]{0,30}\b(?:millions?|crores?|lakhs?|lacs?)\b[^()\n]{0,20}\)", re.I)
_CELL = re.compile(r"(?:\d+|\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})+,\d{3})(?:\.\d+)?|[-–—]|\[●\]|Nil", re.I)
_AMOUNT = re.compile(r"\b(?:total|aggregate|amounts?|cost)\b", re.I)
_PLANNED = re.compile(r"\b(?:deploy\w*|utili[sz]\w*|spent|spend\w*)\b", re.I)
_BY_DATE = re.compile(r"(?:amounts? |Net Proceeds |IPO Proceeds |Issue Proceeds )[^.]{0,200}?\b(?:to be|will be|shall be) (?:fully )?(?:deployed|utili[sz]ed) "
                      r"by ((?:January|February|March|April|May|June|July|August|September|October|November|December) \d{1,2}, 20\d\d)", re.I)


def split_row(words: str) -> tuple[str, list[str]]:
    """("Repayment of borrowings", ["900.00", "900.00", "-"]) from a quoted row."""
    cells = [c.strip() for c in words.split(" | ")]
    at = len(cells)
    while at > 1 and _CELL.fullmatch(cells[at - 1]):
        at -= 1
    head = cells[1:at] if re.fullmatch(r"\(?\w{1,3}[.)]?", cells[0]) and at > 1 else cells[:at]
    return re.sub(r"\s*(?:\(\d\)|[*#^]+)$", "", " ".join(head)), cells[at:]


def years(head: str) -> list[str]:
    return [" ".join(y.split()) for y in _YEAR.findall(head)]


def _total_stands_first(heading: list[str], named: list[str]) -> bool:
    """The heading itself has to show the order: the total, then one column per year up to the right edge."""
    k = len(named)
    rows = [[c.strip() for c in ln.split(" | ")] for ln in heading]
    dated = rows[-1]
    if len(dated) <= k or any(len(years(c)) != 1 for c in dated[-k:]) or any(years(c) for c in dated[:-k]):
        return False
    wide = [r for r in rows if len(r) > k]
    return any(_AMOUNT.search(r[-k - 1]) for r in wide) and not any(_AMOUNT.search(c) and not _PLANNED.search(c) for r in wide for c in r[-k:])


def _year_end(label: str) -> int | None:
    # "Fiscal 2031" and "FY 2030-31" name the same column.
    parts = re.split(r"[-–]", label)
    start = int(parts[0])
    if len(parts) == 1:
        return start
    return start + 1 if parts[1].strip() in {str(start + 1), str(start + 1)[-2:]} else None


def _reconciles(rows: list[list[str]], total: list[str]) -> bool:
    """Check both axes. A redaction hides only that cell, never the rest of its row."""
    grid = [[None if "●" in cell else parse_amount(cell) or Decimal(0) for cell in row]
            for row in [*rows, total]]
    if not any(None not in row and row[0] > 0 for row in grid[:-1]):
        return False

    def agrees(expected, parts):
        if expected is None:
            return True
        known = sum(value for value in parts if value is not None)
        return known <= expected if None in parts else known == expected

    return (all(agrees(row[0], row[1:]) for row in grid)
            and all(agrees(col[-1], col[:-1]) for col in zip(*grid)))


def _table(text: str) -> tuple[str, str, list[str]] | None:
    """(unit, heading line with the years, rows). None when there is no table that is sure."""
    lines = [" ".join(ln.split()) for ln in text.splitlines()]
    units = [m[0] for m in _UNIT.finditer(" ".join(lines)) if detect_unit(m[0])]
    if len({detect_unit(u)[1] for u in units}) != 1:
        return None  # no unit, or two different ones on the page: which belongs to this table is not sure
    for at, line in enumerate(lines):
        named = years(line)
        ends = {_year_end(y) for y in named}
        if " | " not in line or not named or None in ends or len(ends) != len(named):
            continue
        if not _CAPTION.search(" ".join(lines[:at + 1])):
            continue
        top = at
        while top > 0 and " | " in lines[top - 1] and not _CELL.fullmatch(lines[top - 1].split(" | ")[-1].strip()):
            top -= 1
        if not _total_stands_first(lines[top:at + 1], named):
            continue
        rows, total = [], None
        for ln in lines[at + 1:]:
            if " | " not in ln:
                continue  # a label that runs on
            label, cells = split_row(ln)
            if len(cells) != len(named) + 1 or not re.search(r"[A-Za-z]{4}", label):
                break
            if re.match(r"sub[- ]?total", label, re.I):
                break
            if re.match(r"(?:grand )?total\b|net proceeds\b", label, re.I):
                total = cells
                break
            rows.append(ln)
        table = [split_row(r)[1] for r in rows]
        if total and _reconciles(table, total):
            return units[0], line, rows
    return None


def deployment(texts: dict[int, str]) -> Claims:
    # A risk factor may repeat a part of the plan, so the table with the most objects is the plan.
    tables = [(n, found) for n in sorted(texts) if _CAPTION.search(_flat(texts[n])) and (found := _table(texts[n]))]
    if tables:
        n, (unit, head, rows) = max(tables, key=lambda t: len(t[1][2]))
        if rows:
            return Claims([(n, FIELD, row, f"ITEM_{i:02}") for i, row in enumerate(rows, 1)] + [(n, FIELD, head, "YEARS"), (n, FIELD, unit, "UNIT")])
    for n in sorted(texts):
        if _CAPTION.search(flat := _flat(texts[n])) and (m := _BY_DATE.search(flat)):
            return Claims([(n, FIELD, m[0], "IPO_OFFER")])
    return Claims([])
