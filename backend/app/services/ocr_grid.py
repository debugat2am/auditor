"""Rebuild simple table rows from OCR boxes, and detect PDF text layers whose digits were lost.

OCR returns loose boxes. An exchange bid table or an anchor allocation list is only usable when each number stays with
its own row and column, so rows are rebuilt from geometry. Where the geometry is ambiguous nothing is emitted: a name
beside the wrong number is worse than a gap. Rebuilt lines carry `GRID_MARK`, so readers written for printed lines
can leave them out, and the plain OCR text is always kept beside them.
"""

from __future__ import annotations

import re
from statistics import median
from typing import Any

GRID_MARK = "[ocr-grid]"
MAX_BOXES = 400  # A broadsheet page is not one table.

_FIGURE = re.compile(r"(?:₹|Rs\.?)?\s*\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+\.\d+%?|\d+%")
_PLAIN = re.compile(r"\d+")
_SERIAL = re.compile(r"\d{1,3}(?:\.\d)?(?:\([^\W\d]\))?\.?")
_LOST = "\ufffd"


def digits_missing(raw_text: str) -> bool:
    """True when a text layer kept separators but lost the digits between them (",,", "-Dec- ::", "Rs. to Rs.").

    A page that simply has few numbers is not enough: only positions where a digit must have stood count.
    """
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ue000-\uf8ff]", _LOST, raw_text or "")
    if len(re.findall(rf"{_LOST}[,.:-]{_LOST}", text)) >= 3:
        return True
    text = text.replace(_LOST, "")
    bare = sum(1 for ln in text.splitlines() if "," in ln and re.fullmatch(r"[,.\s]+", ln))
    dates = len(re.findall(r"(?:^|\s)-\s*(?:JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)[A-Z]*-(?!\s*\d)", text, re.I))
    money = len(re.findall(r"(?:Rs\.|₹)\s*to\s*(?:Rs\.|₹)(?!\s*\d)", text))
    return bare >= 3 or dates >= 2 or (money >= 1 and dates >= 1)


def strip_grid(text: str) -> str:
    return "\n".join(ln for ln in text.split("\n") if not ln.startswith(GRID_MARK)) if GRID_MARK in text else text


def is_grid(table: list[list[str]]) -> bool:
    return bool(table) and bool(table[0]) and table[0][0] == GRID_MARK


class _Box:
    __slots__ = ("x0", "y0", "x1", "y1", "text")

    def __init__(self, line: dict[str, Any]) -> None:
        xs, ys = [float(p[0]) for p in line["bbox"]], [float(p[1]) for p in line["bbox"]]
        self.x0, self.x1, self.y0, self.y1 = min(xs), max(xs), min(ys), max(ys)
        self.text = " ".join(str(line["text"]).split())

    @property
    def yc(self) -> float:
        return (self.y0 + self.y1) / 2


def _boxes(ocr_lines: list[dict[str, Any]]) -> list[_Box]:
    out = []
    for ln in ocr_lines:
        try:
            box = _Box(ln)
        except (KeyError, TypeError, ValueError, IndexError):
            return []
        if box.text:
            out.append(box)
    return out


def rebuild_rows(ocr_lines: list[dict[str, Any]]) -> list[list[list[str]]]:
    """Tables as [[GRID_MARK, header words], [serial, label, column 1, ...], ...]."""
    if not ocr_lines or len(ocr_lines) > MAX_BOXES:
        return []
    boxes = _boxes(ocr_lines)
    if not boxes:
        return []
    h = median(b.y1 - b.y0 for b in boxes)
    rows: list[list[_Box]] = []
    for box in sorted((b for b in boxes if _FIGURE.fullmatch(b.text)), key=lambda b: b.yc):
        if rows and box.yc - sum(b.yc for b in rows[-1]) / len(rows[-1]) <= 0.55 * h:
            rows[-1].append(box)
        else:
            rows.append([box])
    # A "Total" row closes its table; the next table has its own columns.
    segments: list[list[list[_Box]]] = [[]]
    for row in rows:
        y = median(b.yc for b in row)
        if segments[-1] and y - median(b.yc for b in segments[-1][-1]) > 9 * h:
            segments.append([])
        segments[-1].append(row)
        if any(b.text.lower().rstrip(":") == "total" and abs(b.yc - y) <= 0.8 * h for b in boxes):
            segments.append([])
    tables, floor = [], float("-inf")
    for segment in segments:
        if len(segment) >= 3 and (table := _segment_table(segment, boxes, h, floor)):
            tables.append(table)
        if segment:
            floor = max(b.y1 for b in segment[-1])
    return tables


def _segment_table(rows: list[list[_Box]], boxes: list[_Box], h: float, floor: float) -> list[list[str]] | None:
    figures = [b for r in rows for b in r]
    # Printed figures are right-aligned: right edges identify the columns.
    columns: list[list[float]] = []
    for edge in sorted(b.x1 for b in figures):
        if columns and edge - columns[-1][-1] <= 1.2 * h:
            columns[-1].append(edge)
        else:
            columns.append([edge])
    columns = [c for c in columns if len(c) >= max(2, len(rows) // 4)]
    if not columns:
        return None
    edges = [median(c) for c in columns]
    left = min(b.x0 for b in figures if min(abs(b.x1 - e) for e in edges) <= 1.5 * h)
    top, bottom = min(b.y0 for r in rows for b in r), max(b.y1 for r in rows for b in r)
    words = [b for b in boxes if re.search(r"[A-Za-z]{2}", b.text) and b.x1 <= left + h and b.yc <= bottom + 3 * h
             and b.yc > max(floor, top - 5 * h)]
    if not words:
        return None
    # The label column starts where most labels start; anything left of it is a serial number.
    label_x = median(sorted(b.x0 for b in words if b.yc >= top - h) or [words[0].x0])
    serials = [b for b in boxes if _SERIAL.fullmatch(b.text) and b.x1 < label_x + 0.2 * h and top - 2 * h < b.yc < bottom + 3 * h]
    labels = [b for b in boxes if b.x0 >= label_x - h and b.x1 <= left + h and b not in serials and b.text not in {"-", "–"}
              and max(floor, top - 5 * h) < b.yc < bottom + 3 * h]
    anchors: list[tuple[float, list[_Box], str]] = [(median(b.yc for b in r), r, "") for r in rows]
    for s in serials:
        near = min(range(len(anchors)), key=lambda i: abs(anchors[i][0] - s.yc))
        if abs(anchors[near][0] - s.yc) <= 0.8 * h and not anchors[near][2]:
            anchors[near] = (s.yc, anchors[near][1], s.text)
        else:
            anchors.append((s.yc, [], s.text))  # a row whose figures are all blank ("-")
    anchors.sort(key=lambda a: a[0])
    # Drop header words: a label must follow the first row's own lines without a gap.
    labels.sort(key=lambda b: b.yc)
    first = [b for b in labels if b.yc <= anchors[0][0] + 0.6 * h]
    keep_from = first[-1].yc if first else anchors[0][0]
    for b in reversed(first[:-1]):
        if keep_from - b.yc > 1.7 * h:
            break
        keep_from = b.yc
    header = " ".join(b.text for b in sorted((b for b in boxes if max(floor, top - 9 * h) < b.yc < min(keep_from, top) - 0.6 * h), key=lambda b: (b.yc, b.x0)))
    labels = [b for b in labels if b.yc >= keep_from - 1]
    names = _assign(labels, [a[0] for a in anchors], h)
    if names is None:
        return None
    out = [[GRID_MARK, header]]
    for (_, figs, serial), parts in zip(anchors, names):
        cells = [""] * len(edges)
        stray = False
        # Whole numbers without a separator ("268") count only inside a known column of this row.
        extra = [b for b in boxes if figs and _PLAIN.fullmatch(b.text) and b.x0 >= left and abs(b.yc - median(f.yc for f in figs)) <= 0.55 * h]
        for f in [*figs, *extra]:
            i = min(range(len(edges)), key=lambda k: abs(edges[k] - f.x1))
            if abs(edges[i] - f.x1) > 1.5 * h:
                continue
            if cells[i]:
                stray = True
            cells[i] = f.text
        if parts and not stray:
            out.append([serial, " ".join(b.text for b in sorted(parts, key=lambda b: (round(b.yc / (0.6 * h)), b.x0))), *cells])
    return out if len(out) > 2 else None


def _assign(labels: list[_Box], anchors: list[float], h: float) -> list[list[_Box]] | None:
    """Give wrapped label lines to rows. Figures sit beside the middle or beside the last line of a wrapped label.

    Both readings are tried. When both fit and they disagree, or a line midway between two rows fits either, nothing on
    the page settles which row owns the line, so there is no table.
    """
    centred: list[list[_Box]] = [[] for _ in anchors]
    for b in labels:
        centred[min(range(len(anchors)), key=lambda i: abs(anchors[i] - b.yc))].append(b)
    # A label the OCR missed leaves its row unnamed (the row is then dropped); it does not disturb the others.
    def beside_middle(part: list[_Box], y: float) -> bool:
        return not part or abs((min(b.yc for b in part) + max(b.yc for b in part)) / 2 - y) <= 0.5 * h

    centred_fits = sum(map(bool, centred)) >= 0.7 * len(anchors) and all(map(beside_middle, centred, anchors))
    if centred_fits:
        for i, (upper, lower) in enumerate(zip(anchors, anchors[1:])):
            for b in (b for b in (*centred[i], *centred[i + 1]) if abs(abs(b.yc - upper) - abs(b.yc - lower)) <= 0.3 * h):
                here, there = (i, i + 1) if b in centred[i] else (i + 1, i)
                if beside_middle([x for x in centred[here] if x is not b], anchors[here]) and beside_middle([*centred[there], b], anchors[there]):
                    return None
    last: list[list[_Box]] = [[] for _ in anchors]
    for b in labels:
        i = next((i for i, y in enumerate(anchors) if y >= b.yc - 0.6 * h), None)
        if i is None:
            return centred if centred_fits else None
        last[i].append(b)
    last_fits = all(p and abs(max(b.yc for b in p) - y) <= 0.6 * h for p, y in zip(last, anchors))
    if centred_fits and last_fits and centred != last:
        return None
    return centred if centred_fits else last if last_fits else None


def issue_list_line(ocr_lines: list[dict[str, Any]]) -> str | None:
    """The one-issue row of an exchange issue list, whose cells wrap ("17-" above "DEC-2026", "Rs.255" / "to" / "Rs.268").

    Read only when the printed headings are present and exactly one price range and two or three dates are found.
    """
    if not ocr_lines or len(ocr_lines) > MAX_BOXES:
        return None
    boxes = _boxes(ocr_lines)
    squashed = re.sub(r"[^A-Z]", "", " ".join(b.text for b in boxes).upper())
    if not boxes or "SYMBOL" not in squashed or squashed.count("START") != 1 or "RANGE" not in squashed or "LISTING" not in squashed:
        return None
    h = median(b.y1 - b.y0 for b in boxes)
    prices = sorted((b for b in boxes if re.fullmatch(r"Rs\.?\s*\d[\d,]*(?:\.\d+)?", b.text)), key=lambda b: b.yc)
    if len(prices) != 2 or abs(prices[0].x0 - prices[1].x0) > h or prices[1].yc - prices[0].yc > 5 * h:
        return None
    dates: list[tuple[float, str]] = []
    months = [b for b in boxes if re.fullmatch(r"(?:[A-Z]{3}-\d{4}\s*)+", b.text)]
    for day in (b for b in boxes if re.fullmatch(r"\d{1,2}\s*-", b.text)):
        found = []
        for m in months:
            parts = re.findall(r"[A-Z]{3}-\d{4}", m.text)
            width = (m.x1 - m.x0) / len(parts)
            for i, part in enumerate(parts):
                x = m.x0 + i * width
                if 0 < m.yc - day.yc < 2.5 * h and x - 0.5 * h <= day.x0 <= x + width - 0.5 * h:
                    found.append(part)
        if len(found) != 1:
            return None
        dates.append((day.x0, day.text.replace(" ", "") + found[0]))
    dates.sort()
    if len(dates) not in {2, 3}:
        return None
    low, high = (re.sub(r"\s", "", p.text) for p in prices)
    line = f"ISSUE START DATE {dates[0][1]} | ISSUE END DATE {dates[1][1]} | PRICE RANGE {low} to {high}"
    return line + (f" | DATE OF LISTING {dates[2][1]}" if len(dates) == 3 else "")


def grid_block(tables: list[list[list[str]]], issue_line: str | None = None) -> str:
    lines = [f"{GRID_MARK} " + " | ".join(c for c in row if c and c != GRID_MARK) for t in tables for row in t]
    if issue_line:
        lines.append(f"{GRID_MARK} {issue_line}")
    return "\n".join(lines)
