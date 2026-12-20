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
        if m := match(rf"Price (?:Range|Band)\s*:?\s*{RUPEES}({NUMBER})\s*(?:to|[-–])\s*(?:{RUPEES})?({NUMBER})"):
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
        if m := match(r"Issue size Initial Public Offer comprising of (Offer for Sale) of up to ([\d,]+) Equity Shares(.{0,500}?) Face Value"):
            yield item("ofs_shares", m, 2, 1)
            if not re.search(r"fresh|new issue|and (?:an? )?issue", m[3], re.I):
                yield item("total_offer_shares", m, 2, 1)
                yield item("issue_mode", m)
        if m := match(r"Employee Reservation Portion of (?:up to )?([\d,]+) Equity Shares"):
            yield item("employee_reserved_shares", m, 1, 1)
    if kind == "RHP":
        planned = r" On or about (?:[A-Za-z]+, )?([A-Za-z]+ \d{1,2}, \d{4})"
        if m := match(r"Finali[sz]ation of (?:the )?Basis of Allotment with the Designated Stock Exchange" + planned):
            yield item("allotment_date", m)
        if m := match(r"Commencement of trading of (?:the )?Equity Shares on the Stock Exchanges" + planned):
            yield item("listing_date", m)
        if m := match(r"Overview We are an? (?:global |leading )?([a-z &/-]{3,65}?) original equipment manufacturer\b"):
            yield item("sector_industry", m)
        if m := match(r"SUMMARY OF CONTINGENT LIABILITIES .{0,340}?\(in ₹ (million[s]?|crore[s]?)\) "
                      r"Particulars Amount as on [A-Za-z]+ \d+, \d{4} ([A-Za-z &/-]+?) ([\d,.]+) Total ([\d,.]+) "):
            if m[3] == m[4] and re.fullmatch(NUMBER, m[4]):
                scale = Decimal("0.1") if m[1].lower().startswith("million") else Decimal(1)
                yield item("contingent_liabilities_cr", m, 4, scale)
                yield item("contingent_liabilities_nature", m, 2)
        if m := match(r"statutory auditors of our Company, namely, (.{2,120}?, Chartered Accountants)"):
            yield item("statutory_auditor", m)
        if m := match(r"The subsidiaries of our Company, being (.{2,350}?) For further details"):
            yield item("subsidiaries", m)
        if m := match(r"listed on the Stock Exchanges, being (.{2,180}?) \(“NSE”"):
            yield item("listing_exchange", m)
        if m := match(r"OUR PROMOTERS:\s*(.{3,400}?) DETAILS OF THE OFFER"):
            yield item("promoters_list", m)
        if m := match(r"TYPE FRESH ISSUE SIZE OFFER FOR SALE SIZE TOTAL OFFER SIZE .{0,90}?Offer for Sale (Not applicable|Nil) Up to"):
            yield "fresh_issue_shares", m[1], m[0], "0"
            yield "fresh_issue_amount_cr", m[1], m[0], "0"
            yield item("pure_ofs_na_flag", m)
        if m := match(r"Equity Shares outstanding prior to and after the Offer (?:\([^)]*\) )?([\d,]+) Equity Shares"):
            yield item("pre_post_issue_share_count", m, 1, 1)
            yield item("post_issue_total_shares", m, 1, 1)
        if m := match(r"Use of proceeds of the Offer (Our Company will not receive [^.]+\.)"):
            yield item("object_line_items", m)
            if re.search(r"will not receive any (?:portion of the )?proceeds from the Offer\.", m[1], re.I):
                yield "object_amounts_inr", m[1], m[0], "0"
        if m := match(r"((?:BSE Limited|BSE) and (?:National Stock Exchange of India Limited|NSE))\s*\("):
            yield item("listing_exchange", m)
    if kind == "ANCHOR_LETTER":
        if m := match(rf"allocation of ([\d,]+) Equity Shares in aggregate,? to Anchor Investors at the Anchor Investor Allocation Price of {RUPEES}({NUMBER})"):
            yield item("anchor_total_shares", m, 1, 1)
            yield item("anchor_issue_price", m, 2, 1)
        if m := match(rf"TOTAL ([\d,]+) 100(?:\.0+)?% ({NUMBER}) Out of the total allocation of [\d,]+ Equity Shares to the Anchor Investors"):
            yield item("anchor_total_shares", m, 1, 1)
            yield item("anchor_amount_inr", m, 2, Decimal("0.0000001"))
        if m := match(r"domestic Mutual Funds applied through a total of (\d+) schemes"):
            yield item("anchor_scheme_count", m, 1, 1)
        if m := match(r"Out of the total allocation of [\d,]+ Equity Shares to the Anchor Investors, (.{1,180}?domestic Mutual Funds)"):
            yield item("anchor_category_split", m)
    if kind == "RATING_RATIONALE":
        if m := match(r"((?:Issuer )?Long[ -]Term Rating\s*:?\s*([A-Za-z]+ [A-D]{1,3}[+-]?)\s*/\s*(Stable|Positive|Negative))"):
            yield item("credit_rating_grade", m, 2)
            yield item("credit_rating_agency_outlook", m)
            if scope := match(r"(assigned to Bank Debt|Total Bank Loan Facilities Rated|Issuer Long[ -]Term Rating)"):
                yield item("rating_scope", scope)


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
