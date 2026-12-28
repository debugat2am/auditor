"""The summary of contingent liabilities, item by item as printed.

An offer document gives this summary on one page: a caption, an amount unit, the date or dates, one row per item, and often a
total. Rows are quoted; nothing is added up for the note. The printed total is used as a figure only if its rows add up to it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from app.services.business_claims import Claims, _flat
from app.services.restated_table_parser import is_num_cell, parse_amount

_CAPTION = re.compile(r"\W*summary of contingent liabilities\W*", re.I)
_UNIT = re.compile(r"\((?:₹|Rs\.?|INR|amounts?)?\s*(?:in )?(?:₹|Rs\.?|INR)?\s*(?:in )?(millions?|crores?|lakhs?|lacs?)\)", re.I)
_MONTHS = r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
_DATE = re.compile(rf"({_MONTHS}) (\d{{1,2}}), ?(\d{{4}})")
# Lines of the table's head. They may stand on several lines ("As at September 30," / "2026").
_HEAD = re.compile(rf"particulars|(?:sr|sl|s)\.? ?no\.?|amounts?(?: as (?:at|on|of).*)?|as (?:at|on|of)\b.*|.*\bnet ?worth\b.*|{_MONTHS}\b.*|(?:\d{{1,2}},? )?(?:19|20)\d\d|.*\b(?:year|period|months) ended\b.*"
                   r"|(?:contingent liabilities|commitments?)\s*(?:\(\w\))?:?", re.I)
_END = re.compile(r"\W*(?:notes?\b|for (?:further|more|details)|the remainder|capital commitments?|\*|\(1\)|#)", re.I)
_TOTAL = re.compile(r"(?:sub[- ]?|grand )?total\b", re.I)
_SCALE = {"million": Decimal("0.1"), "crore": Decimal(1), "lakh": Decimal("0.01"), "lac": Decimal("0.01")}


@dataclass
class Summary:
    unit: str
    head: str = ""  # the unit and the column heads as printed
    rows: list[tuple[str, list[str]]] = field(default_factory=list)  # label, figures as printed
    total: tuple[str, list[str]] | None = None

    @property
    def total_crore(self) -> str | None:
        """The printed total in crore, or None when the rows do not add up to it."""
        if not self.total or not (value := parse_amount(self.total[1][0])):
            return None
        added = sum((parse_amount(figures[0]) or Decimal(0) for _label, figures in self.rows), Decimal(0))
        scale = next(v for k, v in _SCALE.items() if self.unit.lower().startswith(k))
        return str(value * scale) if abs(added - value) <= Decimal("0.05") else None


def read_summary(text: str) -> Summary | None:
    """The table below the caption, or None when its unit, its latest column or one of its rows is not sure."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and " | " not in ln]
    start = next((i for i, ln in enumerate(lines) if _CAPTION.fullmatch(ln)), None)
    unit_at = next((i for i, ln in enumerate(lines) if start is not None and i > start and _UNIT.search(ln)), None)
    if unit_at is None:
        return None
    out = Summary(_UNIT.search(lines[unit_at])[1])
    label: list[str] = []
    figures: list[str] = []
    head: list[str] = []

    def close() -> bool:
        """Keep the finished row; False once the total is reached."""
        nonlocal label, figures
        if figures:
            name = " ".join(label)
            if _TOTAL.match(name):
                out.total = (name, figures)
                return False
            out.rows.append((name, figures))
            label, figures = [], []
        return True

    for line in lines[unit_at + 1:]:
        started = bool(out.rows or figures)
        if re.fullmatch(r"\(?(?:\d{1,2}|[a-z])[.)]", line) and (figures or not label):
            if not close():  # a serial number opens a row
                break
        elif not started and _HEAD.fullmatch(line):
            head, label = [*head, *label, line], []
        elif is_num_cell(line):
            if not label:
                return None
            figures.append(line)
        elif _END.match(line):
            break
        else:
            if not close():
                break
            label.append(line)
    if out.total is None:
        close()
    dates = [datetime.strptime(" ".join(d), "%B %d %Y") for d in _DATE.findall(" ".join(head))]
    # The first figure is used, so the first date has to be the latest and every row needs the same number of columns.
    rows = [f for _l, f in [*out.rows, *([out.total] if out.total else [])]]
    # With one date a merged cell may shorten a row ("% of net worth" beside one net worth for all rows); the amount stays first.
    even = len({len(f) for f in rows}) == 1 or len(set(dates)) == 1 and all("%" in f[-1] for f in rows)
    if not out.rows or len(out.rows) > 20 or not even or any("%" in f[0] for f in rows) or not dates or dates[0] != max(dates):
        return None
    out.head = " ".join([lines[unit_at], *head])
    if any(len(name) > 260 or not re.search(r"[a-z]{3}", name, re.I) for name, _f in out.rows):
        return None
    return out


def printed_unit(head: str) -> str:
    """"₹ million" from the quoted table head."""
    m = _UNIT.search(head)
    return f"₹ {m[1].lower()}" if m else "as printed"


def parse_item(words: str) -> tuple[str, list[str]]:
    """("Bank guarantees", ["34.12"]) from a quoted row."""
    tokens = words.split()
    at = len(tokens)
    while at > 1 and is_num_cell(tokens[at - 1]):
        at -= 1
    # "order under Section 73 3.71": a whole number before an amount with decimals belongs to the words.
    while at + 1 < len(tokens) and tokens[at].isdigit() and "." in tokens[at + 1]:
        at += 1
    return " ".join(tokens[:at]), tokens[at:]


def contingent_liabilities(texts: dict[int, str]) -> Claims:
    """One quoted item per row that has an amount in the latest column. Rows printed as a dash hold nothing to report."""
    for n in sorted(texts):
        found = read_summary(texts[n])
        if not found:
            continue
        flat = _flat(texts[n])
        items = [(n, "contingent_liabilities_nature", found.head, "HEAD")] if found.head in flat else []
        for label, figures in found.rows:
            words = f"{label} {' '.join(figures)}"
            if parse_amount(figures[0]) is None:
                continue
            if words not in flat or not items or parse_item(words) != (label, figures):
                return Claims([], f"The summary of contingent liabilities on PDF p.{n} could not be quoted row by row. Read it on that page.")
            items.append((n, "contingent_liabilities_nature", words, f"ITEM_{len(items):02}"))
        return Claims(items if len(items) > 1 else [])
    return Claims([])
