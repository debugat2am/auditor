"""Answers that a prospectus prints and earlier versions left blank. All companies are invented."""

from types import SimpleNamespace as NS

import pytest

from app.services.applicability import PEER_FIELDS, PROCEEDS_FIELDS, ApplicabilityScanner
from app.services.citation_validator import verify_quote_and_value_on_page
from app.services.deployment import deployment, split_row, years
from app.services.filing_layouts import offer_document_terms
from app.services.filing_terms import terms
from app.services.restated_table_parser import Cell, Line, map_label, parse_financial_tables


# ------------------------------------------------------------------------------------------------ not applicable, with a quote
def scan(text, doc_type="RHP"):
    s = ApplicabilityScanner()
    s.scan(NS(doc_id="d", file_name="offer.pdf", doc_type=doc_type), NS(page_id="p", pdf_page_index=7, printed_page_label=None), text)
    return s


NO_PEERS = "There are no listed companies {} engage in a business similar to that of our Company. Accordingly, no comparison is possible."


@pytest.mark.parametrize("where", ["globally and/or in India that", "in India or globally that", "in India which"])
def test_no_listed_peer_is_an_answer_with_a_quote(where):
    out = scan(NO_PEERS.format(where)).decide({})
    assert set(PEER_FIELDS) <= set(out)
    assert out["peer_pe_ratio"].citation.pdf_page_index == 7 and "no listed companies" in out["peer_pe_ratio"].citation.quote


@pytest.mark.parametrize("text", [
    "There are no listed companies in India that engage in a business similar to that of our Company in size and scale.",
    "There are no listed companies in India that engage in all of the businesses similar to that of our Company.",
    "There are no listed companies in India that engage in a business similar to that of our Company and have a comparable scale of operations.",
    "There are no listed companies in India that engage in a business similar to that of our Company, in terms of size and scale.",
    "There are no listed companies in India that engage in a business similar to that of our Company or offer the same range.",
    "There are no listed companies in India that engage in a business similar to that of our Company. However, some listed companies sell fans.",
    "There are no listed companies in India that engage in a business similar to that of our Company and, accordingly, except for two, none is shown.",
    "There are listed companies in India that engage in a business similar to that of our Company.",
    "There are no listed companies in India that engage in a business similar to that of our Subsidiary.",
    "The peers are not named.",
])
def test_a_limited_statement_keeps_the_peer_fields_missing(text):
    assert not set(PEER_FIELDS) & set(scan(text).decide({}))


def test_a_peer_that_was_read_or_another_document_wins():
    text = NO_PEERS.format("in India that")
    assert not set(PEER_FIELDS) & set(scan(text).decide({"peer_pe_ratio": object()}))
    assert not set(PEER_FIELDS) & set(scan(text, "PUBLIC_SNAPSHOT").decide({}))


def test_a_pure_offer_for_sale_has_no_use_of_proceeds():
    def flag(raw, doc_type="RHP"):
        return {"pure_ofs_na_flag": NS(doc_type=doc_type, raw_value=raw, doc_id="d", doc_name="o", page_id="p", pdf_page_index=1,
                                       printed_page_label=None, verbatim_quote=f"Offer for Sale {raw} Up to")}
    assert set(PROCEEDS_FIELDS) <= set(scan("x").decide(flag("Not applicable")))
    for other in (flag("Fresh Issue"), flag("Fresh Issue and Offer for Sale"), flag("Not applicable", "PUBLIC_SNAPSHOT"), {}):
        assert not set(PROCEEDS_FIELDS) & set(scan("x").decide(other))


def test_an_offer_for_sale_needs_no_issue_rating():
    text = "Credit rating As the Offer is an offer for sale of Equity Shares, credit rating is not required for the Offer. IPO grading"
    out = scan(text).decide({})
    assert "issue_credit_rating" in out and "credit_rating_grade" not in out


# ------------------------------------------------------------------------------------------------ schedule of deployment
PLAN = """Proposed schedule of implementation and deployment of Net Proceeds
We propose to deploy the Net Proceeds as set forth below:
(₹ in million)
Particulars | Amount (₹ in million)
New plant | 900.00
S. | Particulars | Estimated amount | Estimated deployment | Estimated deployment
from the Net Proceeds | Fiscal 2031 | Fiscal 2032
1. | New plant | 900.00 | {a} | 300.00
2. | Repayment of loans(1) | 400.00 | 400.00 | -
3. | General corporate purposes(1) | [●] | [●] | [●]
Total Net Proceeds | [●] | [●] | [●]
"""


def test_each_row_of_the_plan_is_quoted():
    items = deployment({9: PLAN.format(a="600.00")}).items
    assert [k for *_x, k in items] == ["ITEM_01", "ITEM_02", "ITEM_03", "YEARS", "UNIT"]
    assert split_row(items[1][2]) == ("Repayment of loans", ["400.00", "400.00", "-"]) and years(items[3][2]) == ["2031", "2032"]
    assert all(verify_quote_and_value_on_page(PLAN.format(a="600.00"), w, w).passed for _n, _f, w, _k in items)


@pytest.mark.parametrize("change", [("600.00", "500.00"), ("(₹ in million)", ""), ("Fiscal 2032", "Fiscal 2031"), ("Total Net Proceeds", "Then more"),
                                    ("schedule of implementation and deployment", "plan"), (" | 300.00", "")])
def test_a_plan_that_does_not_add_up_or_is_not_complete_gives_nothing(change):
    assert deployment({9: PLAN.format(a="600.00").replace(*change)}).items == []


def test_a_conclusion_does_not_limit_the_statement():
    text = "There are no listed companies in India that engage in a business similar to that of our Company and, accordingly, no comparison is available. Next."
    assert set(PEER_FIELDS) <= set(scan(text).decide({}))


TOTAL_LAST = """Schedule of deployment of net proceeds
(INR in million)
Object | Fiscal 2031 | Fiscal 2032 | Total
New plant | 900 | - | 900
Total | 900 | - | 900
"""


@pytest.mark.parametrize("text", [
    TOTAL_LAST,                                                                              # the sum also fits when every year is shifted
    TOTAL_LAST.replace("Object | Fiscal 2031 | Fiscal 2032 | Total", "Object | Years | Years | Total\nx | Fiscal 2031 | Fiscal 2032"),
    TOTAL_LAST.replace("Object | Fiscal 2031 | Fiscal 2032 | Total", "Object | Total | Fiscal 2031 / Fiscal 2032 | Notes"),
    TOTAL_LAST.replace("| Fiscal 2031 | Fiscal 2032 | Total", "| Spent | Fiscal 2031 | Fiscal 2032"),  # nothing says that the first column is the total
    PLAN.format(a="600.00") + "Other table (INR in crore)",                                  # two units on the page
    PLAN.format(a="600.00").replace("Total Net Proceeds | [●] | [●] | [●]", "Total Net Proceeds | 1,200.00 | 1,000.00 | 200.00"),  # less than its rows
    PLAN.format(a="600.00").replace("3. | General corporate purposes(1) | [●] | [●] | [●]\n", "").replace(
        "Total Net Proceeds | [●] | [●] | [●]", "Total Net Proceeds | 1,400.00 | 1,100.00 | 300.00"),
])
def test_a_plan_whose_columns_unit_or_total_are_not_sure_gives_nothing(text):
    assert deployment({9: text}).items == []


def test_a_plan_with_a_right_total_is_read():
    text = PLAN.format(a="600.00").replace("3. | General corporate purposes(1) | [●] | [●] | [●]\n", "").replace(
        "Total Net Proceeds | [●] | [●] | [●]", "Total Net Proceeds | 1,300.00 | 1,000.00 | 300.00")
    assert [split_row(w)[1] for _n, _f, w, k in deployment({9: text}).items if k.startswith("ITEM")] == [["900.00", "600.00", "300.00"], ["400.00", "400.00", "-"]]


def test_one_date_for_all_objects():
    text = ("PROPOSED SCHEDULE OF IMPLEMENTATION As per estimation, the total amount proposed to be utilized from the IPO Proceeds for the "
            "purpose is to be deployed by March 31, 2032. If not, later.")
    (_n, _f, words, key), = deployment({4: text}).items
    assert key == "IPO_OFFER" and words.endswith("to be deployed by March 31, 2032")
    assert deployment({4: text.replace("SCHEDULE OF IMPLEMENTATION", "OBJECTS")}).items == []


# ------------------------------------------------------------------------------------------------ figures
def test_no_subsidiary_is_cited_with_printed_words():
    text = "SUBSIDIARY OF OUR COMPANY As on the date of this Red Herring Prospectus, our Company does not have any subsidiary company."
    (_n, raw, quote, _norm), = [x for x in terms("RHP", text) if x[0] == "subsidiaries"]
    assert raw == "does not have any subsidiary company" and verify_quote_and_value_on_page(text, raw, quote).passed


CAP = ("CAPITALISATION STATEMENT The following table is derived from our Restated Consolidated Summary Statements. Particulars Pre-Offer as at "
       "September 30, 2031 As adjusted for the proposed Offer Borrowings Total borrowings (C = A+B) 300.00 [●] Equity Total equity (H=D+E) 200.00 [●] "
       "Ratio: Total borrowings / Total equity (C/H) (in times) {} [●] #")


def test_the_printed_debt_ratio_has_its_date_and_is_checked():
    def read(text):
        return [x for x in offer_document_terms(text, 300) if x[0] == "debt_to_equity"]
    (_n, raw, _q, norm, period, _b), = read(CAP.format("1.50"))
    assert (raw, norm, period) == ("1.50", "1.50", "6MFY32")
    assert read(CAP.format("1.80")) == [] and read(CAP.format("[●]")) == [] and read(CAP.format("1.50").replace("Pre-Offer as at", "Post")) == []


def test_the_working_capital_cycle_in_days():
    assert map_label("Working capital cycle (in days)") == ("working_capital_days", "days")
    assert map_label("Net working capital days") == ("working_capital_days", "days")
    assert map_label("Working capital cycle of the industry") is None and map_label("Working capital") is None


def line(y, label, *cells):
    return Line(y=y, cells=[Cell(40, 40 + 5 * len(label), label)] + [Cell(x, x + 5 * len(t), t) for x, t in cells])


def kpis(*last):
    return [line(0, "Key Performance Indicators of our Company on standalone basis"),
            line(10, "Particulars", (250, "Fiscal 2032"), (350, "Fiscal 2031"), (450, "Fiscal 2030")),
            line(20, "ROE (%) (9)", (250, "37.50%"), (350, "45.00%"), (450, "44.90%")),
            line(30, "Debt-Equity Ratio", (250, "1.30"), (350, "1.70"), (450, "4.90")),
            line(40, "ROCE (%)", *last)]


def roce(lines):
    return {v.period: v.norm_dec for v in parse_financial_tables(lines) if v.field_name == "roce_pct"}


def test_a_footnote_mark_is_not_a_figure():
    assert roce(kpis((120, "(10)"), (250, "21.00%"), (350, "19.50%"), (450, "15.10%"))) == {"FY32": "21.00", "FY31": "19.50", "FY30": "15.10"}


def test_a_loss_of_ten_stays_a_figure():
    assert roce(kpis((250, "(10)"), (350, "19.50%"), (450, "15.10%"))) == {"FY32": "-10", "FY31": "19.50", "FY30": "15.10"}


def test_a_row_printed_at_two_heights_is_one_row():
    from app.services.restated_table_parser import _join_half_rows
    half = kpis()[:-1] + [line(39, "ROCE (%)", (350, "19.50%"), (450, "15.10%")), Line(y=42, cells=[Cell(120, 140, "(10)"), Cell(250, 280, "21.00%")])]
    joined = _join_half_rows(half)
    assert roce(joined) == {"FY32": "21.00", "FY31": "19.50", "FY30": "15.10"} and joined[-1].text == "ROCE (%) (10) 21.00% 19.50% 15.10%"
    # Two real rows, a cell over another, or two lines of words are never joined.
    for second in (line(44, "Other", (250, "1.00%")), line(42, "Other", (250, "1.00%"))):
        rows = [line(39, "ROCE (%)", (350, "19.50%")), second]
        assert _join_half_rows(rows) == rows
    words = [line(10, "As at"), Line(y=12, cells=[Cell(300, 340, "Fiscal")])]
    assert _join_half_rows(words) == words


@pytest.mark.parametrize("label, x", [("ROCE (%)", 140), ("ROCE (%)", 126), ("Total debt", 128), ("Ratio", 160)])
def test_two_labels_are_never_one_row(label, x):
    from app.services.restated_table_parser import _join_half_rows
    rows = kpis()[:-2] + [line(40, "Debt-Equity Ratio", (350, "1.70"), (450, "4.90")),
                          Line(y=43, cells=[Cell(x, x + 40, label), Cell(250, 280, "21.00%")])]
    got = {(v.field_name, v.period): v.norm_dec for v in parse_financial_tables(_join_half_rows(rows)) if v.field_name == "debt_to_equity"}
    assert got == {("debt_to_equity", "FY31"): "1.70", ("debt_to_equity", "FY30"): "4.90"}


def test_the_last_word_of_a_label_belongs_to_it():
    from app.services.restated_table_parser import _join_half_rows
    rows = kpis()[:-2] + [Line(y=40, cells=[Cell(40, 95, "Debt-Equity"), Cell(350, 370, "1.70"), Cell(450, 470, "4.90")]),
                          Line(y=43, cells=[Cell(98, 130, "Ratio(8)"), Cell(250, 270, "1.30")])]
    got = {v.period: v.norm_dec for v in parse_financial_tables(_join_half_rows(rows)) if v.field_name == "debt_to_equity"}
    assert got == {"FY32": "1.30", "FY31": "1.70", "FY30": "4.90"}


def test_the_fullest_plan_is_used():
    part = PLAN.format(a="600.00").replace("2. | Repayment of loans(1) | 400.00 | 400.00 | -\n", "").replace("3. |", "2. |")
    items = deployment({3: part, 9: PLAN.format(a="600.00")}).items
    assert {n for n, *_ in items} == {9} and sum(k.startswith("ITEM") for *_x, k in items) == 3


def test_an_article_gives_the_same_terms_in_its_own_words():
    text = ("closed at 3.10 subscription on the last day. The price band is ₹90 to ₹95 per share. The lot size is 1,200 shares. Non-Institutional "
            "Investors NIIs subscribed 2.40 times and Qualified Institutional Buyers QIBs booked 5.00 times. Their average final subscription was 9.9 times")
    got = {n: raw for n, raw, *_ in terms("PUBLIC_SNAPSHOT", text)}
    assert got == {"total_subscription_times": "3.10", "price_band_floor": "90", "price_band_cap": "95", "lot_size_shares": "1,200",
                   "nii_subscription_times": "2.40", "qib_subscription_times": "5.00"}


def test_a_price_from_an_unofficial_page_enters_no_calculation():
    from decimal import Decimal

    from app.services.financial_engine import EffectiveValue
    def price(**kw):
        return EffectiveValue(field_id="f", field_name="price_band_cap", value_text="95", dec_val=Decimal(95), unit="INR", period="IPO_OFFER",
                              acct_basis="NOT_APPLICABLE", source_desc="article.pdf", **kw)
    assert price(val_status="NEEDS_REVIEW", indicative=True).is_held and not price(val_status="NEEDS_REVIEW", indicative=True).is_usable_numeric
    assert price(val_status="EXTRACTED").is_usable_numeric                                             # an official file
    assert price(val_status="OVERRIDDEN", is_overridden=True, indicative=True).is_usable_numeric       # a reviewer entered it


def test_a_held_input_is_named_as_not_confirmed():
    from decimal import Decimal

    from app.services.committee_metrics import _positive
    from app.services.financial_engine import EffectiveValue
    held = EffectiveValue(field_id="f", field_name="price_band_cap", value_text="95", dec_val=Decimal(95), unit="INR", period="IPO_OFFER",
                          acct_basis="NOT_APPLICABLE", source_desc="article.pdf", val_status="NEEDS_REVIEW", indicative=True)
    checked = _positive(held, "Cap price")
    assert checked.status == "PROVISIONAL_INPUT" and "not confirmed" in checked.reason
