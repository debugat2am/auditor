"""The issuer's own risk headings, word for word and in printed order, with the first figure given under each.

Indian prospectuses number their risk factors and print each heading in bold, most material first. The heading is the risk in
the issuer's words. Nothing here is reworded, ranked or judged, and nothing feeds a ratio or a policy check.
"""

from __future__ import annotations

import re

from app.services.business_claims import _LEANS_BACK, Claims, _flat, _page_lines, _sentences

MAX_RISKS = 10
_MAX_PAGES = 40
_START = re.compile(r"\W*(?:[A-Z\d]{1,3}[.)]\s*)?internal\s+risk(?:s|\s+factors?)\W*", re.I)
_NUMBER = re.compile(r"(\d{1,3})\s*[.)]\s*(.*)")
_FIGURE = re.compile(r"(?:₹|\bRs\.?|\bINR)\s?\d[\d,.]*\s*(?:million|billion|crores?|lakhs?|lacs?)?|\d+(?:\.\d+)?\s?%", re.I)
# "The table below sets out ..." and "For further details, see ..." point to a figure elsewhere.
_POINTER = re.compile(r"\b(?:tables?|following|set forth|sets? out|for (?:further )?details|see [“\"])\b", re.I)


_POINTS_BACK = re.compile(r"(?:Thereafter|Due to such|Pursuant to (?:such|this|these)|The (?:said|above)|By an)\b")
# Words that any risk heading or paragraph uses, by their first letters. Sharing only these does not tie a figure to a heading.
_ANY_RISK = frozenset(w[:6] for w in """
    company companies business businesses result results resulting operation operations financial condition conditions cash flows adverse adversely affect
    affected affecting could would material materially failure future certain significant including revenue revenues fiscal fiscals financing impact other
    prospects their there these which while under our past
""".split())


def _subject(text: str) -> set[str]:
    return {w[:6] for w in re.findall(r"[a-z]{4,}", text.lower())} - _ANY_RISK


def _figure_sentence(lines: list[str], flat: str, heading: str) -> str | None:
    """The first full sentence with an amount or a percentage that is on the heading's subject and stands on its own."""
    for sentence in _sentences(" ".join(lines)):
        if (40 <= len(sentence) <= 450 and re.match(r"[A-Z“\"]", sentence) and sentence.endswith(".") and _FIGURE.search(sentence)
                and not _POINTER.search(sentence) and not re.search(r"[|•]", sentence) and sentence in flat
                # A flattened table is mostly figures.
                and len(re.findall(r"\d[\d,.]*", sentence)) * 5 <= len(sentence.split())
                and not _LEANS_BACK.match(sentence) and not _POINTS_BACK.match(sentence) and len(_subject(sentence) & _subject(heading)) >= 2):
            return sentence
    return None


def risk_factors(pdf, texts: dict[int, str]) -> Claims:
    """Headings "1." to "10." below "Internal risk factors", and what stopped the reading if they end early."""
    start = next((n for n in sorted(texts) if any(_START.fullmatch(ln.strip()) for ln in texts[n].splitlines())
                  and not re.search(r"table of contents", texts[n], re.I)), None)
    if pdf is None or start is None:
        return Claims()
    risks: list[dict] = []
    open_title = False
    started = False
    for n in range(start, min(start + _MAX_PAGES, pdf.page_count + 1)):
        for ln in _page_lines(pdf, n):
            if not started:
                started = bool(_START.fullmatch(ln.text))
                continue
            if re.fullmatch(r"\d{1,4}", ln.text):  # a page number, also in the middle of a heading that runs over the page
                continue
            number = _NUMBER.fullmatch(ln.text) if ln.bold else None
            if number and int(number[1]) == len(risks) + 1:
                if len(risks) == MAX_RISKS:
                    return _found(risks, texts, None)
                risks.append({"page": n, "title": [number[2]] if number[2] else [], "here": [number[2]] if number[2] else [], "body": []})
                open_title = True
            elif not risks:
                continue
            elif open_title and (ln.bold or risks[-1]["title"] and ln.text[0].islower() and not risks[-1]["title"][-1].endswith((".", ":", "”"))):
                # A line with a word in plain type still belongs to the heading when it goes on in the middle of the sentence.
                risks[-1]["title"].append(ln.text)
                if n == risks[-1]["page"]:
                    risks[-1]["here"].append(ln.text)
            else:
                open_title = False
                # A bold line in the text is a sub-heading or a table header, and ends the running text.
                risks[-1]["body"].append((n, "" if ln.bold else ln.text))
    return _found(risks, texts, f"Risk headings were read up to number {len(risks)}. Check the risk chapter from PDF p.{risks[-1]['page']} for the next one."
                  if 0 < len(risks) < MAX_RISKS else None)


def _found(risks: list[dict], texts: dict[int, str], problem: str | None) -> Claims:
    out, notes = Claims(), [problem] if problem else []
    for i, risk in enumerate(risks, 1):
        title, here, flat = _flat(" ".join(risk["title"])), _flat(" ".join(risk["here"])), _flat(texts.get(risk["page"], ""))
        if len(title.split()) < 4 or not here or here not in flat:
            notes.append(f"Risk heading {i} on PDF p.{risk['page']} could not be quoted. Add it from that page.")
            continue
        if title != here:  # a quote stays on one page, so it ends with the last full sentence there
            here = here[:here.rindex(". ") + 1] if ". " in here else here
            notes.append(f"Risk heading {i} on PDF p.{risk['page']} continues on the next page. Its quote holds the words of p.{risk['page']} only.")
        out.items.append((risk["page"], "risk_factor_headings", here, f"RISK_{i:03}"))
        if _FIGURE.search(here):  # "Our top ten suppliers contributed 68.77% of our expenses": the heading gives the figure itself
            out.items.append((risk["page"], "top_quantified_risks", here, f"RISK_{i:03}"))
            continue
        for n in sorted({n for n, _t in risk["body"]}):
            words: list[list[str]] = [[]]
            for page, text in risk["body"]:
                if page == n and text:
                    words[-1].append(text)
                elif page == n:
                    words.append([])
            if sentence := next((s for block in words if (s := _figure_sentence(block, _flat(texts.get(n, "")), title))), None):
                out.items.append((n, "top_quantified_risks", sentence, f"RISK_{i:03}"))
                break
    out.problem = " ".join(notes) or None
    return out
