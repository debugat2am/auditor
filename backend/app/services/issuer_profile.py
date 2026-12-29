"""What the issuer says it does, and the industry it names, quoted from the prospectus."""

from __future__ import annotations

import re
from collections import Counter

from app.services.business_claims import Claims, _flat, _sentences

_CHAPTER = re.compile(r"\W*(?:section\s+\w+\W+)?(?:our business|business overview|about our company)\W*", re.I)
_SAYS = re.compile(r"(?:.{0,160}\b(?i:overview|business) )?((?:(?:Founded|Established|Incorporated|Set up) (?:in|on) .{2,90}?, )?(?:We|we|Our Company|our Company|The Company) (?:are|is) "
                   r"(?:an?|one of|the|engaged|primarily|among|in the business)\b.{25,600})", re.S)
# The section's own legal wording: "We are a company incorporated in India and subject to ...", "Our Company is the subject of ...".
_NOT_BUSINESS = re.compile(r"\b(?:subject (?:to|of)|party to|Red Herring Prospectus|forward-looking|incorporated under|supplier under|compliance)\b", re.I)
_REPORT_TITLE = re.compile(r"\breport (?:titled|entitled)\s*[“\"‘']([^”\"’]{8,160})[”\"’]", re.I)
_OF_INDUSTRY = re.compile(r"\b(?:industry|sector|market)\b", re.I)


_OFFERS = re.compile(r"\b(?:products?|services|segments?|verticals|portfolio|offerings|product range)\b[^.;]{0,90}?\b(?:includ(?:e|es|ing)|compris(?:e|es|ing)|consists? of|such as|namely)\b", re.I)
_NOT_OFFERS = re.compile(r"^source:|\b(?:portfolio of (?:\w+ )?(?:intellectual property|technolog\w+)|patents?|trademarks?|employees|customers? (?:includ|such as)|countries|competitors?|borrowings|investments?|clients? (?:includ|such as))\b", re.I)


def business_chapter(texts: dict[int, str]) -> int | None:
    """The page on which the business chapter opens."""
    for n in sorted(texts):
        top = [ln.strip() for ln in texts[n].splitlines() if ln.strip()][:6]
        if any(_CHAPTER.fullmatch(ln) for ln in top) and not re.search(r"table of contents", texts[n], re.I):
            return n
    return None


def products_offered(texts: dict[int, str], start: int | None) -> tuple[int, str, str, str] | None:
    """The first sentence of the business chapter in which the issuer lists what it sells."""
    for n in range(start, start + 10) if start else ():
        for sentence in _sentences(texts.get(n, "")):
            if (_OFFERS.search(sentence) and re.search(r"\b(?:we|our)\b", sentence, re.I) and sentence[0].isupper() and sentence.endswith(".")
                    and len(sentence) <= 600 and "|" not in sentence and not _NOT_OFFERS.search(sentence)):
                return n, "product_lines", sentence, "IPO_OFFER"
    return None


def business_description(texts: dict[int, str]) -> tuple[int, str, str, str] | None:
    """The first sentence of the business chapter that says what the company is."""
    for start in sorted(texts):
        top = [ln.strip() for ln in texts[start].splitlines() if ln.strip()][:6]
        if re.search(r"table of contents", texts[start], re.I) or not any(_CHAPTER.fullmatch(ln) for ln in top):
            continue
        for n in range(start, start + 4):
            for sentence in _sentences(texts.get(n, "")):
                m = _SAYS.fullmatch(sentence)
                if m and m[1].endswith(".") and not _NOT_BUSINESS.search(m[1]) and "|" not in m[1]:
                    return n, "business_description", m[1], "IPO_OFFER"
    return None


def industry_title(texts: dict[int, str]) -> tuple[int, str, str, str] | None:
    """The industry in the title of the report that the issuer names most often. It is a title, not a classification."""
    seen: Counter[str] = Counter()
    first: dict[str, int] = {}
    for n in sorted(texts):
        for m in _REPORT_TITLE.finditer(_flat(texts[n])):
            if _OF_INDUSTRY.search(m[1]):
                seen[m[1]] += 1
                first.setdefault(m[1], n)
    if not seen:
        return None
    title = seen.most_common(1)[0][0]
    return first[title], "sector_industry", title, "IPO_OFFER"


def issuer_profile(texts: dict[int, str], sector_known: bool, products_known: bool = False) -> Claims:
    described = business_description(texts)
    products = None if products_known else products_offered(texts, described[0] if described else business_chapter(texts))
    return Claims([i for i in (described, None if sector_known else industry_title(texts), products) if i])
