"""Readers for the standard SEBI offer-document wording and tables, whatever the issuer.

Every reader yields (field, printed value, quote from the page, normalised number, period, basis). A figure is taken
only from its own sentence or its own table row. "[●]" means not yet decided and is never read as a number.
OCR often drops spaces, so advertisement and letter wording is matched on space-free text and quoted from the original.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

from app.services.contingent import read_summary
from app.services.ocr_grid import GRID_MARK
from app.services.rating_text import MINUS, PLUS, canonical_rating
from app.services.restated_table_parser import detect_unit, normalise_period

NUM = r"\d+(?:,\d+)*(?:\.\d+)?"
_NONE = "NOT_APPLICABLE"
_MONTH_DATE = r"(?:January|February|March|April|May|June|July|August|September|October|November|December) \d{1,2}, ?20\d\d"
# One registered entity, and a printed list of them. A bracket holds a former name.
_ENTITY = r"(?:M/s\.? )?[A-Z][^,;|()“”]{1,90}?\b(?:Limited|LLP|Ltd\b\.?)(?: ?\((?:formerly|Formerly)[^()]{3,120}(?:\([^()]*\))?[^()]*\))?"
_ENTITIES = rf"{_ENTITY}(?:(?:, and|,| and|;) {_ENTITY})*"


def _dec(raw: str) -> str:
    text = raw.replace(",", "").replace("−", "-").rstrip("%").strip()
    return "-" + text.strip("()%") if text.startswith("(") else text


# ------------------------------------------------------------------------------------------------ space-free matching
class Squashed:
    """Page text without spaces, keeping a space only between two numbers, with a way back to the printed span."""

    def __init__(self, text: str) -> None:
        self.text = " ".join(text.split())
        chars: list[str] = []
        self.at: list[int] = []
        for i, c in enumerate(self.text):
            if c == " ":
                before, after = self.text[i - 1 : i], self.text[i + 1 : i + 2]
                if not (before.isdigit() and after.isdigit()):
                    continue
            chars.append(c)
            self.at.append(i)
        self.flat = "".join(chars)

    def search(self, pattern: str, pos: int = 0) -> re.Match[str] | None:
        return re.compile(pattern, re.I).search(self.flat, pos)

    def quote(self, m: re.Match[str], group: int = 0) -> str:
        return self.text[self.at[m.start(group)] : self.at[m.end(group) - 1] + 1]


def _band(low: str, high: str) -> bool:
    """SEBI allows a cap of at most 120% of the floor. OCR can read the rupee sign as a digit ("₹700" as "3700")."""
    a, b = Decimal(_dec(low)), Decimal(_dec(high))
    return a > 0 and a <= b <= a * Decimal("1.2")


def price_ad_terms(text: str):
    sq = Squashed(text)
    # Capital letters pick the announcement line; smaller print repeats the words in other senses.
    bands = {}
    for pat in (rf"PRICEBAND:?\D{{0,3}}({NUM})(?:/-)?(?:TO|-|–)\D{{0,3}}({NUM})(?:/-)?PEREQUITYSHARE",
                rf"AtFloorPriceof\D{{0,3}}({NUM})perEquityShareAtCapPriceof\D{{0,3}}({NUM})perEquityShare"):
        if (m := sq.search(pat)) and _band(m[1], m[2]):
            bands[(_dec(m[1]), _dec(m[2]))] = m
    band = next(iter(bands.values())) if len({(Decimal(a), Decimal(b)) for a, b in bands}) == 1 else None
    if band:
        yield "price_band_floor", band[1], sq.quote(band), _dec(band[1]), "IPO_OFFER", _NONE
        yield "price_band_cap", band[2], sq.quote(band), _dec(band[2]), "IPO_OFFER", _NONE
    if m := sq.search(r"INMULTIPLESOF(\d[\d,]*)EQUITYSHARES"):
        yield "lot_size_shares", m[1], sq.quote(m), _dec(m[1]), "IPO_OFFER", _NONE
    if m := sq.search(r"TOBELISTEDONTHE(MAINBOARD|SMEPLATFORM)(?:OF|\))"):
        yield "ipo_segment", sq.quote(m, 1), sq.quote(m), None, "IPO_OFFER", _NONE
    for name, word in (("bid_open_date", "OPENS"), ("bid_close_date", "CLOSES")):
        if m := sq.search(rf"(?:BID/)?(?:OFFER|ISSUE){word}ON:?(?:[A-Z]{{3,6}}DAY,?)?([A-Z]{{3,9}})(\d{{1,2}}),?(20\d\d)"):
            if re.match(r"jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec", m[1], re.I):
                yield name, f"{m[1]} {m[2]}, {m[3]}", sq.quote(m), None, "IPO_OFFER", _NONE
    if band:
        yield from _offer_size_at_cap(sq, Decimal(_dec(band[2])))
        yield from _market_cap_count(sq, Decimal(_dec(band[2])))


def _whole(token: str) -> Decimal:
    return Decimal(re.sub(r"[.,]", "", token))


def _amount(token: str) -> Decimal | None:
    m = re.fullmatch(r"([\d.,]+)[.,](\d{2})", token)
    return Decimal(re.sub(r"[.,]", "", m[1]) + "." + m[2]) if m else None


class Held(str):
    """A printed value that cannot be used until a reviewer confirms it, or until another cited figure settles it."""

    why: str
    gap: Decimal | None      # shares x cap price less the printed amount, in million rupees
    cap: Decimal | None
    reserved: Decimal | None  # printed amount of the employee reservation, in million rupees
    earlier: bool            # a rating from the past: ignored as soon as a current one is read

    def __new__(cls, value: str, why: str, gap: Decimal | None = None, cap: Decimal | None = None, reserved: Decimal | None = None,
                earlier: bool = False):
        held = super().__new__(cls, value)
        held.why, held.gap, held.cap, held.reserved, held.earlier = why, gap, cap, reserved, earlier
        return held


_MARK = r"(?:[*#^~@&†‡$]{1,3}| )"  # a footnote mark can stand where the space was
_SIZE_ROW = rf"\W{{0,3}}([\d.,]{{5,}}){_MARK}([\d.,]{{4,}}){_MARK}([\d.,]{{5,}}){_MARK}([\d.,]{{4,}})"


def _size_row(sq: Squashed, label: str, cap: Decimal):
    """(match, share count, amount, shares x cap price - amount) of one row, read in its cap-price columns."""
    m = sq.search(label + _SIZE_ROW)
    amount = _amount(m[4]) if m else None
    if not amount:
        return None
    shares = _whole(m[3])
    return m, shares, amount, shares * cap / 1_000_000 - amount


def _agrees(amount: Decimal, gap: Decimal) -> bool:
    return abs(gap) <= max(Decimal("0.02"), amount * Decimal("0.0001"))


def _offer_size_at_cap(sq: Squashed, cap: Decimal):
    """"Fresh Issue | shares | amount | shares | amount" at the floor and cap price.

    OCR confuses "." and "," here, so a row counts only when shares x cap price gives its printed amount, and the two
    parts add up to the printed total. When the parts add up in shares and in money but an amount is slightly below
    shares x cap price, employees may pay less. The count is then held until a printed discount explains the difference.
    """
    rows = {key: _size_row(sq, label, cap) for key, label in
            (("fresh", r"FreshIssue"), ("ofs", r"OfferForSale"), ("total", r"Total\w{0,2}(?:Offer|Issue)Size"))}
    out = lambda name, m, group, value, raw=None: (name, raw or m[group], sq.quote(m), str(value), "IPO_OFFER", _NONE)  # noqa: E731
    ofs = rows["ofs"]
    if ofs and _agrees(ofs[2], ofs[3]):
        yield out("ofs_amount_cr", ofs[0], 4, ofs[2] * Decimal("0.1"))
        yield out("ofs_shares", ofs[0], 3, ofs[1])
    if not all(rows.values()) or rows["fresh"][1] + ofs[1] != rows["total"][1]:
        return
    exact = {key: _agrees(amount, gap) for key, (_m, _s, amount, gap) in rows.items()}
    in_money = abs(rows["fresh"][2] + ofs[2] - rows["total"][2]) <= Decimal("0.02")
    if not all(exact.values()) and not (in_money and all(exact[k] or 0 < gap <= amount / 100 for k, (_m, _s, amount, gap) in rows.items())):
        return
    reserved = sq.search(rf"EmployeeReservationPortion[^.]{{0,120}}?aggregating(?:up)?to\D{{0,4}}({NUM})million")
    for name, key in (("fresh_issue_shares", "fresh"), ("total_offer_shares", "total"), ("ofs_shares", "ofs")):
        m, shares, amount, gap = rows[key]
        if exact[key]:
            if key != "ofs":
                yield out(name, m, 3, shares)
            continue
        why = (f"the counts add up, but {shares} shares at the cap price come to {gap:.2f} million rupees more than the printed amount. "
               "An employee discount could explain it, and no cited discount and reservation do")
        yield out(name, m, 3, shares, Held(m[3], why, gap, cap, Decimal(_dec(reserved[1])) if reserved else None))


def _market_cap_count(sq: Squashed, cap: Decimal):
    """The count behind the post-offer market capitalisation, always held: the row does not say which shares it counts."""
    row = _size_row(sq, r"Post-?(?:Offer|Issue)MarketCapitali[sz]ation(?:of(?:the|our)(?:Company|Issuer))?", cap)
    if row and _agrees(row[2], row[3]):
        why = ("this is the count behind the post-offer market capitalisation. It may include shares from conversions, options or a later "
               "allotment, and the opening count plus the fresh issue does not confirm it")
        yield "post_issue_total_shares", Held(row[0][3], why), sq.quote(row[0]), str(row[1]), "IPO_OFFER", _NONE


def anchor_letter_terms(text: str):
    sq = Squashed(text)
    m = sq.search(rf"allocationof([\d,]+)EquityShares(?:inaggregate)?,?to(?:the)?AnchorInvestorsat(?:the)?AnchorInvestorAllocationPriceof\D{{0,4}}({NUM})(?:/-)?per")
    if m:
        yield "anchor_total_shares", m[1], sq.quote(m), _dec(m[1]), "IPO_OFFER", _NONE
        yield "anchor_issue_price", m[2], sq.quote(m), _dec(m[2]), "IPO_OFFER", _NONE
    if m := sq.search(r"(\d[\d,]*)EquityShares\(?（?i\.e\.,?(\d+(?:\.\d+)?%)ofthetotalallocationtoAnchorInvestors\)?wereallocatedto(\d+)domesticmutualfunds?,?which(?:have|has)appliedthroughatotalof(\d+)schemes"):
        yield "anchor_scheme_count", m[4], sq.quote(m), m[4], "IPO_OFFER", _NONE
        yield "anchor_category_split", sq.quote(m), sq.quote(m), None, "IPO_OFFER", _NONE
    # The rebuilt Total row of the investor list: 100% of the portion, so never a sub-table's total.
    if m := re.search(r"(?:Total|TOTAL) \| ([\d,]+) \| 100(?:\.0+)?%? \| ([\d,]+(?:\.\d+)?)(?= |$)", " ".join(text.split())):
        yield "anchor_total_shares", m[1], m[0], _dec(m[1]), "IPO_OFFER", _NONE
        yield "anchor_amount_inr", m[2], m[0], str(Decimal(_dec(m[2])) / 10_000_000), "IPO_OFFER", _NONE


# ------------------------------------------------------------------------------------------------ exchange pages
# SME issues have no "retail" row. Their individual investors bid for exactly two lots; those who bid for more are a sub-row of the NIIs.
SME_INDIVIDUALS = r"Individual\s*Investors\s*\(IND\s*category\s*bidding\s*for\s*2\s*Lots\s*\)"
_BID_ROWS = (
    ("qib_subscription_times", r"Qualified\s*Institutional\s*Buyers\s*\(QIBs\)"),
    ("nii_subscription_times", r"Non[- ]*Institutional\s*Investors(?:\s*\(NIIs\))?"),
    ("rii_subscription_times", rf"(?:Retail\s*Individual\s*Investors\s*\(R[Il1]{{2}}s\)|{SME_INDIVIDUALS})"),
    ("total_subscription_times", r"\bTotal"),
)


_UPDATED = r"Updated (?:as )?on ?:?(\d{1,2}[- ][A-Za-z]{3}[- ]\d{4} ?\|? ?\d{1,2}:\d{2}(?::\d{2})?(?: ?[AP]M)?)"


def times_agree(offered: Decimal, bid: Decimal, printed: str) -> bool:
    """The printed multiple is bid / offered at its own number of decimals, rounded half up or cut off. Exchanges do either."""
    step = Decimal(1).scaleb(-len(printed.partition(".")[2]))
    return offered > 0 and Decimal(printed) in {(bid / offered).quantize(step, rounding) for rounding in (ROUND_HALF_UP, ROUND_DOWN)}


def two_snapshots(t: str) -> bool:
    """Two different update times on one page: nothing says which one a row belongs to, so none is used."""
    return len({re.sub(r"\W", "", m[1]).upper() for m in re.finditer(_UPDATED, t, re.I)}) > 1


def bid_rows(t: str, rows, separator: str, times: str):
    """Rows "category | offered | bid for | times" of one bid table. SME tables print the number of applications after "offered".

    The categories read are separate groups of bidders, so the Total is at least their sum, in shares offered and in bids.
    A smaller one is wrong or belongs to another table. It can be larger: other groups may be reserved or unread.
    """
    summed = [Decimal(0), Decimal(0)]
    for name, label in rows:
        for m in re.finditer(rf"{label}{separator}([\d,]*\d)(?:{separator}[\d,]*\d)?{separator}([\d,]*\d){separator}({times})(?= |$)", t):
            offered, bid = Decimal(_dec(m[1])), Decimal(_dec(m[2]))
            if not times_agree(offered, bid, m[3]) or name.startswith("total") and (offered < summed[0] or bid < summed[1]):
                continue
            summed = [summed[0] + offered, summed[1] + bid]
            yield name, m[3], m[0], m[3]
            break


def _bid_headings(flat: str) -> bool:
    """Offered, then bid for, then number of times, in the order in which the figures are read."""
    return re.search(r"OFFERED/?(?:OR)?RESERVED.{0,60}?BID(?:FOR|S?RECEIVED)?.{0,60}?NO\.?OFTIMES", flat) is not None


def subscription_terms(text: str):
    """Category | offered | bid for | times. A multiple is used only when it equals bid / offered as printed."""
    t = " ".join(text.split())
    flat = re.sub(r"\s", "", t).upper()
    if "DEMANDSCHEDULE" not in flat and not ("SUBSCRIBED" in flat and "OFFERED/RESERVED" in flat) and not _bid_headings(flat):
        return
    if two_snapshots(t):
        return
    yield from ((*row, "IPO_OFFER", _NONE) for row in bid_rows(t, _BID_ROWS, r"[ |]+", r"\d+\.\d+"))
    if m := re.search(r"Updated as on ?(\d{1,2}-[A-Za-z]{3}-\d{4} ?\d{1,2}:\d{2}:\d{2})(?: ?hrs)?", t, re.I):
        yield "subscription_timestamp", m[1], m[0], None, "IPO_OFFER", _NONE


def issue_list_terms(text: str):
    m = re.search(rf"ISSUE START DATE (\d{{1,2}}-[A-Z]{{3}}-\d{{4}}) \| ISSUE END DATE (\d{{1,2}}-[A-Z]{{3}}-\d{{4}}) \| "
                  rf"PRICE RANGE Rs\.?({NUM}) to Rs\.?({NUM})(?: \| DATE OF LISTING (\d{{1,2}}-[A-Z]{{3}}-\d{{4}}))?", text)
    if not m:
        return
    yield "bid_open_date", m[1], m[0], None, "IPO_OFFER", _NONE
    yield "bid_close_date", m[2], m[0], None, "IPO_OFFER", _NONE
    if m[5]:
        yield "listing_date", m[5], m[0], None, "IPO_OFFER", _NONE
    if _band(m[3], m[4]):
        yield "price_band_floor", m[3], m[0], _dec(m[3]), "IPO_OFFER", _NONE
        yield "price_band_cap", m[4], m[0], _dec(m[4]), "IPO_OFFER", _NONE


# ------------------------------------------------------------------------------------------------ rating releases
def agency_and_outlook(symbol: str, outlook: str) -> str:
    """"[ICRA]AA-" and "Stable" give "ICRA; Stable". The grade has its own field. Without an agency only the outlook is given."""
    # A known agency, or a word of its own before the grade. The letters of a bare grade ("BBB-") are never an agency.
    agency = re.match(r"\W*(IND|CRISIL|CARE|ICRA|ACUIT[EÉ]|IVR|BWR)", symbol, re.I) or re.match(r"\W*([A-Za-zÉ]{2,})\W+(?=[A-D])", symbol, re.I)
    return "; ".join((agency[1], outlook)) if agency else outlook


_EARLIER_RATING = re.compile(r"(?:\bfrom|\b(?:previous|earlier|prior|past|old|existing)(?: rating)?(?: (?:was|of|is))?|\bwithdrawn)[ :‘'“\[|(-]*$", re.I)
# "its supplier Beta Tools Limited (rated CRISIL A/Stable)": a rating in brackets behind a company's name is that company's.
_OTHER_COMPANY = re.compile(r"\b(?:Limited|Ltd\.?|LLP|Bank|Corporation|Inc\.?) ?\((?:is |are |currently |also )?rated(?: at| as)? ?[‘'“]?$", re.I)
_NO_LONGER = re.compile(r"[’'\]\) ,;:(–-]{0,4}(?:withdrawn|suspended)\b", re.I)
# Heading lines, not sentences that mention the history. A rating belongs to the nearest one above it.
_RATING_SECTION = re.compile(r"^\W*(?:annexure\W{0,3}\w{0,4}\W{0,3})?(?:(?P<past>rating history)|(?:current|present|outstanding) ratings?)\b[^.\n]{0,50}$", re.I | re.M)
_RATED_SCOPE = re.compile(r"(\bbank (?:loan )?facilit(?:y|ies))\b|\bissuer (?:long[- ]term )?(?:credit )?rating|\bcorporate credit rating|\bdebentures?\b|\bNCDs?\b|\bcommercial paper", re.I)
_AGENCY = r"(?i:IND|CRISIL|CARE|\[ICRA\]|ICRA|ACUIT[EÉ]|IVR|BWR)"
_LABEL = r"(?i:(?P<issuer>issuer )?long[ -]term (?:issuer |credit )?rating|issuer (?:credit )?rating|corporate credit rating)\s*[:–-]?\s*[‘'“]?"
# A sign can stand off its letters ("BB +/Stable"). A loose minus counts only before a separator: "A - Stable" has none.
_SIGN = rf"(?: ?[+{PLUS}]|[{MINUS}-](?![A-Za-z])| [{MINUS}-](?=\s*[/;|(]))?"
_LETTERS = r"(?:AAA|AA|A|BBB|BB|B|C|D)"
_BESIDE = rf"[’'”\]\) ]{{0,3}}(?:[/;|(,:{MINUS}-]|with(?: an?)? )\s*[‘'(]?\s*(?i:outlook\W{{0,3}})?"
_OUTLOOK = (r"(?P<outlook>(?i:Stable|Positive|Negative|Developing|(?:(?:rating|credit) )?watch(?: with (?:negative|positive|developing)"
            r"(?: implications)?)?))\b")
_RATINGS = (
    re.compile(rf"{_LABEL}(?P<grade>(?:[A-Za-z]+ )?(?i:{_LETTERS}){_SIGN}){_BESIDE}{_OUTLOOK}"),
    re.compile(rf"(?<![A-Za-z])(?P<grade>{_AGENCY} ?{_LETTERS}{_SIGN}){_BESIDE}{_OUTLOOK}"),
    # Without an outlook only a labelled rating counts. It is enough to contradict another one.
    re.compile(rf"{_LABEL}(?P<grade>(?:{_AGENCY} ?)?{_LETTERS}{_SIGN})(?![A-Za-z0-9])"),
)
# "Current Rating/Outlook | Historical Rating/Outlook | 4 June 2030 | 2 July 2029": the title of one column of a history table.
_DATE_WORDS = re.compile(rf"\d{{1,2}}[ -](?:\d{{1,2}}|[A-Z][a-z]{{2,8}})[ -,]+\d{{2,4}}|{_MONTH_DATE}")


def _column_title(text: str, m: re.Match[str]) -> bool:
    after = " ".join(text[m.end(): m.end() + 250].split())
    return bool(re.search(r"\bhistor", after, re.I)) or len(_DATE_WORDS.findall(after)) > 1


# What may follow a grade whose outlook is simply not given: a rating action, a short-term rating, or the next sentence.
_NO_OUTLOOK_GIVEN = re.compile(rf"[’'”\]\) ]*(?:$|[^/;|(’'”\]\) ]|[/;|(]\s*[‘'(]?(?i:assigned|reaffirmed|upgraded|downgraded|revised|{_AGENCY} ?A[1-4]))")


def _page_ratings(text: str):
    """Every long-term rating on a page: (match, whether it is set aside as an earlier one or as another company's)."""
    t = " ".join(text.split())
    # (position, history, only labelled ratings count as current)
    sections = [(len(" ".join(text[: m.start()].split())), bool(m["past"]), not m["past"] and _column_title(text, m))
                for m in _RATING_SECTION.finditer(text)]
    found: list[re.Match[str]] = []
    for pattern in _RATINGS:
        found += [m for m in pattern.finditer(t) if not any(m.start("grade") < f.end() and f.start() < m.end("grade") for f in found)]
    for m in sorted(found, key=lambda m: m.start("grade")):
        before = t[max(0, m.start() - 30): m.start()]
        above = [s for s in sections if s[0] <= m.start()]
        history = bool(above) and (above[-1][1] or above[-1][2] and any(s[1] for s in above) and "issuer" not in m.re.groupindex)
        yield m, bool(_EARLIER_RATING.search(before) or _OTHER_COMPANY.search(before) or _NO_LONGER.match(t, m.end())
                      or history and not re.search(r"\b(?:current|present) (?:rating)?\W*$", before, re.I))


def _rated_scopes(t: str, m: re.Match[str]) -> list[str]:
    """What this rating is given to. An issuer rating beside rated bank debt gives both, so a reviewer decides."""
    if "issuer" in m.re.groupindex:  # a labelled rating
        bank = re.search(r"assigned to Bank Debt|Total Bank Loan Facilities Rated", t, re.I)
        own = re.match(r"issuer long[ -]term rating", m[0], re.I)
        if bank or own:
            return [x[0] for x in (own, bank) if x]
    named = [s for s in _RATED_SCOPE.finditer(t) if s.end() <= m.start("grade")]
    if named:
        return [named[-1][0]] if named[-1][1] else []
    bank = re.search(r"bank loan facilities", t, re.I)
    return [bank[0]] if bank else []


def rating_terms(text: str):
    """Every rating given now, each with its agency, outlook, scope and quote.

    "from 'IND BBB+/Negative'" and a rating under a rating history are earlier ones. These and other companies' are passed over when the page gives a
    current rating, and are held otherwise. Different current ratings, on one page or on several, all go to the conflict check
    (conflict_detector.rating_disputes), so the order of the pages decides nothing.
    """
    t = " ".join(text.split())
    ratings = list(_page_ratings(text))
    current = [m for m, past in ratings if not past]
    seen = set()
    for m in current or [m for m, _past in ratings][:1]:
        hold = (lambda raw: raw) if current else (lambda raw: Held(raw, "the page gives it as an earlier rating or as another company's", earlier=True))
        rows = [("credit_rating_grade", m["grade"])]
        outlook = m.groupdict().get("outlook")
        if current and not outlook and not _NO_OUTLOOK_GIVEN.match(t, m.end()):
            # "CARE A (RWN)": something stands where the outlook belongs, and it was not understood.
            yield "credit_rating_grade", Held(m["grade"], "the words beside this rating could not be read as an outlook"), m[0], None, "IPO_OFFER", _NONE
            continue
        if outlook:
            rows.append(("credit_rating_agency_outlook", agency_and_outlook(m["grade"], outlook)))
        for name, raw in rows:
            if (key := (name, canonical_rating(raw).upper())) not in seen:
                seen.add(key)
                yield name, hold(raw), m[0], None, "IPO_OFFER", _NONE
        for scope in _rated_scopes(t, m) if current else []:
            if ("rating_scope", scope.lower()) not in seen:
                seen.add(("rating_scope", scope.lower()))
                yield "rating_scope", scope, scope, None, "IPO_OFFER", _NONE


# ------------------------------------------------------------------------------------------------ prospectus sentences
def offer_document_terms(text: str, page_index: int):
    t = " ".join(text.split())
    out = lambda name, raw, quote, norm=None: (name, raw, quote, norm, "IPO_OFFER", _NONE)  # noqa: E731
    if page_index <= 3:
        if m := re.search(r"([A-Z][A-Z0-9&.,()'’\- ]{3,90}? (?:LIMITED|LTD))\.? (?:\([^()]{5,200}\) )?(?:C(?:ORPORATE|orporate) I(?:DENTI(?:TY|FICATION)|denti(?:ty|fication)) N(?:UMBER|umber)): ?([LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6})", t):
            yield out("issuer_legal_name", m[1], m[0])
            yield out("cin_number", m[2], m[0])
        if m := re.search(r"PROMOTERS? OF OUR COMPANY(?: ARE| IS|:) ?(.{3,400}?) (?=DETAILS OF THE (?:OFFER|ISSUE))", t):
            yield out("promoters_list", m[1], m[0])
        if m := re.search(rf"face value of (?:the|each|our) Equity Shares? is (?:Rs\.? ?|₹ ?)({NUM})", t, re.I):
            yield out("face_value_per_share", m[1], m[0], _dec(m[1]))
        # Cover table. Column order is fixed by the ICDR format; heading words vary.
        # A heading or a count can carry a footnote mark, and "Up to" is optional. An undecided count "[●]" gives no number.
        note = r"(?: ?[*^#†‡]{1,3})?"
        head = (rf"TYPE (?:OF (?:THE )?(?:OFFER|ISSUE) )?FRESH ISSUE SIZE{note} (?:SIZE OF THE OFFER FOR SALE|OFFER FOR SALE SIZE){note} "
                rf"TOTAL (?:OFFER|ISSUE) SIZE{note} .{{0,110}}?")
        count = rf"(?:Up ?to )?(\[●\]|[\d,]*\d){note} Equity Shares"
        shares = rf"{count} (?:of face value (?:of )?(?:Rs\.?|₹) ?[\d.]+ each,? )?aggregating (?:up )?to (?:Rs\.?|₹) ?"
        if m := re.search(rf"{head}(Fresh Issue and (?:an )?Offer for Sale) {shares}({NUM}) (million|crores?|lakhs?){note} {count}", t, re.I):
            scale = {"m": "0.1", "c": "1", "l": "0.01"}[m[4][0].lower()]
            yield out("issue_mode", m[1], m[0])
            if m[5] != "[●]":
                yield out("ofs_shares", m[5], m[0], _dec(m[5]))
            yield out("fresh_issue_amount_cr", m[3], m[0], str(Decimal(_dec(m[3])) * Decimal(scale)))
        if m := re.search(r"Registered (?:and Corporate )?Office: (.{10,220}?\d{3} ?\d{3}.{0,60}?),? (?=Corporate Office|Contact Person|Tel|E-?mail|Website)", t):
            yield out("registered_office", m[1], m[0])
    # Definitions chapter: "The book running lead managers to the Offer(,) namely/being A Limited and B Limited".
    if m := re.search(rf"[Bb]ook [Rr]unning [Ll]ead [Mm]anagers? to the (?:Offer|Issue),? (?:namely|being),? ({_ENTITIES})", t):
        yield out("brlm_names", m[1], m[0])
    # Capitalisation statement: the printed ratio at the date over the pre-offer column. It is taken only if the total borrowings
    # and the total equity printed above it give the same ratio.
    if (day := re.search(rf"CAPITALI[SZ]ATION STATEMENT .{{0,900}}?Pre-? ?(?:Offer|Issue) as (?:at|on|of) ({_MONTH_DATE})", t, re.I)) and (
            m := re.search(rf"Total borrowings ?/ ?Total equity(?: \([A-Z/+=]{{1,9}}\))?(?: \(in times\))? ({NUM})(?= )", t[day.end():], re.I)):
        above = t[day.end():day.end() + m.start()]
        debt = re.search(rf"Total borrowings(?: \([A-Z=+ ]{{1,14}}\))? ({NUM}) ", above, re.I)
        equity = re.search(rf"Total equity(?: \([A-Z=+ ]{{1,14}}\))? ({NUM}) ", above, re.I)
        period = normalise_period(f"as at {day[1]}")
        if debt and equity and period and Decimal(_dec(equity[1])) > 0 and abs(
                Decimal(_dec(debt[1])) / Decimal(_dec(equity[1])) - Decimal(_dec(m[1]))) <= Decimal("0.01"):
            yield "debt_to_equity", m[1], m[0], _dec(m[1]), period, _NONE
    if m := re.search(rf"Registrar to the (?:Offer|Issue)”?(?:,? (?:namely|being),?|(?: ?/| or) “?(?:the )?Registrar”?)(?: Registrar to the (?:Offer|Issue),? (?:namely|being),?)? (?!Registrar)({_ENTITY})(?=[ .,]|$)", t):
        yield out("registrar_name", m[1], m[0])
    if m := re.search(r"Joint Statutory Auditors”? (?:Together, )?(.{5,200}?Chartered Accountants), being the current joint statutory auditors of our Company", t):
        yield out("statutory_auditor", m[1], m[0])
    if m := re.search(r"Promoters? of our Company,? (?:namely|being),? (.{3,350}?)\.? (?=For (?:further )?details)", t):
        yield out("promoters_list", m[1], m[0])
    if m := re.search(r"[Ss]ubsidiar(?:y|ies) of our Company,? (?:namely|being),? (.{3,700}?)\.? (?=For (?:further )?details)", t):
        yield out("subsidiaries", m[1], m[0])
    # "... general corporate purposes shall not exceed 25%": a ceiling, and shown as one with what it is a share of. A joint 35% ceiling for
    # general purposes together with unidentified acquisitions is a different figure.
    for m in re.finditer(r"general corporate purposes((?:(?!general corporate purposes)[^.]){0,140}?)(?:shall|will) (not,?(?: in aggregate,?)? exceed (\d{1,2}(?:\.\d+)?)% of the (?:Gross|Net) Proceeds)", t, re.I):
        if not re.search(r"\band\b.{0,60}acquisition", m[1], re.I):
            yield out("general_corporate_purpose_pct", m[2] , m[0], m[3])
            break


_PERIOD = rf"(?:(?:As (?:at|on|of) |(?:Financial )?Year ended )?March 31, ?20\d\d|(?:FY|Fiscal|Financial Year) ?20\d\d(?:-\d{{2,4}})?)[*#^]{{0,2}}"
_VAL = r"(\([-−]?\d[\d,]*(?:\.\d+)?%?\)|[-−]?\d[\d,]*(?:\.\d+)?)%?"  # a bracket without its partner is not read


def _fy(label: str) -> str | None:
    label = label.rstrip("*#^ ")
    return normalise_period(label if re.match(r"FY|Fiscal|Financial Year 20", label, re.I) else "year ended " + re.sub(r"^.*?(?=March)", "", label))


def yearly_ratio_terms(text: str):
    """"Basis for Offer Price" tables whose rows are year ends. Interim, average and post-offer rows are not annual."""
    t = " ".join(text.split())
    if re.search(r"Restated Consolidated", t, re.I) and not re.search(r"Restated (?:Standalone|Unconsolidated)", t, re.I):
        basis = "CONSOLIDATED"
    elif re.search(r"Restated (?:Standalone|Unconsolidated)", t, re.I) and not re.search(r"Restated Consolidated", t, re.I):
        basis = "STANDALONE"
    else:
        basis = _NONE

    def rows(header: str, row: str, window: int):
        for h in re.finditer(header, t, re.I):
            seen, end = set(), h.end()
            for m in re.finditer(row, t[h.end() : h.end() + window]):
                fy = _fy(m[1])
                # Rows of one table follow each other; a longer jump is another table or a note.
                if not fy or fy in seen or h.end() + m.start() - end > 130:
                    break
                seen.add(fy)
                end = h.end() + m.end()
                yield fy, m, t[h.start() : end]
            if seen:
                return

    for fy, m, quote in rows(r"Basic EPS.{0,30}?Diluted EPS.{0,30}?Weight\S*", rf"({_PERIOD}) {_VAL} ?\*? {_VAL} ?\*? [1-9](?= )", 420):
        yield "eps_basic_or_diluted", m[2], quote, _dec(m[2]), fy, basis
        yield "diluted_eps", m[3], quote, _dec(m[3]), fy, basis
    for fy, m, quote in rows(r"RoNW \(%\)\S*(?: Weights?\S*)", rf"({_PERIOD}) {_VAL} [1-9]\.?(?= )", 320):
        yield "roe_ronw_pct", m[2], quote, _dec(m[2]), fy, basis
    for fy, m, quote in rows(r"Net Asset Value (?:\(“?NAV”?\) )?per (?:Equity )?Share.{0,90}?(?=(?:\d\. )?As (?:at|on|of) )", rf"({_PERIOD}) {_VAL}(?= )", 420):
        yield "nav_per_share", m[2], quote, _dec(m[2]), fy, basis


# ------------------------------------------------------------------------------------------------ tables that run on
_NUMERIC = re.compile(r"\(?[-−]?[\d,]+(?:\.\d+)?\)?%?[*#^]*")
_BLANK = re.compile(r"(?:N\.?A\.?|N\.?M\.?|Nil|[-–—]|\[●\])[*#^]*", re.I)
_HEADS = (("name", r"name of (?:the )?(?:peer |listed )?compan"), ("basis", r"standalone|consolidated"), ("pe", r"p\s*/\s*e\b"),
          ("ronw", r"ronw|return on net ?worth"), ("ev", r"ev\s*/\s*ebitda"), ("mcap", r"market cap"), ("eps", r"\beps\b|earnings? per"),
          ("nav", r"\bnav\b|net asset value"))


def contingent_total(text: str, tables: list[list[list[str]]]):
    """The summary's own total, accepted only when the rows above it add up to it."""
    t = " ".join(text.split())
    section = re.search(r"SUMMARY OF CONTINGENT LIABILITIES (?!\.)", t)
    unit = detect_unit(t[section.start() :]) if section else None
    if not unit:
        return
    if (found := read_summary(text)) and (crore := found.total_crore):
        label, figures = found.total
        yield "contingent_liabilities_cr", figures[0], f"{label} {' '.join(figures)}", crore, "IPO_OFFER", _NONE
        return
    for table in tables:
        running, parts = Decimal(0), 0
        for row in table:
            cells = [c for c in row if c]
            figure = next((c for c in cells[1:] if re.fullmatch(NUM + "|[-–]", c)), None)
            if figure is None:
                continue
            value = Decimal(_dec(figure)) if figure[0].isdigit() else Decimal(0)
            if re.match(r"(?:sub[- ]?)?total\b", cells[0], re.I):
                if parts and value > 0 and abs(running - value) <= Decimal("0.05"):
                    yield "contingent_liabilities_cr", figure, " | ".join(cells), str(value * unit[1]), "IPO_OFFER", _NONE
                return
            running, parts = running + value, parts + 1


@dataclass
class TableState:
    """Tables of one document, followed page by page. The first complete one is used; later repeats are ignored."""

    issuer: str = ""
    peer_heads: list[str] = field(default_factory=list)
    peer_page: int = 0
    peers: int = 0
    object_page: int = 0
    objects: int = 0
    objects_done: bool = False
    scale: tuple[str, Decimal] | None = None

    def scan(self, text: str, tables: list[list[list[str]]], page: int):
        flat = " ".join(text.split())
        yield from contingent_total(text, tables)
        yield from self._peers(flat, tables, page)
        yield from self._objects(flat, tables, page)

    def _peers(self, flat: str, tables: list[list[list[str]]], page: int):
        if self.peers and page > self.peer_page + 1:
            return
        for table in tables:
            if table and table[0] and table[0][0] == GRID_MARK:
                continue
            start = next((i for i, r in enumerate(table) if sum(bool(_NUMERIC.fullmatch(c) or _BLANK.fullmatch(c)) for c in r if c) >= 3), None)
            if start is None:
                continue
            if start:
                width = max(len(r) for r in table[:start])
                merged = [" ".join(r[k] for r in table[:start] if k < len(r) and r[k]) for k in range(width)]
                heads = [next((key for key, rx in _HEADS if re.search(rx, h, re.I)), "") for h in merged if h]
                if "name" not in heads or len({"pe", "ronw", "nav", "eps"} & set(heads)) < 2:
                    continue
                self.peer_heads = heads
            elif not self.peer_heads or page != self.peer_page + 1:
                continue
            yield from self._peer_rows(table[start:], page)
        if self.peers and self.peer_page in {page, page - 1}:
            if m := re.search(rf"clos\w+ (?:market )?price.{{0,140}}?\bas (?:on|at|of) ({_MONTH_DATE})", flat, re.I):
                yield "peer_snapshot_timestamp", m[1], m[0], None, "IPO_OFFER", _NONE

    def _peer_rows(self, rows: list[list[str]], page: int):
        for row in rows:
            cells = [c for c in row if c]
            if len(cells) != len(self.peer_heads):
                continue  # a sub-heading, an average, or a row whose columns cannot be told apart
            by = dict(zip(self.peer_heads, cells))
            name = by["name"].strip("*#^ ")
            self.peer_page = page
            if not re.search(r"[A-Za-z]{3}", name) or re.match(r"(?:average|highest|lowest|industry|mean|median)\b", name, re.I):
                continue
            if name.lower() in {"our company", "issuer", "the company"} or name.lower() == self.issuer.lower():
                continue
            self.peers += 1
            key, quote = f"PEER_{self.peers:04d}", " | ".join(cells)
            yield "peer_company_names", name, quote, None, key, _NONE
            for name_, col in (("peer_pe_ratio", "pe"), ("peer_ronw_pct", "ronw"), ("peer_ev_ebitda", "ev")):
                if col in by and _NUMERIC.fullmatch(by[col]) and by[col].count("(") == by[col].count(")"):
                    raw = by[col].rstrip("*#^%")
                    yield name_, raw, quote, _dec(raw), key, _NONE
                elif by.get(col, "").upper().replace(".", "") in {"NA", "N/A"}:  # what the issuer printed, not a failure to read
                    yield name_, by[col], quote, None, key, _NONE

    def _objects(self, flat: str, tables: list[list[list[str]]], page: int):
        if self.objects_done:
            return
        if self.objects and page > self.object_page + 1:
            self.objects_done = True
            return
        for table in tables:
            head = " ".join(c for r in table[:2] for c in r if c)
            opening = re.search(r"particulars|objects?", head, re.I) and re.search(r"amount", head, re.I) and not re.search(
                r"gross proceeds|balance|sanction|lender|quotation|vendor", " ".join(c for r in table for c in r if c), re.I)
            if self.objects:
                if page != self.object_page + 1 or table is not tables[0]:
                    continue
            elif not opening or not re.search(r"Utili[sz]ation of (?:the )?Net (?:Proceeds|Issue)", flat, re.I):
                continue
            else:
                unit = detect_unit(head) or detect_unit(flat[max(0, flat.find("Net Proceeds")) :][:900])
                if not unit:
                    continue
                self.scale = unit
            found = []
            for row in table:
                cells = [c for c in row if c]
                if len(cells) < 2 or re.search(r"particulars", " ".join(cells), re.I):
                    continue
                if re.match(r"(?:sub[- ]?)?total|net proceeds", cells[0] if not re.fullmatch(r"\d{1,2}\.?", cells[0]) else cells[1], re.I):
                    self.objects_done = True
                    break
                numbered = re.fullmatch(r"\(?(\d{1,2})[.)]?", cells[0])
                if numbered and int(numbered[1]) != self.objects + len(found) + 1:
                    continue
                if re.fullmatch(r"\(?(?:[a-z]|[ivx]+)[.)]", cells[0]) or (self.objects or found) and not numbered and found and found[0][0]:
                    continue  # "a.", "b.": parts of the numbered object above
                label, value = cells[1] if numbered else cells[0], cells[2] if numbered and len(cells) > 2 else cells[-1]
                if not re.search(r"[A-Za-z]{4}", label):
                    continue
                found.append((bool(numbered), re.sub(r"\(\d\)$", "", label).strip(), value, " | ".join(cells)))
            if len(found) + self.objects < 2:
                self.objects_done = False
                continue
            for _, label, value, quote in found:
                self.objects += 1
                self.object_page = page
                key = f"OBJECT_{self.objects:04d}"
                yield "object_line_items", label, quote, None, key, _NONE
                if re.fullmatch(NUM, value):
                    yield "object_amounts_inr", value, quote, str(Decimal(_dec(value)) * self.scale[1]), key, _NONE
