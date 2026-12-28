"""The issuer's stated strengths and the industry figures its prospectus quotes, copied word for word with their page.

These are claims, not findings. Nothing here is reworded, and nothing here feeds a ratio or a policy check.
A strength is a printed title inside the strengths section, told from the text below it by its type style.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field

MAX_STRENGTHS = 20
MAX_INDUSTRY = 5
_MAX_SECTION_PAGES = 15

_WORD = r"(?:our|key|core|business|competitive|principal|company'?s|and)"
# "2.", "(b)", "IV." or "3.1" in front of a heading.
_NUMBERING = r"\W*(?:(?:\d{1,2}(?:\.\d{1,2})*|[A-Z]|[IVX]{1,4})[.):]*\s+)?"
_KIND = (r"(?:our|key|the|core|material|principal|major|main|certain|significant|potential|other|specific|general|business|company'?s|industry|"
         r"operational|financial|competitive|internal|external|growth|summary of)")
_AGAINST = r"(?:risks?(?: factors?)?|weakness(?:es)?|threats?|challenges|concerns|limitations|uncertainties|vulnerabilities)"
# "Material Risk Factors", "Key risks and uncertainties", "Risks relating to our business". "Strong risk management" is not one.
_ADVERSE = (rf"(?:{_KIND}\s+){{0,4}}{_AGAINST}(?:\s*(?:and|&|/|,)\s*(?:{_KIND}\s+){{0,3}}{_AGAINST})*"
            r"(?:\s+(?:relating|related|associated|faced|concerning|affecting|to|for|in|of)\b.*)?")
# Words that do not belong in a strength or in a market size. Any heading that has one may open another section, whatever
# its wording and type style. Only the usual ways of claiming control over a risk are let through.
_DOUBTFUL = re.compile(r"\b(?:risks?|weakness\w*|threats?|challeng\w+|concerns?|limitations?|uncertaint\w+|vulnerab\w+|depend(?:s|ence|ency|ent|encies)|"
                       r"advers\w+|litigations?|inability|unable|fail(?:s|ed|ures?)?|defaults?|declin\w+|disruptions?|volatil\w+|shortages?|mitigants?)\b", re.I)
_CONTROLLED = re.compile(r"\brisks?[ -](?:management|controls?|assessment|framework)\b", re.I)
_STRENGTHS = re.compile(rf"\W*(?:[A-Z\d]{{1,3}}[.)]\s*)?(?:{_WORD}\s+){{0,3}}strengths\s*:?", re.I)
_AFTER = re.compile(
    rf"{_NUMBERING}(?:(?:(?:{_WORD}|growth|the|internal|external)\s+){{0,3}}(?:strateg(?:y|ies)|opportunities)|{_ADVERSE}|"
    r"(?:description|overview) of our business|our business operations|our operations|our products(?: and services)?|"
    r"business overview|overview|swot analysis)\s*[:.]?", re.I)
# Where strengths and section headings look alike, any short "Our facilities" line is taken as the next section.
_SHORT_HEADING = re.compile(r"\W*(?:our|key|the)\s+\w+(?:\s+(?:and\s+)?\w+){0,2}\s*:?", re.I)
_BULLET = re.compile(r"^(?:[•·●▪■◆➢✓\-–—*]|\(?(?:\d{1,2}|[a-z]|[ivx]{1,4})[.)])\s+", re.I)

_INDUSTRY = re.compile(rf"\W*(?:section\s+\w+\W+)?{_NUMBERING}(?:industry overview|our industry|overview of (?:the |our )?industry|industry)\W*", re.I)
_NEXT_CHAPTER = re.compile(
    rf"\W*(?:section\s+\w+\W+)?{_NUMBERING}(?:(?:{_KIND}\s+){{0,4}}risk factors|" r"our business|business overview|about our company|our management|our promoters?.*|"
    r"key (?:industry )?regulations.*|.*regulations and policies.*|history and certain corporate matters|general information|capital structure|"
    r"(?:the|terms of the) (?:offer|issue)|objects? of the (?:offer|issue)|basis for (?:the )?(?:offer|issue) price|statement of (?:special |possible )?.*tax.*|"
    r"dividend policy|(?:restated |our )?(?:consolidated |standalone )?financial (?:information|statements)|management.?s discussion.*|"
    r"(?:other )?(?:legal|financial) (?:and other )?information|outstanding litigation.*|government (?:and other )?approvals.*|"
    r"other regulatory.*|definitions and abbreviations|summary of .*|forward.looking statements|capitali[sz]ation statement|financial indebtedness)\W*", re.I)
_MARKET = re.compile(r"\b(?:market|industry|sector|demand)\b", re.I)
_SIZE = re.compile(r"\bCAGR\b|\bvalued at\b|\bmarket size\b|\b(?:expected|projected|estimated|forecast(?:ed)?|likely|poised)\s+(?:to|at)\b|\bgr[eo]wn?\b|\bgrowth\b", re.I)
_FIGURE = re.compile(r"\d\s*(?:%|per ?cent|billion|million|trillion|crores?|lakhs?|bn\b|mn\b)", re.I)
_ECONOMY = re.compile(r"\b(?:GDP|GVA|inflation|population|repo rate|per capita|CPI|IIP|exchange rate)\b", re.I)
_REPORT = re.compile(r"\breport\b", re.I)
# The sentence itself must say that this chapter's information comes from the report. Naming a report is not enough.
_TAKEN_FROM = re.compile(r"\b(?:section|chapter|industry|information|data|figures|contents?|statistics)\b.*\b(?:is|are|was|were|has been|have been)\b.{0,60}?"
                         r"\b(?:derived|taken|extracted|sourced|obtained|reproduced|based)\b.*\breport\b", re.I)
# What the report is about: the words of its quoted title, without those that any such report uses.
_TITLE = re.compile(r"(?:titled|entitled|named|report)\W{1,4}[“\"‘']([^”\"’]{8,250})[”\"’]", re.I)
_ANY_TITLE = frozenset("""
    assessment analysis overview outlook report research study industry industries market markets sector sectors global world india indian international
    domestic and the for with from into select selected segment segments landscape opportunity opportunities trends review independent dated year fiscal
    january february march april may june july august september october november december
""".split())
# A sentence that needs the one before it, also behind a printed label ("Growth: This supports ...").
_LEANS_BACK = re.compile(r"(?:[A-Z][^.:]{2,80}: )?(?:This|These|Those|It|They|Such|However|Further|Furthermore|Moreover|Similarly|Meanwhile|As a result|Collectively|"
                         r"Therefore|Thus|Hence|Consequently|Additionally|In addition)\b")
_FINISHED = (".", ":", ";", "!", "?")
_POINT = re.compile(r"[•·●▪■◆➢✓►‣\uf0b7\uf0a7\uf0d8](?:\s+|$)|[o–—\-*]$")
_SECTION_NUMBER = re.compile(r"\d{1,2}(?:\.\d{1,2}){1,4}\.?|\d{1,2}\.")
_NUMBERED_HEADING = re.compile(r"\d{1,2}(?:\.\d{1,2}){0,4}\.?\s+(?=[A-Z])")
_ABBREVIATION = re.compile(r"(?:\b(?:Rs|No|Nos|Fig|Ltd|Pvt|Mr|Ms|Dr|St|vs|Inc|Co|approx|viz)|\b[A-Z]|\b[ie]\.[eg])\.$")


@dataclass(slots=True)
class _Line:
    text: str
    size: float
    bold: bool
    italic: bool
    full: bool  # reaches far enough across the page to have wrapped

    @property
    def style(self) -> tuple:
        return self.size, self.bold, self.italic


def _doubtful(text: str) -> bool:
    return bool(_DOUBTFUL.search(_CONTROLLED.sub("", text)))


@dataclass(slots=True)
class Claims:
    items: list[tuple[int, str, str, str]] = field(default_factory=list)  # (PDF page, field name, words, key)
    problem: str | None = None


def _flat(text: str) -> str:
    return " ".join(text.split())


def _page_lines(pdf, page_no: int) -> list[_Line]:
    """Printed lines with their type style, without the running header and footer."""
    page = pdf.load_page(page_no - 1)
    height = page.rect.height
    lines = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            spans = [s for s in line["spans"] if s["text"].strip()]
            if not spans or line["bbox"][3] < height * 0.05 or line["bbox"][1] > height * 0.95:
                continue
            main = max(spans, key=lambda s: len(s["text"]))
            lines.append(_Line(
                _flat("".join(s["text"] for s in line["spans"])), round(main["size"] * 2) / 2,
                all(s["flags"] & 16 or re.search(r"bold|black|heavy", s["font"], re.I) for s in spans),
                all(s["flags"] & 2 or re.search(r"italic|oblique", s["font"], re.I) for s in spans),
                line["bbox"][2] > page.rect.width * 0.65,
            ))
    return lines


def _is_title(text: str) -> bool:
    return 3 <= len(text.split()) <= 45 and len(text) <= 300 and bool(re.match(r"[A-Za-z“\"]", text)) and "|" not in text


def _strengths_from(pages: list[tuple[int, list[_Line]]], at: int) -> tuple[list[tuple[int, str]], tuple[int, str] | None]:
    """Titles below the heading at line `at` of the first page, up to the next section, and the page and words of a heading
    that may or may not open one. The list always stops there.

    Nothing is returned when titles and section headings share one type style and no clear heading closes the section:
    the next section's titles could then be taken for strengths. The caller then names the page for an analyst to read.
    """
    heading = pages[0][1][at]
    title_style = None
    kept: list[tuple[int, str]] = []
    open_title: list[_Line] = []
    title_page = body_lines = 0

    for position, (page_no, lines) in enumerate(pages):
        body = max({ln.size for ln in lines}, key=lambda s: sum(len(ln.text) for ln in lines if ln.size == s), default=0)
        for ln in lines[at + 1:] if position == 0 else lines:
            styled = ln.bold or ln.italic or ln.size > body + 0.4
            if not styled:
                body_lines += 1
                # A title is followed by its paragraph. A bold table header is followed by short cells.
                if open_title and len(ln.text) >= 40 and _is_title(title := _BULLET.sub("", " ".join(t.text for t in open_title))):
                    kept.append((title_page, title))
                    open_title = []
                elif body_lines >= 2:
                    open_title = []
                continue
            alike = title_style == heading.style
            wrapped = bool(open_title) and body_lines == 0 and title_page == page_no and not _BULLET.match(ln.text) and (
                open_title[-1].full or ln.text[0].islower())
            if _AFTER.fullmatch(ln.text) or title_style and not wrapped and (
                    ln.size > title_style[0] + 0.4 or (ln.style == heading.style and not alike) or (alike and _SHORT_HEADING.fullmatch(ln.text))):
                return kept, None
            if _doubtful(ln.text):
                return [] if ln.style == heading.style else kept, (page_no, ln.text)
            if title_style == ln.style and not wrapped and open_title and body_lines == 0:
                # Two headings in a row, in the style of the titles: the first may open another section, whatever it is called.
                return [] if alike else kept, (title_page, " ".join(t.text for t in open_title))
            if title_style is None:
                title_style = ln.style
            if ln.style != title_style:
                continue
            if wrapped:
                open_title.append(ln)
            else:
                open_title, title_page = [ln], page_no
            body_lines = 0
    return ([] if title_style == heading.style else kept), None


_NUMBERED = re.compile(r"(\d{1,2})\s*[.)]\s*(.*)")


def _numbered_strengths(pages: list[tuple[int, list[_Line]]], at: int) -> list[tuple[int, str]]:
    """Titles numbered 1, 2, 3 below the heading at line `at`, all in the type style of the first one.

    The number says where a title starts, so nothing has to be guessed from the style. Any line in the style of the section
    heading, a known next section or a number that starts again ends the list.
    """
    heading = pages[0][1][at]
    titles: list[tuple[int, list[str]]] = []
    style = None
    open_title = False
    for position, (page_no, lines) in enumerate(pages):
        for ln in lines[at + 1:] if position == 0 else lines:
            styled = ln.bold or ln.italic
            number = _NUMBERED.fullmatch(ln.text) if styled else None
            if number and int(number[1]) == len(titles) + 1 and (style is None or ln.bold == style.bold):
                titles.append((page_no, [number[2]] if number[2] else []))
                style, open_title = style or ln, True
            elif number and int(number[1]) == 1 and titles or styled and (_AFTER.fullmatch(ln.text) or ln.style == heading.style != (style or ln).style):
                return [(n, " ".join(t)) for n, t in titles if t]
            elif open_title and styled and page_no == titles[-1][0]:
                titles[-1][1].append(ln.text)
            elif not re.fullmatch(r"\d{1,4}", ln.text):
                open_title = False
    return []  # the end of the section was not found


def _stopped(what: str, page_no: int, line: str) -> str:
    return (f"Quoting of the {what} stopped on PDF p.{page_no} at \"{line[:80]}\", which may start another section. "
            "Check that page for anything left out.")


def strengths(pdf, texts: dict[int, str]) -> Claims:
    """The titles of the issuer's stated strengths, or why they could not be told apart."""
    seen = [n for n, text in texts.items() if any(_STRENGTHS.fullmatch(ln.strip()) for ln in text.splitlines())]
    for start in seen if pdf is not None else []:
        pages = [(n, _page_lines(pdf, n)) for n in range(start, min(start + _MAX_SECTION_PAGES, pdf.page_count + 1))]
        for at, line in enumerate(pages[0][1]):
            if not _STRENGTHS.fullmatch(line.text) or not (line.bold or line.italic or line.text.isupper()):
                continue
            titles, unclear = _strengths_from(pages, at)
            if len(titles) < 2 and (numbered := _numbered_strengths(pages, at)) and all(_is_title(t) and not _doubtful(t) for _n, t in numbered):
                titles, unclear = numbered, None
            found = [(n, t) for n, t in titles if t in _flat(texts.get(n, ""))]
            if len(found) >= 2:
                return Claims(problem=_stopped("strengths", *unclear) if unclear else None, items=[(n, "issuer_strengths", t, f"STRENGTH_{i:02}") for i, (n, t) in enumerate(found[:MAX_STRENGTHS], 1)])
    if seen:
        return Claims(problem=f"A strengths section is printed on PDF p.{seen[0]}, but its points could not be told apart from the "
                              "text around them. Add them from that page.")
    return Claims()


def _industry_pages(pdf, texts: dict[int, str]) -> list[int]:
    outline = pdf.get_toc(simple=True) if pdf is not None else []
    for i, (level, title, page) in enumerate(outline):
        if page > 0 and _INDUSTRY.fullmatch(title.strip()):
            end = next((p for lvl, _t, p in outline[i + 1:] if lvl <= level and p > page), max(texts) + 1)
            return [n for n in sorted(texts) if page <= n < end]
    pages: list[int] = []
    for n in sorted(texts):
        top = [ln.strip() for ln in texts[n].splitlines() if ln.strip()][:8]
        if not pages:
            if any(_INDUSTRY.fullmatch(ln) for ln in top) and not re.search(r"table of contents", texts[n], re.I):
                pages.append(n)
        elif any(_NEXT_CHAPTER.fullmatch(ln) for ln in top):
            break
        else:
            pages.append(n)
    return pages


def _sentences(text: str) -> Iterator[str]:
    held = ""
    for part in re.split(r"(?<=\.)\s+(?=[A-Z“\"])", _flat(text)):
        held = f"{held} {part}".strip()
        if not _ABBREVIATION.search(held):
            yield held
            held = ""


def _headline(text: str) -> bool:
    """"Defence Exports and Imports": every longer word has a capital, and nothing in it is a sentence or a figure."""
    words = re.findall(r"[A-Za-z][\w'’]*", text)
    return (bool(words) and len(words) <= 16 and text[0].isupper() and not text.endswith((*_FINISHED, ",")) and not _FIGURE.search(text)
            and all(w[0].isupper() for w in words if len(w) > 4))


def _chapter_text(pdf, page_no: int, text: str, *, first: bool, above: set[str]) -> tuple[str, bool, str]:
    """Running text of one page inside the industry chapter, whether that text ends the chapter, and the line that ended it
    if that line only may be a heading of another chapter.

    Headings are left out, so that none is joined to the sentence below it. A bullet, a heading or a section number starts a
    new line in the result, and no sentence reaches over it. `above` collects the lines printed before the
    chapter's own heading, such as a running header, which end nothing when they come back on later pages.
    """
    printed = _page_lines(pdf, page_no) if pdf is not None else []
    lines = [(ln.text, ln.bold, ln.full) for ln in printed] or [(_flat(ln), False, True) for ln in text.splitlines() if ln.strip()]
    if first and (at := next((i for i, (ln, _b, _f) in enumerate(lines) if _INDUSTRY.fullmatch(ln)), None)) is not None:
        above.update(ln for ln, _b, _f in lines[:at])
        lines = lines[at + 1:]
    if len(lines) > 1 and re.fullmatch(r"\d{1,4}", lines[-1][0]) and lines[-2][0].endswith(_FINISHED):
        lines.pop()  # the page number
    kept = []
    before, last, wrapped, numbered = ".", ".", False, False  # `last` is "." after anything that ends a block
    for line, bold, full in lines:
        # A heading starts with a capital or a number, on a line of its own after a finished sentence or another heading.
        # A quoted or lower-case line is a reference inside a sentence.
        alone = bold or before.endswith((".", ":", ";", "!", "?"))
        if line not in above and re.match(r"[A-Z\d(]", line) and len(line.split()) <= 10 and not line.endswith(","):
            if _NEXT_CHAPTER.fullmatch(line) and (alone or not line.endswith(".")):
                return _joined(kept), True, ""
            if alone and _doubtful(line):
                return _joined(kept), True, line
        before = "." if bold else line
        done = last.endswith(_FINISHED)
        # A number alone on a line is a section number, unless it completes a wrapped sentence ("... of USD / 14.4.").
        number = _SECTION_NUMBER.fullmatch(line) and (done or not wrapped or line.strip(".").count(".") > 1)
        if point := _POINT.match(line):
            kept.append("\n")
            line, numbered = line[point.end():], False
            if line:
                kept.append(line)
        elif number or done and (title := _NUMBERED_HEADING.match(line)) and _headline(line[title.end():]):
            kept.append("\n")
            line, numbered = "", True
        elif bold or _headline(line) and (numbered or not full) or numbered and not full and not line.endswith(_FINISHED):
            # In the middle of an unfinished sentence nothing is broken off: the sentence then no longer matches the page and is not quoted.
            if done:
                kept.append("\n")
            line = ""
        else:
            kept.append(line)
            numbered = False
            if line.endswith(":") and not full:  # "As a result:" leads into the points below it
                kept.append("\n")
        last, wrapped = line or ".", full
    return _joined(kept), False, ""


def _joined(parts: list[str]) -> str:
    return "\n".join(words for block in " ".join(parts).split("\n") if (words := block.strip()))


def _subject(source: str | None) -> re.Pattern | None:
    title = _TITLE.search(source or "")
    words = {w for w in re.findall(r"[a-z]{4,}", title[1].lower()) if w not in _ANY_TITLE} if title else set()
    # The first letters also match "defense" for "defence" and "pumps" for "pump".
    return re.compile("|".join(rf"\b{re.escape(w[:max(4, len(w) - 2)])}" for w in sorted(words)), re.I) if words else None


def industry(pdf, texts: dict[int, str]) -> Claims:
    """The first sentences of the industry chapter that size the market or its growth, and the report behind them.

    Such a chapter often starts with the world economy. When the report's title names its subject, only sentences on that
    subject are quoted.
    """
    chapter = _industry_pages(pdf, texts)
    found: list[tuple[int, str]] = []
    source = unclear = subject = None
    above: set[str] = set()
    unfinished = False  # the page before ended inside a sentence

    def on_subject() -> list[tuple[int, str]]:
        return [f for f in found if subject is None or subject.search(f[1])][:MAX_INDUSTRY]

    for n in chapter:
        flat = _flat(texts[n])
        body, ended, line = _chapter_text(pdf, n, texts[n], first=n == chapter[0], above=above)
        quotes = [s for block in body.split("\n") for s in _sentences(block)]
        for s in quotes[1:] if unfinished else quotes:
            if not re.match(r"[A-Z“\"]", s) or not s.endswith(".") or s not in flat:
                continue
            if source is None and len(s) <= 700 and _REPORT.search(s) and _TAKEN_FROM.search(s):
                source, subject = (n, "industry_report_source", s, "IPO_OFFER"), _subject(s)
            elif (50 <= len(s) <= 450 and _MARKET.search(s) and _SIZE.search(s) and _FIGURE.search(s)
                    and not _ECONOMY.search(s) and "Source:" not in s and "•" not in s and not _LEANS_BACK.match(s)
                    and all(s != f[1] for f in found)):
                found.append((n, s))
        unfinished = bool(body) and not re.sub(r"\s*\b\d{1,4}$", "", body).endswith(_FINISHED)
        if line:
            unclear = _stopped("industry profile", n, line)
        if ended or source and len(on_subject()) == MAX_INDUSTRY:
            break
    items = [(n, "industry_statements", s, f"INDUSTRY_{i:02}") for i, (n, s) in enumerate(on_subject(), 1)]
    if items or source:
        return Claims([*items, *([source] if source else [])], unclear)
    if chapter:
        return Claims(problem=f"The industry chapter starts on PDF p.{chapter[0]}, but no sentence with a market size or growth figure "
                              "could be quoted from it. Add the industry profile from that chapter." + (f" {unclear}" if unclear else ""))
    return Claims()
