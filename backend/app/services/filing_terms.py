"""Cited terms from exchange notices, offer covers, anchor letters and rating actions."""
import re
from decimal import Decimal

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
    if kind == "RATING_RATIONALE":
        if m := match(r"((?:Issuer )?Long[ -]Term Rating\s*:?\s*([A-Za-z]+ [A-D]{1,3}[+-]?)\s*/\s*(Stable|Positive|Negative))"):
            yield item("credit_rating_grade", m, 2)
            yield item("credit_rating_agency_outlook", m)
            if scope := match(r"(assigned to Bank Debt|Total Bank Loan Facilities Rated|Issuer Long[ -]Term Rating)"):
                yield item("rating_scope", scope)


_DEMAND_ROWS = (
    ("qib_subscription_times", r"Qualified Institutional Buyers \(QIBs\)"),
    ("nii_subscription_times", r"Non Institutional Investors \(NIIs\)"),
    ("rii_subscription_times", r"Retail Individual Investors \(RIIs\)"),
    ("total_subscription_times", r"\bTotal"),
)


def demand_schedule_terms(t: str):
    """Exchange demand schedule rows "<category> <offered> <bid for> <times>".

    A multiple is yielded only when it is within 0.01 of bid / offered, so a shifted or wrapped
    column can never be reported as a subscription figure.
    """
    if not re.search(r"\bDemand Schedule\b", t, re.I):
        return
    row = r" ([\d,]+) ([\d,]+) (\d+(?:\.\d+)?)(?= |$)"
    for name, label in _DEMAND_ROWS:
        m = re.search(label + row, t)
        if not m:
            continue
        offered, bid = Decimal(m[1].replace(",", "")), Decimal(m[2].replace(",", ""))
        if offered <= 0:
            continue
        # Exchanges print two decimals, rounded or truncated: the exact ratio must lie within one hundredth.
        if abs(bid / offered - Decimal(m[3])) >= Decimal("0.01"):
            continue
        yield name, m[3], m[0], m[3]
    if m := re.search(r"Last updated on (\d{1,2} [A-Za-z]{3} \d{4} \| \d{1,2}:\d{2}:\d{2} [AP]M)", t):
        yield "subscription_timestamp", m[1], m[0], None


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
    if m := m_(r"Equity Shares outstanding after the Issue ([\d,]+) Equity shares"):
        yield "post_issue_total_shares", m[1], m[0], m[1].replace(",", "")
    if m := m_(r"our Company does not have any subsidiary(?: company)?"):
        yield "subsidiaries", "None", m[0], None
    if m := m_(r"We are an? ([a-z &-]{3,40}?) company based out of [A-Za-z, ]{3,40} in the business of ([a-z ,&-]{5,120}?) under the brand"):
        yield "sector_industry", f"{m[1]} ({m[2]})", m[0], None


def snapshot_terms(t: str):
    """Tier-5 news snapshot (for example an allotment-day article). Never overrides an offer document."""
    def m_(pattern):
        return re.search(pattern, t, re.I)

    if m := m_(rf"Price band {RUPEES}({NUMBER}) to {RUPEES}({NUMBER}) per share"):
        yield "price_band_floor", m[1], m[0], m[1].replace(",", "")
        yield "price_band_cap", m[2], m[0], m[2].replace(",", "")
    if m := m_(r"Lot size ([\d,]+) shares"):
        yield "lot_size_shares", m[1], m[0], m[1].replace(",", "")
    if m := m_(r"Allotment date ([A-Za-z]{3} \d{1,2}, \d{4})"):
        yield "allotment_date", m[1], m[0], None
    if m := m_(r"Listing date ([A-Za-z]{3} \d{1,2}, \d{4})"):
        yield "listing_date", m[1], m[0], None
    if m := m_(rf"Overall subscription ({NUMBER}) times"):
        yield "total_subscription_times", m[1], m[0], m[1]
    for name, label in (("rii_subscription_times", r"Retail Individual category subscribed"),
                        ("nii_subscription_times", r"Non-Institutional Investors \(NIIs\) subscribed"),
                        ("qib_subscription_times", r"Qualified Institutional Buyers \(QIBs\) booked")):
        if m := m_(label + rf" ({NUMBER}) times"):
            yield name, m[1], m[0], m[1]
