"""What the issuer does and the industry it names, quoted from the prospectus. All companies are invented."""

import pytest
from types import SimpleNamespace

from app.services.extractor import _offer_type, _valid_label_value
from app.services.filing_layouts import TableState
from app.services.issuer_profile import business_description, industry_title, issuer_profile, products_offered

LEGAL = "Unless the context requires, we are a company subject to the laws of India and references are to this Red Herring Prospectus. "
FIRST = "We are a maker of ceramic tiles and sanitary fittings with two plants in the state of Alpha Pradesh."


def _chapter(body, head="OUR BUSINESS"):
    return {60: f"178\n{head}\n{LEGAL}\n", 61: f"179\nOverview\n{body}\n"}


@pytest.mark.parametrize("body, words", [
    (f"{FIRST} We sell in nine states.", FIRST),
    ("Founded in 2011 in Beta Nagar, we are a maker of ceramic tiles for homes and offices. We sell in nine states.",
     "Founded in 2011 in Beta Nagar, we are a maker of ceramic tiles for homes and offices."),
    ("Our Company is engaged in the business of ceramic tiles, which it sells to dealers. More follows.",
     "Our Company is engaged in the business of ceramic tiles, which it sells to dealers."),
])
def test_the_first_sentence_on_the_business_is_quoted(body, words):
    assert business_description(_chapter(body)) == (61, "business_description", words, "IPO_OFFER")


def test_legal_wording_and_other_chapters_describe_no_business():
    assert business_description(_chapter("Our strategy is explained below. We sell in nine states.")) is None
    assert business_description({5: f"TABLE OF CONTENTS\nOUR BUSINESS\n{FIRST}"}) is None
    assert business_description({5: f"OUR MANAGEMENT\n{FIRST}"}) is None


@pytest.mark.parametrize("body, words", [
    ("We have grown. Our portfolio comprises wall tiles, floor tiles and basins. We sell in nine states.", "Our portfolio comprises wall tiles, floor tiles and basins."),
    ("Source: Trade Report, page 4 our products include wall tiles. Our products include floor tiles and basins.", "Our products include floor tiles and basins."),
])
def test_what_the_issuer_sells_is_quoted_from_its_own_sentence(body, words):
    assert products_offered(_chapter(body), 60) == (61, "product_lines", words, "IPO_OFFER")
    assert not [i for i in issuer_profile(_chapter(body), True, products_known=True).items if i[1] == "product_lines"]


@pytest.mark.parametrize("body", ["Our portfolio of intellectual property includes nine designs.", "Our services are used by customers including Beta Homes Limited.",
                                  "The products of the industry include tiles and basins.", "We make tiles."])
def test_other_lists_are_not_products(body):
    assert products_offered(_chapter(body), 60) is None and products_offered(_chapter(body), None) is None


def test_the_industry_comes_from_the_report_title_used_most():
    texts = {3: "the report titled “Indian Ceramics Industry” dated May 1", 4: "report titled “Indian Ceramics Industry” and the report titled “Paints Sector”",
             5: "the audit report titled “Emphasis of matter”"}
    assert industry_title(texts) == (3, "sector_industry", "Indian Ceramics Industry", "IPO_OFFER")
    assert issuer_profile(texts, sector_known=True).items == [] and industry_title({5: texts[5]}) is None


def test_running_text_is_no_sector():
    def c(raw):
        return SimpleNamespace(field_name="sector_industry", raw_value=raw, doc_type="RHP", norm_unit="TEXT", verbatim_quote=raw, extraction_method="LINE", domain="issuer_business")
    assert _valid_label_value(c("Ceramics and building materials"))
    assert not _valid_label_value(c("Weather affects output. Prices also move with the season"))
    assert not _valid_label_value(c(" ".join(["word"] * 15)))


def test_a_peer_figure_printed_as_na_is_reported_as_printed():
    table = [["Name of the company", "P/E", "RoNW (%)", "NAV (₹)", "EPS (₹)"], ["Beta Tiles Limited", "31.50", "NA", "90.02", "10.93"], ["Gamma Tiles Limited", "NA", "17.00", "81.10", "9.10"]]
    state = TableState()
    found = {(name, key): (raw, norm) for name, raw, _q, norm, key, *_ in state._peers("", [table], 12)}
    assert found["peer_ronw_pct", "PEER_0001"] == ("NA", None) and found["peer_pe_ratio", "PEER_0002"] == ("NA", None)
    assert found["peer_pe_ratio", "PEER_0001"][0] == "31.50"


def test_the_printed_offer_words_set_the_case_structure():
    assert [_offer_type(w) for w in ("Offer for Sale", "Fresh  Issue", "Fresh Issue and Offer for Sale", "mixed", "Rights issue", None)] == [
        "OFS", "FRESH", "MIXED", "MIXED", None, None]
