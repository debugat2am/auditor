"""Cited terms from exchange notices, offer covers, anchor letters and rating actions."""
import re
from decimal import Decimal

from app.services.filing_layouts import SME_INDIVIDUALS, bid_rows, two_snapshots
from app.services.rating_text import MINUS, PLUS

NUMBER = r"\d+(?:,\d+)*(?:\.\d+)?"
RUPEES = r"(?:Rs\.?|INR|₹)\s*"
DATE = r"\d{1,2}[- ]\w{3,9}[- ]\d{4}"


def terms(kind: str, text: str):
    """Yield field, original value, supporting text and optional normalized number."""
    t = " ".join(text.split())

    def match(pattern):
        return re.search(pattern, t, re.I)

    def item(name, m, group=1, scale=None):
        raw = m[group]
        norm = str(Decimal(raw.replace(",", "")) * scale) if scale and re.fullmatch(NUMBER, raw) else None
        return name, raw, m[0], norm

    if kind in {"EXCHANGE_NSE_BSE", "ANCHOR_LETTER", "PRICE_BAND_AD"}:
        # BSE issue pages print the band without a currency sign: "Price Band 169.00-178.00".
        if m := match(rf"Price (?:Range|Band)\s*:?\s*(?:{RUPEES})?({NUMBER})\s*(?:to|[-–])\s*(?:{RUPEES})?({NUMBER})"):
            yield item("price_band_floor", m, 1, 1)
            yield item("price_band_cap", m, 2, 1)
        if m := match(rf"Discount\s*:?\s*{RUPEES}({NUMBER}) per equity share [^.]*?eligible employees"):
            yield item("employee_discount_per_share", m, 1, 1)
        if m := match(rf"Issue Period\s*:?\s*({DATE}) to ({DATE})"):
            yield item("bid_open_date", m)
            yield item("bid_close_date", m, 2)
        if m := match(r"Book Running Lead Managers?\s*:?\s*(.{4,200}?) (?:Sponsor Bank|Registrar to)"):
            yield item("brlm_names", m)
        if m := match(r"Company Name\s*:?\s*(.{3,140}?) Issue size"):
            yield item("issuer_legal_name", m)
        if m := match(r"\((Mainboard|SME)\) IPO"):
            yield item("ipo_segment", m)
        elif m := match(r"\bEXCHANGE_PLATFORM\s*:?\s*(Main ?Board|SME)\b"):
            yield item("ipo_segment", m)
        # BSE issue page: "Market Lot 118 Minimum Bid Quantity 118" (main board: one lot). The SME platform's
        # minimum application is two lots ("Market Lot 800 Minimum Bid Quantity 1600"). Any other pairing is
        # inconsistent and no lot is read.
        if (m := match(r"Market Lot\s*:?\s*([\d,]+) Minimum Bid Quantity\s*:?\s*([\d,]+)")):
            lot, min_bid = int(m[1].replace(",", "")), int(m[2].replace(",", ""))
            lots_in_min_bid = {1, 2} if match(r"\bEXCHANGE_PLATFORM\s*:?\s*SME\b") else {1}
            if lot and min_bid % lot == 0 and min_bid // lot in lots_in_min_bid:
                yield item("lot_size_shares", m, 1, 1)
        if m := match(r"Issue\s*Size\s*[-–]\s*No\.?\s*of\s*Shares\s*:?\s*([\d,]{4,})"):
            yield item("total_offer_shares", m, 1, 1)
        if m := match(rf"Face\s*Value\s*:?\s*(?:{RUPEES})?(\d{{1,4}}(?:\.\d+)?) Tick\s*Size"):
            yield item("face_value_per_share", m, 1, 1)
        # Exchange notice on the anchor portion: "4,69,61,517 Equity Shares have been subscribed today at Rs. 127/-".
        if m := match(rf"Anchor Investors \(AIs\) portion in the Public Issue of .{{3,120}}? ([\d,]+) Equity Shares have been "
                      rf"subscribed today at {RUPEES}({NUMBER})/?-? per equity share"):
            yield item("anchor_total_shares", m, 1, 1)
            yield item("anchor_issue_price", m, 2, 1)
        if m := match(r"Issue size Initial Public Offer comprising of (Offer for Sale) of up to ([\d,]+) Equity Shares(.{0,500}?) Face Value"):
            yield item("ofs_shares", m, 2, 1)
            if not re.search(r"fresh|new issue|and (?:an? )?issue", m[3], re.I):
                yield item("total_offer_shares", m, 2, 1)
                yield item("issue_mode", m)
        if m := match(r"Employee Reservation Portion of (?:up to )?([\d,]+) Equity Shares"):
            yield item("employee_reserved_shares", m, 1, 1)
    if kind == "RHP":
        planned = r" On or (?:about|before) (?:[A-Za-z]+,? )?([A-Za-z]+ \d{1,2}, \d{4})"
        if m := match(r"Finali[sz]ation of (?:the )?Basis of Allotment with the Designated Stock Exchange" + planned):
            yield item("allotment_date", m)
        if m := match(r"Commencement of trading of (?:the )?Equity Shares on the Stock Exchanges?" + planned):
            yield item("listing_date", m)
        if m := match(r"Overview We are an? (?:global |leading )?([a-z &/-]{3,65}?) original equipment manufacturer\b"):
            yield item("sector_industry", m)
        if m := match(r"SUMMARY OF CONTINGENT LIABILITIES .{0,340}?\(in ₹ (million[s]?|crore[s]?)\) "
                      r"Particulars Amount as on [A-Za-z]+ \d+, \d{4} ([A-Za-z &/-]+?) ([\d,.]+) Total ([\d,.]+) "):
            if m[3] == m[4] and re.fullmatch(NUMBER, m[4]):
                scale = Decimal("0.1") if m[1].lower().startswith("million") else Decimal(1)
                yield item("contingent_liabilities_cr", m, 4, scale)
                yield item("contingent_liabilities_nature", m, 2)
        if m := match(r"statutory auditors of our Company, (?:namely|being),? (.{2,120}?,? Chartered Accountants)"):
            yield item("statutory_auditor", m)
        if m := match(r"The subsidiaries of our Company, being (.{2,350}?) For further details"):
            yield item("subsidiaries", m)
        if m := match(r"listed on the Stock Exchanges, being (.{2,180}?) \(“NSE”"):
            yield item("listing_exchange", m)
        if m := match(r"OUR PROMOTERS?:\s*(.{3,400}?) DETAILS OF THE (?:OFFER|ISSUE)"):
            yield item("promoters_list", m)
        if m := match(r"TYPE FRESH ISSUE SIZE OFFER FOR SALE SIZE TOTAL OFFER SIZE .{0,90}?Offer for Sale (Not applicable|Nil) Up to"):
            yield "fresh_issue_shares", m[1], m[0], "0"
            yield "fresh_issue_amount_cr", m[1], m[0], "0"
            yield item("pure_ofs_na_flag", m)
        # Cover table of a mixed offer: "TYPE FRESH ISSUE SIZE SIZE OF THE OFFER FOR SALE TOTAL OFFER SIZE ...
        # Fresh Issue and Offer for Sale Up to [●] Equity Shares ... aggregating up to ₹4,250.00 million Up to
        # 71,225,656 Equity Shares". Fresh-issue shares stay [●] until pricing and are never inferred.
        if m := match(rf"TYPE FRESH ISSUE SIZE SIZE OF THE OFFER FOR SALE TOTAL OFFER SIZE .{{0,80}}?"
                      rf"(Fresh Issue and Offer for Sale) Up to (?:\[●\]|[\d,]+) Equity Shares of face value of {RUPEES}\d+ each "
                      rf"aggregating up to {RUPEES}({NUMBER}) (million|crore) Up to ([\d,]+) Equity Shares"):
            yield item("issue_mode", m)
            yield item("ofs_shares", m, 4, 1)
            yield item("fresh_issue_amount_cr", m, 2, Decimal("0.1") if m[3].lower() == "million" else Decimal(1))
        if m := match(r"Equity Shares outstanding prior to the Offer (?:\([^)]*\) )?([\d,]+) Equity Shares"):
            yield item("pre_post_issue_share_count", m, 1, 1)
        if m := match(r"Equity Shares outstanding prior to and after the Offer (?:\([^)]*\) )?([\d,]+) Equity Shares"):
            yield item("pre_post_issue_share_count", m, 1, 1)
            yield item("post_issue_total_shares", m, 1, 1)
        if m := match(r"Use of proceeds of the Offer (Our Company will not receive [^.]+\.)"):
            yield item("object_line_items", m)
            if re.search(r"will not receive any (?:portion of the )?proceeds from the Offer\.", m[1], re.I):
                yield "object_amounts_inr", m[1], m[0], "0"
        if m := match(r"((?:BSE Limited|BSE) and (?:National Stock Exchange of India Limited|NSE))\s*\("):
            yield item("listing_exchange", m)
    if kind in {"RHP", "RHP_ADDENDUM"}:
        yield from sme_offer_document_terms(t)
    if kind == "PUBLIC_SNAPSHOT":
        yield from snapshot_terms(t)
    if kind == "EXCHANGE_NSE_BSE":
        yield from demand_schedule_terms(t)
    if kind == "ANCHOR_LETTER":
        if m := match(rf"allocation of ([\d,]+) Equity Shares(?: in aggregate)?,? to (?:the )?Anchor Investors at (?:the )?"
                      rf"Anchor Investor Allocation Price of {RUPEES}({NUMBER})"):
            yield item("anchor_total_shares", m, 1, 1)
            yield item("anchor_issue_price", m, 2, 1)
        if m := match(rf"TOTAL ([\d,]+) 100(?:\.0+)?% ({NUMBER}) Out of the total allocation of [\d,]+ Equity Shares to the Anchor Investors"):
            yield item("anchor_total_shares", m, 1, 1)
            yield item("anchor_amount_inr", m, 2, Decimal("0.0000001"))
        if m := match(r"domestic Mutual Funds,? (?:which have )?applied through a total of (\d+) schemes"):
            yield item("anchor_scheme_count", m, 1, 1)
        if m := match(r"Out of the total allocation of [\d,]+ Equity Shares to the Anchor Investors, (.{1,180}?domestic Mutual Funds)"):
            yield item("anchor_category_split", m)


_DEMAND_ROWS = (
    ("qib_subscription_times", r"Qualified Institutional Buyers \(QIBs\)"),
    ("nii_subscription_times", r"Non[- ]Institutional Investors(?: \(NIIs\))?"),
    ("rii_subscription_times", rf"(?:Retail Individual Investors \(RIIs\)|{SME_INDIVIDUALS})"),
    ("total_subscription_times", r"\bTotal"),
)


def demand_schedule_terms(t: str):
    """Exchange demand schedule rows "<category> <offered> <bid for> <times>".

    A multiple is yielded only when it is bid / offered at its printed precision, so a shifted or wrapped
    column can never be reported as a subscription figure.
    """
    if not re.search(r"\bDemand Schedule\b", t, re.I) or two_snapshots(t):
        return
    yield from bid_rows(t, _DEMAND_ROWS, " ", r"\d+(?:\.\d+)?")
    if m := re.search(r"Last updated on (\d{1,2} [A-Za-z]{3} \d{4} \| \d{1,2}:\d{2}:\d{2} [AP]M)", t):
        yield "subscription_timestamp", m[1], m[0], None


_PEERS = r"(?:peers?(?: (?:group|set))?(?: compan(?:y|ies))?|(?:comparable|listed) compan(?:y|ies))"
_WHICH = r"(?:(?:the|each|all|our|its|such|these|listed|industry|comparable|of) ){0,6}"
_PEER_MULTIPLE = re.compile(
    rf"\bP ?/ ?E(?: (?:ratios?|multiples?|figures?|values?))? (?:of|for|in respect of|relating to) {_WHICH}{_PEERS}\b"
    rf"|\b{_PEERS}(?:['’]s?)? P ?/ ?E\b|\b(?:for|in respect of) {_WHICH}{_PEERS},? (?:the )?P ?/ ?E\b", re.I)
# The words an ordinary note on this calculation is made of. A sentence with any other word may limit, deny or qualify it
# ("some peers", "not", "where available"), so it is left to the reviewer. A list of forbidden words would always miss one.
_PLAIN_WORDS = frozenset("""
    p e ratio ratios multiple multiples figures values price earnings of for in respect relating to the each all our its such these listed industry peer peers
    peers' peer's group set company companies comparable has have been is are was were computed calculated derived arrived at by dividing divided
    based on using as and with market closing equity share shares per stock exchange exchanges nse bse national bombay india limited ltd date dated basic diluted
    eps year years ended ending financial fiscal fy respective latest full annual audited restated consolidated standalone on
    january february march april may june july august september october november december inr rs
""".split())


def _plain(words: str) -> bool:
    month = r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
    text = re.sub(rf"^\W*\d{{1,2}}[.)] |{month} \d{{1,2}},? \d{{4}}|\d{{1,2}}(?:st|nd|rd|th)? {month},? \d{{4}}|\b(?:FY|[Ff]iscal|year) ?\d{{2,4}}\b", " ",
                  words.replace("’", "'"))
    # Any other number may count or number the peers. The month May was removed with its date, so "may" is a doubt.
    if re.search(r"\d|\bmay\b", text, re.I):
        return False
    return all(w in _PLAIN_WORDS for w in re.findall(r"[a-z][a-z']*", text.lower()))


_EPS = r"(?:EPS|earnings per (?:equity )?share)"
_BASIC_COLUMN, _DILUTED_COLUMN = (rf"\b{_EPS} ?\({b}\)" for b in ("Basic", "Diluted"))


_FILLER = r"(?:(?:the|its|our|respective|latest|full|annual|audited|restated|consolidated|standalone|year) )*"


# Where the peers' EPS comes from: "... based on the financial results declared by the peers available on website of www.nse.com".
# It names the peers as a whole, so it limits nothing. Anything else in its place is left to the plain words below.
_FROM_RESULTS = re.compile(
    rf"(?<=EPS),? (?:as )?(?:based on|as per|from) (?:the )?(?:(?:latest|respective|annual|audited|published) )*financial (?:results|statements) "
    rf"(?:declared|published|reported|submitted|filed) by (?:the )?(?:respective |listed |industry )*(?:peers|{_PEERS})"
    r"(?:,? (?:as )?available (?:on|at) (?:the )?(?:respective )?websites? of (?:the )?(?:www\.[a-z]+\.(?:com|in|co\.in)|BSE|NSE|stock exchanges?))?(?=[ .,;]|$)", re.I)


def _basis_sentence(words: str) -> str | None:
    """The basis in a plainly worded sentence that divides one market price by one EPS, in that order."""
    words = _FROM_RESULTS.sub("", words)
    words = re.sub(rf"({_EPS}) ?\((?:the )?[“\"]?EPS[”\"]?\)", r"\1", words, flags=re.I)
    text = re.sub(r"\bP ?/ ?E\b|\bprice[ /-]earnings?\b", "PE", words, flags=re.I)
    stated = re.search(rf"\b(basic|diluted) {_EPS}|\b{_EPS} ?\(?(basic|diluted)\b", text, re.I)
    price = re.search(r"\b(?:market|closing|share) price|\bclos\w+ price", text, re.I)
    # One price, one EPS and one basis. With a second one, nothing says which of them the P/E uses.
    if (not (stated and price and price.end() <= stated.start() and _plain(words)) or re.search(r"\b(?:our|the) company\b", text, re.I)
            or any(len(re.findall(p, text, re.I)) != 1 for p in (r"\bprices?\b", _EPS, r"\b(?:basic|diluted)\b"))
            or re.search(r"[^\w\s,.;:()'’“”\"&/÷–-]", text)):
        return None
    between, before = text[price.end():stated.start()], text[:price.start()]
    divided = len(re.findall(r"\bdivid", text, re.I))
    if divided or re.search(r"[/÷]", text):
        # "price divided by EPS", "dividing price by EPS" or "price / EPS". The operator must stand between the two operands.
        slash = re.match(rf"\s*[/÷]\s*{_FILLER}$", between, re.I) and not divided and len(re.findall(r"[/÷]", text)) == 1
        by = re.search(rf"\bby {_FILLER}$", between, re.I) and divided == 1 and not re.search(r"[/÷]", text) and not re.search(r"\bdivid.* by ", before, re.I)
        if not (slash or by):
            return None
    elif not (re.search(r"comput|calculat|deriv|based on", text, re.I) and re.search(rf"\b(?:and|with|on) {_FILLER}$", between, re.I)):
        return None
    return stated[1] or stated[2]


def _sentences(text: str) -> list[str]:
    out = []
    for words in re.split(r"(?<=[.;])\s*(?=[A-Z(“\"]|$)", " ".join(text.split())):
        words = re.sub(r"(?<=[.;]) \(?[ivx]{1,4}[.)]+$", "", words)  # the number of the next note, "... EPS. ii. "
        # A printed note number starts the sentence. Everything else before the P/E stays, because it can change the meaning.
        out.append(re.split(r"(?:\((?:\d{1,2}|[ivx]{1,4})\)|\bNotes?:)\s*(?=.*\bP ?/ ?E\b)", words)[-1].strip())
    return out


def _disputed(basis: str, words: str) -> bool:
    """Whether another sentence names the other basis, or a basis for some peers."""
    other = {"basic": "diluted", "diluted": "basic"}[basis.lower()]
    return bool(re.search(rf"\b{other}\b", words, re.I) or re.search(r"\b(?:basic|diluted)\b", words, re.I) and re.search(_PEERS, words, re.I))


def peer_pe_basis(text):
    """Whether the printed peer P/E uses basic or diluted EPS, from the whole sentence that says how it was computed.

    The sentence must say that the P/E is the peers', and use only the plain words of such a note. It must also be the only
    statement about it: another sentence on the page that names the other basis, or a basis for some peers, leaves the
    question to the reviewer. Column headings such as "EPS (Diluted)" are not statements.
    """
    tied, others = [], []
    for words in _sentences(text):
        basis = _basis_sentence(words) if _PEER_MULTIPLE.search(words) else None
        if basis:
            tied.append((basis, words))
        elif not re.fullmatch(rf"\W*{_EPS} ?\((?:basic|diluted)\)\W*", words, re.I):
            # Two bracketed columns without a verb are a table heading. One alone, or in a sentence, may be a statement.
            heading = (re.search(_BASIC_COLUMN, words, re.I) and re.search(_DILUTED_COLUMN, words, re.I)
                       and not re.search(r"\b(?:is|are|was|were|be|been|has|have|do|does|not|us(?:e[sd]?|ing)|based|report\w*|adopt\w*|appl\w+)\b", words, re.I))
            others.append(re.sub(r"\((?:basic|diluted)\)", " ", words, flags=re.I) if heading else words)
    if len({b.lower() for b, _words in tied}) == 1 and not any(_disputed(tied[0][0], w) for w in others):
        yield "peer_pe_basis", tied[0][0], tied[0][1], None, "IPO_OFFER"


def suggested_peer_pe_basis(text):
    """A basis for the reviewer to confirm: a P/E note that does not say whose P/E it describes, on a page with peer P/Es.

    The caller stores it as a suggestion only. It never enters a calculation until a reviewer confirms it.
    """
    noted, others = [], []
    for words in _sentences(text):
        basis = _basis_sentence(words) if re.search(r"\bP ?/ ?E\b", words) else None
        if basis:
            noted.append((basis, words))
        else:
            # The table itself prints both columns; that is no contradiction of its own note.
            both = re.search(_BASIC_COLUMN, words, re.I) and re.search(_DILUTED_COLUMN, words, re.I)
            others.append(re.sub(rf"{_BASIC_COLUMN}|{_DILUTED_COLUMN}", " ", words, flags=re.I) if both else words)
    if len({b.lower() for b, _words in noted}) == 1 and not any(_disputed(noted[0][0], w) for w in others):
        yield "peer_pe_basis", noted[0][0], noted[0][1], None, "IPO_OFFER"


def peer_terms(text):
    """Match the named comparison layout only, with explicit NA placeholders."""
    t = " ".join(text.split())
    header = re.search(
        r"Comparison of accounting ratios with listed industry peers .{0,200}?"
        r"Closing price as on (.{4,25}?) P/E EPS \(Basic\) .{0,10}?EPS \(Diluted\) "
        r".{0,10}?RoNW \(%\) NAV \(.{1,24}?\) ", t, re.I,
    )
    if not header:
        return
    yield "peer_snapshot_timestamp", header[1], header[0], None, "IPO_OFFER"
    value = r"(?:NA|N/A|[-–]|-?[\d,]+(?:\.\d+)?)"
    pattern = re.compile(r"(.{2,180}?) (Standalone|Consolidated)" + (rf" ({value})" * 8) + r"(?= |$)", re.I)
    pos = header.end()
    idx = 0
    while row := pattern.match(t, pos):
        pos = row.end() + 1
        if row[1].lower() in {"our company", "issuer"}:
            continue
        idx += 1
        key = f"PEER_{idx:04d}"
        yield "peer_company_names", row[1], row[0], None, key
        for name, col in (("peer_pe_ratio", 6), ("peer_ronw_pct", 9)):
            if re.fullmatch(r"-?[\d,]+(?:\.\d+)?", row[col]):
                yield name, row[col], row[0], row[col].replace(",", ""), key
            elif row[col].upper() in {"NA", "N/A"}:  # what the issuer printed, not a failure to read
                yield name, row[col], row[0], None, key


LAKH_TO_CRORE = Decimal("0.01")
# OCR'd newspaper text: "PIJBLIC", "t 10.00" for "₹ 10.00".
_OCR_RUPEE = r"(?:Rs\.?|INR|₹|t)\s*"


def sme_offer_document_terms(t: str):
    """SME (Chapter IX) offer-document wording: cover, definitions, 'The Issue' table and issue programme.

    Each pattern needs the full phrase, so a figure is taken only from its own sentence. Amounts in lakhs are
    converted to crore; nothing is computed from other figures.
    """
    def m_(pattern):
        return re.search(pattern, t, re.I)

    if m := m_(rf"Price band of a minimum price of {RUPEES}({NUMBER}) per Equity Share \(Floor Price\) and the maximum "
               rf"price of {RUPEES}({NUMBER}) per Equity Share \(Cap Price\)"):
        yield "price_band_floor", m[1], m[0], m[1].replace(",", "")
        yield "price_band_cap", m[2], m[0], m[2].replace(",", "")
    if m := m_(r"Bid Lot ([\d,]+) Equity Shares and in multiples of ([\d,]+) Equity Shares thereafter"):
        yield "lot_size_shares", m[2], m[0], m[2].replace(",", "")
    if m := m_(rf"(?:Fresh Issue of|ISSUE OF UP TO) (?:up to )?([\d,]{{5,}})\*? EQUITY SHARES OF FACE VALUE OF {_OCR_RUPEE}10"):
        yield "fresh_issue_shares", m[1], m[0], m[1].replace(",", "")
    elif m := m_(r"Fresh Issue Up to ([\d,]{5,}) Equity Shares"):
        yield "fresh_issue_shares", m[1], m[0], m[1].replace(",", "")
    if m := m_(rf"FRESH ISSUE OF UP TO [\d,]+ EQUITY SHARES OF FACE VALUE OF {RUPEES}[\d.]+ EACH AGGREGATING UP TO "
               rf"{RUPEES}({NUMBER}) LAKHS BY OUR COMPANY"):
        yield "fresh_issue_amount_cr", m[1], m[0], str(Decimal(m[1].replace(",", "")) * LAKH_TO_CRORE)
    # The draft (DRHP) prints the amount as "[●]" and may write "upto"; the OFS cell still reads NA.
    if m := m_(r"OFFER FOR SALE SIZE TOTAL ISSUE SIZE .{0,140}?Fresh Issue of (?:up ?to )?[\d,]+ Equity Shares aggregating "
               rf"up ?to {RUPEES}(?:{NUMBER}|\[●\]) lakhs (NA|Nil|Not applicable) Up ?to ([\d,]+) Equity Shares"):
        # A fresh issue only: the offer is not a pure OFS, so the flag records the offer type, not the
        # OFS cell ("NA" there means no shares are offered for sale, not that the objects are not applicable).
        yield "pure_ofs_na_flag", "Fresh Issue", m[0], None
        yield "issue_mode", "Fresh Issue", m[0], None
        yield "total_offer_shares", m[2], m[0], m[2].replace(",", "")
    if m := m_(r"BID\s*/\s*ISSUE OPENS ON:? (?:[A-Za-z]+[.,]? )?([A-Za-z]+ \d{1,2}, \d{4})"):
        yield "bid_open_date", m[1], m[0], None
    if m := m_(r"BID\s*/\s*ISSUE CLOSES ON:? (?:[A-Za-z]+[.,]? )?([A-Za-z]+ \d{1,2}, \d{4})"):
        yield "bid_close_date", m[1], m[0], None
    if m := m_(r"proposed to be listed on the (SME Platform of BSE Limited|SME Platform of National Stock Exchange of India Limited|EMERGE Platform of NSE)"):
        yield "ipo_segment", "SME", m[0], None
        yield "listing_exchange", m[1], m[0], None
    if m := m_(r"The book running (?:lead )?manager to the issue, i\.e\.? (.{3,90}?), SEBI Regist"):
        yield "brlm_names", m[1], m[0], None
    if m := m_(r"Registrar to the Issue being (.{3,90}?)\. "):
        yield "registrar_name", m[1], m[0], None
    if m := m_(r"Equity Shares outstanding prior to the Issue ([\d,]+) Equity shares"):
        yield "pre_post_issue_share_count", m[1], m[0], m[1].replace(",", "")
    if m := m_(r"Equity Shares outstanding after the Issue (?:Up to )?([\d,]{5,}) Equity shares"):
        yield "post_issue_total_shares", m[1], m[0], m[1].replace(",", "")
    if m := m_(r"our Company (does not have any subsidiar(?:y|ies)(?: compan(?:y|ies))?)"):
        yield "subsidiaries", m[1], m[0], None  # the printed words: a value that is not on the page is never cited
    if m := m_(r"We are an? ([a-z &-]{3,40}?) company based out of [A-Za-z, ]{3,40} in the business of ([a-z ,&-]{5,120}?) under the brand"):
        yield "sector_industry", m[1], m[0], None


def snapshot_terms(t: str):
    """Tier-5 news snapshot (for example an allotment-day article). Never overrides an offer document."""
    def m_(pattern):
        return re.search(pattern, t, re.I)

    if m := m_(rf"Price band (?:is |of )?{RUPEES}({NUMBER}) to {RUPEES}({NUMBER}) per share"):
        yield "price_band_floor", m[1], m[0], m[1].replace(",", "")
        yield "price_band_cap", m[2], m[0], m[2].replace(",", "")
    if m := m_(r"Lot size (?:is )?([\d,]+) shares"):
        yield "lot_size_shares", m[1], m[0], m[1].replace(",", "")
    if m := m_(r"Allotment date ([A-Za-z]{3} \d{1,2}, \d{4})"):
        yield "allotment_date", m[1], m[0], None
    if m := m_(r"Listing date ([A-Za-z]{3} \d{1,2}, \d{4})"):
        yield "listing_date", m[1], m[0], None
    if m := m_(rf"Overall subscription ({NUMBER}) times") or m_(rf"closed at ({NUMBER}) subscription on the last day"):
        yield "total_subscription_times", m[1], m[0], m[1]
    for name, label in (("rii_subscription_times", r"Retail Individual category subscribed"),
                        ("nii_subscription_times", r"Non-Institutional Investors \W?NIIs\W? subscribed"),
                        ("qib_subscription_times", r"Qualified Institutional Buyers \W?QIBs\W? booked")):
        if m := m_(label + rf" ({NUMBER}) times"):
            yield name, m[1], m[0], m[1]
