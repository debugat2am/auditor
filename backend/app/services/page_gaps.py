"""Missing-page warning: a jump in the printed page numbers that the file's own pages do not explain."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

_NEIGHBOURS = 3
_LAST_PAGE_JUMP = 5  # a larger jump on the last page alone is more likely a table figure
_ROMAN = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}


@dataclass(frozen=True, slots=True)
class PageGap:
    count: int
    after: str | None  # printed number before the gap; None when the first pages are missing
    before: str
    pdf_page: int  # file page on which the numbering picks up again
    first: str
    last: str
    sure: bool  # False when a single page number at the end of the file is the only sign
    exact: bool  # False when pages without a number sit in the gap, so the missing numbers cannot be named

    def text(self) -> str:
        pages = "1 page appears" if self.count == 1 else f"{self.count} pages appear"
        named = f" (printed {self.first})" if self.first == self.last else f" (printed {self.first} to {self.last})"
        where = f"before printed page {self.before}" if self.after is None else (
            f"between printed pages {self.after} and {self.before}"
        )
        doubt = "" if self.sure else ", judged from one page number only"
        return f"{pages} to be missing {where}, at PDF page {self.pdf_page}{named if self.exact else ''}{doubt}"


@dataclass(slots=True)
class _Page:
    index: int
    number: int
    label: str

    @property
    def offset(self) -> int:
        return self.number - self.index


def _roman(text: str) -> int | None:
    text = text.lower()
    if not re.fullmatch(r"m*(cm|cd|d?c{0,3})(xc|xl|l?x{0,3})(ix|iv|v?i{0,3})", text) or not text:
        return None
    values = [_ROMAN[c] for c in text]
    return sum(-v if v < after else v for v, after in zip(values, [*values[1:], 0], strict=True))


def _to_roman(number: int) -> str:
    out = ""
    for value, letters in ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"), (40, "xl"),
                           (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")):
        out += letters * (number // value)
        number %= value
    return out


def _read(label: str) -> tuple[str, int] | None:
    """Numbering style and number: '12' -> ('', 12), 'F-12' -> ('F-', 12), 'iv' -> ('roman', 4)."""
    label = label.strip()
    if m := re.fullmatch(r"([A-Za-z]-?)?(\d{1,4})", label):
        number = int(m[2])
        # A bare 2025 at the edge of a page is a year, not a page number.
        return None if number < 1 or (not m[1] and number >= 1900) else ((m[1] or "").upper(), number)
    number = _roman(label)
    return ("roman", number) if number else None


def _supported(pages: list[_Page], end: int) -> list[_Page]:
    """Pages whose number runs in step with a neighbour's. A lone table figure read as a page number does not.

    The file's last page has no page after it to agree with, so a small jump there is kept.
    """
    kept = [
        p for i, p in enumerate(pages)
        if any(
            q.offset == p.offset
            for q in pages[max(0, i - _NEIGHBOURS): i] + pages[i + 1: i + 1 + _NEIGHBOURS]
        )
    ]
    last = pages[-1]
    if kept and last.index == end and pages[-2] is kept[-1] and 0 < last.offset - kept[-1].offset <= _LAST_PAGE_JUMP:
        kept.append(last)
    return kept


def find_page_gaps(pages: Iterable[tuple[int, str | None]]) -> list[PageGap]:
    """Gaps in (pdf page, printed label) pairs. Restarts, new styles and unnumbered pages are not gaps."""
    pages = sorted(pages, key=lambda p: p[0])
    styles: dict[str, list[_Page]] = defaultdict(list)
    for index, label in pages:
        if label and (read := _read(label)):
            styles[read[0]].append(_Page(index, read[1], label.strip()))
    kept = {style: run for style, listed in styles.items() if (run := _supported(listed, pages[-1][0]))}
    numbered = {p.index for run in kept.values() for p in run}

    gaps: list[PageGap] = []
    for style, run in kept.items():
        def name(number: int, style: str = style) -> str:
            return _to_roman(number) if style == "roman" else f"{style}{number}"

        first = run[0]
        # The main numbering may count every page before it. Any other style counts only its own unnumbered pages.
        earlier = first.index - 1
        if style:
            earlier = next((n for n in range(first.index - 1) if first.index - 1 - n in numbered), earlier)
        if (count := first.number - 1 - earlier) > 0:
            gaps.append(PageGap(count, None, first.label, first.index, name(1), name(first.number - 1), True, earlier == 0))

        section_ends: list[_Page] = []
        for before, after in zip(run, run[1:], strict=False):
            if after.offset < before.offset:
                section_ends.append(before)
            if after.offset <= before.offset:
                continue
            # Numbering that carries on from before an inserted section continues that earlier section.
            resumed = [e for e in section_ends if before.number < e.number < after.number]
            origin = max(resumed, key=lambda e: e.number) if resumed else before
            between = after.index - before.index - 1
            count = after.number - origin.number - 1 - between
            if count > 0:
                gaps.append(PageGap(
                    count, origin.label, after.label, after.index,
                    name(origin.number + 1), name(after.number - 1),
                    after is not run[-1] or sum(p.offset == after.offset for p in run) > 1, between == 0,
                ))
    return sorted(gaps, key=lambda g: g.pdf_page)


def page_gap_warning(file_name: str, pages: Iterable[tuple[int, str | None]], doc_type: str) -> str | None:
    """One sentence for the upload message and the exception list, or None. Only a PDF has printed page numbers.

    A price band advertisement carries the page numbers of its newspaper, so it does not start at page 1.
    """
    if not file_name.lower().endswith(".pdf"):
        return None
    gaps = [g for g in find_page_gaps(pages) if g.after is not None or doc_type != "PRICE_BAND_AD"]
    if not gaps:
        return None
    shown = "; ".join(g.text() for g in gaps[:5])
    more = f"; and {len(gaps) - 5} more gap(s)" if len(gaps) > 5 else ""
    return (
        f"Possible missing pages in '{file_name}': {shown}{more}. "
        "Check the file against the original; anything on those pages was not read."
    )
