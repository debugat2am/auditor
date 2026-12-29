"""One reading of credit ratings for the filing reader, conflict check, policy rule and scorer.

Stored values and quotes keep the printed characters. Only comparisons use these forms.
"""
from __future__ import annotations

import re

MINUS = "\u2010-\u2015\u2212\ufe63\uff0d"  # characters printed for the minus in BBB-, for use inside [...]
PLUS = "\ufe62\uff0b"
_GRADE = r"A{1,3}[1-4]?|B{1,3}|C{1,3}|D"
_OUTLOOK = r"Stable|Positive|Negative|Watch|Developing"
# A lone small letter is a grade only with a sign or straight before "/" or the end: "a stable outlook" has none.
_LOWER = re.compile(r"(?<![A-Za-z0-9])(?:a{2,3}|a{1,3}[1-4]|b{2,3}|c{2,3}|[abcd](?=\+|-(?![A-Za-z])|\s*/|\s*$))(?![A-Za-z0-9])", re.I)


def canonical_rating(text: str) -> str:
    """The text with plain signs, and its grades (nothing else) in capitals."""
    plain = re.sub(f"[{PLUS}]", "+", re.sub(f"[{MINUS}]", "-", text or ""))
    # "BB + /" is BB+. A loose minus is a sign only at the end or before a separator: in "A - Stable" it is none.
    plain = re.sub(r"(?<=[A-Da-d]) +(\+|-(?=\s*(?:[/;|(]|$)))", r"\1", plain)
    return _LOWER.sub(lambda m: m[0].upper(), plain)


def rating_grades(text: str) -> set[str]:
    """Grades with their + or -. A dash that leads into a word, as in "A - Stable" or "A-Stable", is a separator."""
    t = canonical_rating(text)
    return {
        m[1] + (m[2] or "")
        for m in re.finditer(rf"(?<![A-Za-z0-9])({_GRADE})(\+|-(?![A-Za-z]))?(?![A-Za-z0-9])", t)
        # "A long-term rating" starts with an article.
        if len(m[0]) > 1 or not re.match(rf"\s+(?!{_OUTLOOK}|Issuer)[A-Za-z]", t[m.end():], re.I)
    }


def rating_disagreement(a: str, b: str) -> str | None:
    """Name what differs between two printed ratings: "grade", "outlook" or nothing that can be told."""
    ga, gb = rating_grades(a), rating_grades(b)
    long_a, long_b = ({g for g in s if not re.search(r"\d", g)} for s in (ga, gb))
    if (long_a and long_b and long_a != long_b) or (not long_a and not long_b and ga and gb and ga != gb):
        return "grade"
    oa, ob = ({w.lower() for w in re.findall(rf"\b(?:{_OUTLOOK})\b", s, re.I)} for s in (a, b))
    return "outlook" if oa and ob and oa != ob else None
