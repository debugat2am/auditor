"""Risk headings and the litigation table are quoted from the prospectus as printed. All companies and figures are invented."""

import pymupdf

from app.services.litigation import amount_unit, company_matters, litigation, parse_row, summary_rows
from app.services.risk_factors import risk_factors

TABLE = """A summary of matters is given below.
Name of entity
Number of criminal proceedings
Number of tax proceedings
Number of statutory or regulatory proceedings
Number of disciplinary actions by the SEBI or the Stock Exchanges against our Promoters in the last five years
Number of material civil proceedings*
Aggregate amount involved in ₹ million^
Company
Against our Company 1 6 3 NA 1 88.92
By our Company 4 Nil Nil N.A. Nil 10.00
Promoters
Against our Promoters Nil Nil Nil Nil 2# 1,030.50@
Notes: * see the policy"""

MATTERS = """I. Litigation involving our Company
Litigation against our Company
Material civil litigation
1. Alpha Traders filed a suit dated May 2, 2031 against our Company before the City Court. The claim is for ₹4.20 million.
Criminal proceedings
As on the date of this document, there are no outstanding criminal proceedings against our Company.
Actions taken by regulatory or statutory authorities
As on the date of this document, there are no outstanding regulatory or statutory actions against our Company. Nothing else applies here.
II. Litigation involving our Directors
Actions taken by regulatory or statutory authorities
1. A notice was issued to one of our Directors on June 1, 2030 by the authority for late filing."""


def _pdf(*pages):
    """Each page is a list of (style, line). "b" is bold."""
    pdf, texts = pymupdf.open(), {}
    for n, lines in enumerate(pages, 1):
        page = pdf.new_page()
        for i, (style, line) in enumerate(lines):
            page.insert_text((60, 90 + 14 * i), line, fontsize=10, fontname="hebo" if style == "b" else "helv")
        texts[n] = page.get_text()
    return pdf, texts


START = ("b", "Internal Risk Factors")


def _items(claims, name):
    return {key: (page, words) for page, field, words, key in claims.items if field == name}


def test_headings_are_quoted_in_order_and_the_figure_is_on_the_same_subject():
    pdf, texts = _pdf([
        START, ("b", "1."), ("b", "We depend on a few dealers for most of our sales of ceramic tiles, and losing"), ("b", "any dealer may hurt us."),
        ("", "Our head office is 40.00% owned and was bought from a trust in an earlier year."),
        ("", "Our five largest dealers bought 61.40% of the ceramic tiles we sold in the year."),
        ("b", "2. Our kilns may stop working without notice and repairs may take many weeks."),
        ("", "We have had no such stoppage so far in any of our plants or offices."),
        ("", "1. This numbered line is not bold and is not a risk heading at all."),
    ], [("b", "3. Gas prices rose by 18.50% in one year and may rise again in the coming years."), ("", "Gas is our main fuel.")])
    claims = risk_factors(pdf, texts)
    heads, figures = _items(claims, "risk_factor_headings"), _items(claims, "top_quantified_risks")
    assert heads["RISK_001"] == (1, "We depend on a few dealers for most of our sales of ceramic tiles, and losing any dealer may hurt us.")
    assert [heads[k][0] for k in sorted(heads)] == [1, 1, 2]
    # The ownership of the office is a figure below the heading, but says nothing about dealers or tiles.
    assert figures["RISK_001"][1].startswith("Our five largest dealers") and "RISK_002" not in figures
    assert figures["RISK_003"] == heads["RISK_003"]  # the heading gives the figure itself
    assert "up to number 3" in claims.problem and all(words in " ".join(texts[p].split()) for p, _f, words, _k in claims.items)


def test_a_flattened_table_is_never_taken_for_a_sentence():
    pdf, texts = _pdf([
        START, ("b", "1. Occupancy of our rooms depends on the season and on local festivals each year."),
        ("", "Occupancy of rooms 74.26% 62.50% 72.81% 66.34% season 69.41% 68.80% rooms 5,690 5,677 end."),
        ("", "The table below shows the occupancy of our rooms by season, which was 71.00% overall."),
        ("b", "2. Another risk heading of a normal length is printed here in bold type."),
    ])
    assert _items(risk_factors(pdf, texts), "top_quantified_risks") == {}


def test_a_heading_that_runs_over_the_page_says_so():
    pdf, texts = _pdf([START, ("b", "1. Our lease ends soon. If it is not renewed on terms that we can accept, we")],
                      [("", "31"), ("b", "may have to move our only plant."), ("", "The lease is for land.")])
    claims = risk_factors(pdf, texts)
    assert _items(claims, "risk_factor_headings")["RISK_001"] == (1, "Our lease ends soon.")
    assert "continues on the next page" in claims.problem


def test_a_heading_line_that_is_not_all_bold_is_kept():
    pdf, texts = _pdf([START, ("b", "1. Our brands may lose value and a decline in visits to our shops, will"), ("", "affect our sales in every state."),
                       ("", "We own three brands.")])
    assert _items(risk_factors(pdf, texts), "risk_factor_headings")["RISK_001"][1].endswith("will affect our sales in every state.")


def test_no_risk_chapter_gives_nothing():
    pdf, texts = _pdf([("b", "1. A bold numbered line in some other chapter of the document.")])
    assert risk_factors(pdf, texts).items == [] and risk_factors(None, {1: "Internal Risk Factors"}).items == []


def test_litigation_rows_keep_the_printed_counts_and_unit():
    rows = summary_rows({4: TABLE})
    assert [r[3] for r in rows] == ["SUMMARY_00", "SUMMARY_01", "SUMMARY_02", "SUMMARY_03"] and {r[0] for r in rows} == {4}
    assert amount_unit(rows[0][2]) == "₹ million"
    assert parse_row(rows[1][2]) == ["Against our Company", "1", "6", "3", "NA", "1", "88.92"]
    assert parse_row(rows[3][2]) == ["Against our Promoters", "Nil", "Nil", "Nil", "Nil", "2#", "1,030.50@"]
    flat = " ".join(TABLE.split())
    assert all(words in flat for _p, _f, words, _k in rows)


def test_a_table_with_another_column_order_or_a_short_row_is_not_read():
    assert summary_rows({1: TABLE.replace("criminal", "tax").replace("Number of tax proceedings\nNumber of tax", "Number of tax proceedings\nNumber of criminal")}) == []
    assert summary_rows({1: TABLE.replace("Against our Company 1 6 3 NA 1 88.92", "Against our Company 1 6 3 1 88.92")}) == []
    short = litigation({1: TABLE.replace("By our Company 4 Nil", "By our Company Nil")})  # the second row is a cell short
    assert short.items == [] and "PDF p.1 could not be read in full" in short.problem
    assert parse_row("See the policy") is None


def test_the_fullest_copy_of_the_table_is_used():
    short = TABLE.split("Promoters\nAgainst")[0]
    assert {r[0] for r in summary_rows({2: short, 9: TABLE})} == {9}


def test_company_matters_stop_before_the_other_parties():
    found = {(name, key): words for _p, name, words, key in company_matters({7: MATTERS})}
    assert found["statutory_regulatory_flags", "IPO_OFFER"] == (
        "As on the date of this document, there are no outstanding regulatory or statutory actions against our Company.")
    assert found["material_litigations", "CIVIL_CASE"].startswith("Alpha Traders filed a suit") and "₹4.20 million." in found["material_litigations", "CIVIL_CASE"]
    # Without an own heading, the directors' notice is not reported as the company's.
    head, _, rest = MATTERS.partition("Actions taken by regulatory")
    only = company_matters({7: head + rest[rest.index("II. Litigation"):]})
    assert [name for _p, name, _w, _k in only] == ["material_litigations"]


def test_nil_is_quoted_with_its_heading_and_never_inferred():
    text = "Litigation against our Company\nCriminal Litigation\nNil\nActions taken by Regulatory or Statutory Authorities\nNil\nLitigation by our Company\nNil"
    assert [(i[1], i[2]) for i in litigation({3: text}).items] == [
        ("statutory_regulatory_flags", "Actions taken by Regulatory or Statutory Authorities Nil")]
    assert litigation({3: "Litigation against our Company\nLitigation by our Company\nNil"}).items == []
