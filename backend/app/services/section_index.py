"""[Proposal module M2/M3] Chapter / section index for long RHPs (outline first, headings second).

A real RHP runs to hundreds of pages. Looking for "Net worth" in all of them finds decoys in Risk
Factors and MD&A. This module builds a page -> chapter map from the PDF outline (bookmarks) and,
when absent, from chapter headings on the page text, so each extraction domain only searches the
chapters that legitimately hold it. 100% deterministic, no LLM.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

CHAPTER_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("COVER", re.compile(r"^\s*(cover(\s+page)?|red\s+herring\s+prospectus)\s*$", re.I)),
    ("DEFINITIONS", re.compile(r"definitions?\s+and\s+abbreviations|table\s+of\s+contents", re.I)),
    ("GENERAL_INFO", re.compile(r"general\s+information", re.I)),
    ("RISK_FACTORS", re.compile(r"risk\s+factors", re.I)),
    ("OBJECTS", re.compile(r"objects?\s+of\s+the\s+(offer|issue)", re.I)),
    ("BASIS_FOR_OFFER_PRICE", re.compile(r"basis\s+for\s+(the\s+)?(offer|issue)\s+price", re.I)),
    ("CAPITAL_STRUCTURE", re.compile(r"capital\s+structure", re.I)),
    ("OFFER", re.compile(r"(section\s+\w+\s*[-–]\s*)?the\s+offer\b|terms\s+of\s+the\s+(offer|issue)|offer\s+structure|issue\s+structure", re.I)),
    ("PROMOTERS", re.compile(r"our\s+promoters?|promoter\s+group", re.I)),
    ("BUSINESS", re.compile(r"our\s+business|business\s+overview|industry\s+overview", re.I)),
    ("RESTATED_FINANCIALS", re.compile(r"restated\s+(consolidated\s+|standalone\s+)?financial|financial\s+(information|statements)|examination\s+report", re.I)),
    ("MDNA", re.compile(r"management'?s?\s+discussion", re.I)),
    ("LEGAL", re.compile(r"legal\s+and\s+other|outstanding\s+litigation|government\s+and\s+other\s+approvals", re.I)),
]

# Which chapters each catalog domain may legitimately be read from. Domains not listed are unrestricted.
DOMAIN_CHAPTERS: dict[str, frozenset[str]] = {
    "issuer_profile": frozenset({"COVER", "GENERAL_INFO", "BUSINESS", "PROMOTERS"}),
    "offer_structure": frozenset({"COVER", "OFFER", "CAPITAL_STRUCTURE", "GENERAL_INFO"}),
    "financials_kpis": frozenset({"RESTATED_FINANCIALS", "BASIS_FOR_OFFER_PRICE", "CAPITAL_STRUCTURE", "OFFER"}),
    "valuation_peers": frozenset({"BASIS_FOR_OFFER_PRICE", "CAPITAL_STRUCTURE", "OFFER"}),
    "risks_governance": frozenset({"RISK_FACTORS", "COVER", "LEGAL"}),
    "objects_of_issue": frozenset({"OBJECTS"}),
}

MIN_PAGES_FOR_SCOPING = 12
MIN_DISTINCT_CHAPTERS = 3


@dataclass
class SectionSpan:
    key: str
    title: str
    start_page: int
    end_page: int


@dataclass
class SectionIndex:
    source: str = "NONE"  # OUTLINE | HEADINGS | NONE
    spans: list[SectionSpan] = field(default_factory=list)
    page_to_key: dict[int, str] = field(default_factory=dict)

    def chapter_of(self, page_no: int) -> str | None:
        return self.page_to_key.get(page_no)

    @property
    def is_reliable(self) -> bool:
        return len({s.key for s in self.spans}) >= MIN_DISTINCT_CHAPTERS and len(self.page_to_key) >= MIN_PAGES_FOR_SCOPING

    def allows(self, domain: str, page_no: int) -> bool:
        """True if `domain` may be extracted from `page_no` (always True if the index is unreliable)."""
        allowed = DOMAIN_CHAPTERS.get(domain)
        if allowed is None or not self.is_reliable:
            return True
        return self.page_to_key.get(page_no) in allowed

    def to_dict(self) -> dict:
        return {
            "source": self.source,
            "reliable": self.is_reliable,
            "chapters": [s.__dict__ for s in self.spans],
        }


def classify_heading(title: str) -> str | None:
    t = " ".join((title or "").split())
    if not t or len(t) > 110:
        return None
    for key, pat in CHAPTER_PATTERNS:
        if pat.search(t):
            return key
    return None


def _spans_from_marks(marks: list[tuple[int, str, str]], page_count: int, source: str) -> SectionIndex:
    """marks: (page, key, title) sorted by page. A chapter runs until the next chapter start."""
    marks = sorted(marks, key=lambda m: m[0])
    dedup: list[tuple[int, str, str]] = []
    for pg, key, title in marks:
        if dedup and dedup[-1][1] == key:
            continue  # same chapter continues
        dedup.append((pg, key, title))
    idx = SectionIndex(source=source)
    for i, (pg, key, title) in enumerate(dedup):
        end = (dedup[i + 1][0] - 1) if i + 1 < len(dedup) else page_count
        idx.spans.append(SectionSpan(key=key, title=title, start_page=pg, end_page=max(pg, end)))
        for p in range(pg, max(pg, end) + 1):
            idx.page_to_key[p] = key
    return idx


def index_from_outline(pdf_path: str | Path, page_count: int) -> SectionIndex | None:
    try:
        import pymupdf

        with pymupdf.open(str(pdf_path)) as doc:
            toc = doc.get_toc(simple=True)
    except Exception:
        return None
    marks: list[tuple[int, str, str]] = []
    for _lvl, title, page in toc:
        key = classify_heading(str(title))
        if key and 1 <= int(page) <= page_count:
            marks.append((int(page), key, str(title)))
    if len({m[1] for m in marks}) < MIN_DISTINCT_CHAPTERS:
        return None
    if not any(m[0] == 1 for m in marks):
        marks.append((1, "COVER", "Cover Page"))
    return _spans_from_marks(marks, page_count, "OUTLINE")


def _page_heading_lines(text: str, limit: int = 8) -> list[str]:
    out: list[str] = []
    for ln in (text or "").splitlines():
        s = ln.strip()
        if not s or " | " in s:  # running header lines like "Issuer | Red Herring Prospectus | ..."
            continue
        out.append(s)
        if len(out) >= limit:
            break
    return out


def index_from_headings(page_texts: dict[int, str]) -> SectionIndex:
    marks: list[tuple[int, str, str]] = []
    page_count = max(page_texts) if page_texts else 0
    for pg in sorted(page_texts):
        lines = _page_heading_lines(page_texts[pg])
        if pg == 1 and re.search(r"red\s+herring\s+prospectus", page_texts[pg][:600], re.I):
            marks.append((1, "COVER", "Cover Page"))
            continue
        # A heading is a short, non-sentence line near the top of the page.
        for ln in lines[:4]:
            if len(ln) <= 90 and not ln.endswith((".", ",", ";")):
                key = classify_heading(ln)
                if key:
                    marks.append((pg, key, ln))
                    break
    return _spans_from_marks(marks, page_count, "HEADINGS") if marks else SectionIndex(source="NONE")


def build_section_index(pdf_path: str | Path | None, page_texts: dict[int, str], page_count: int | None = None) -> SectionIndex:
    """Prefer the PDF outline; fall back to chapter headings found in the page text."""
    n = page_count or (max(page_texts) if page_texts else 0)
    if pdf_path and Path(str(pdf_path)).suffix.lower() == ".pdf" and Path(str(pdf_path)).exists():
        idx = index_from_outline(pdf_path, n)
        if idx is not None:
            return idx
    return index_from_headings(page_texts)
