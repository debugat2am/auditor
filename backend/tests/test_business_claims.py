"""Strengths and industry quotes on an invented prospectus. Everything quoted must be printed on the cited page."""

from __future__ import annotations

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.services.business_claims import industry, strengths
from tests.test_committee_metrics import Pack
from tests.test_decision_integrity import _seed, workspace  # noqa: F401

BODY = "We have supplied pumps to farms and water utilities since our first year, and our plants run through the year."
TITLES = ["Wide range of pumps for farm, home and industrial use",
          "Long relationships with dealers across several states, supported by a service network of our own",
          "Experienced promoters and management team"]


class Book:
    """A small PDF writer. `b` bold, `i` italic, `h` large bold heading, anything else body text."""

    def __init__(self):
        self.pdf = pymupdf.open()

    def page(self, *lines):
        page, y = self.pdf.new_page(), 80
        page.insert_text((60, 25), "Alpha Pumps Limited", fontsize=8, fontname="hebo")
        for kind, text in lines:
            font, size = {"b": ("hebo", 10), "i": ("heit", 10), "h": ("hebo", 14)}.get(kind, ("helv", 10))
            words, row = text.split(), ""
            for word in [*words, None]:
                if word is None or len(row) + len(word) > 78:
                    page.insert_text((60, y), row, fontsize=size, fontname=font)
                    y, row = y + size + 4, ""
                row = f"{row} {word}".strip() if word else row
            y += 4
        page.insert_text((290, 815), str(self.pdf.page_count), fontsize=9)
        return self

    def read(self, reader):
        pdf = pymupdf.open(stream=self.pdf.tobytes(), filetype="pdf")
        return reader(pdf, {i: p.get_text("text") for i, p in enumerate(pdf, start=1)})


def _strengths_book(style="b", heading="Our Competitive Strengths"):
    contents = ("", "Table of Contents. Our Competitive Strengths, page 2.")
    return (Book().page(contents)
            .page(("h", "OUR BUSINESS"), ("", BODY), ("h", heading), (style, TITLES[0]), ("", BODY), ("i" if style == "b" else "b", "Farm pumps"),
                  ("", BODY), (style, TITLES[1]), ("", BODY))
            .page(("", BODY), (style, "Product Units sold Share"), ("", "Farm 100"), ("", "Home 200"), (style, TITLES[2]), ("", BODY),
                  ("h", "Our Strategies"), (style, "Enter new export markets in the coming years"), ("", BODY)))


@pytest.mark.parametrize("style", ["b", "i"])
def test_strengths_are_the_printed_titles_with_their_pages(style):
    claims = _strengths_book(style).read(strengths)
    assert claims.problem is None
    assert [(page, words, key) for page, _name, words, key in claims.items] == [
        (2, TITLES[0], "STRENGTH_01"), (2, TITLES[1], "STRENGTH_02"), (3, TITLES[2], "STRENGTH_03")]


def test_a_new_section_heading_ends_the_strengths_even_when_it_is_not_about_strategy():
    book = Book().page(("h", "Our Strengths"), ("b", TITLES[0]), ("", BODY), ("b", TITLES[2]), ("", BODY),
                       ("h", "Plants and raw materials"), ("b", "Our largest plant is in the west"), ("", BODY))
    assert [i[2] for i in book.read(strengths).items] == [TITLES[0], TITLES[2]]


def test_strengths_that_cannot_be_told_apart_are_left_for_the_analyst_with_the_page():
    claims = Book().page(("", BODY)).page(("h", "Our Strengths"), ("", TITLES[0]), ("", BODY), ("", TITLES[1]), ("", BODY)).read(strengths)
    assert claims.items == [] and "PDF p.2" in claims.problem and "could not be told apart" in claims.problem


def _numbered(*after, titles=TITLES):
    lines = [x for i, t in enumerate(titles, 1) for x in (("b", f"{i}."), ("b", t), ("", BODY))]
    return Book().page(("b", "OUR STRENGTHS"), *lines, *after)


@pytest.mark.parametrize("after", [
    [("b", "OUR STRATEGIES"), ("b", "1."), ("b", "Enter new export markets in the coming years"), ("", BODY)],
    [("b", "1. Enter new export markets in the coming years"), ("", BODY)],  # a list that starts again
])
def test_numbered_strengths_in_the_style_of_their_heading_are_read(after):
    claims = _numbered(*after).read(strengths)
    assert [i[2] for i in claims.items] == TITLES and claims.problem is None


def test_numbered_strengths_need_an_end_and_no_adverse_title():
    assert _numbered().read(strengths).items == []  # nothing shows where the section stops
    risky = _numbered(("b", "OUR STRATEGIES"), ("", BODY), titles=[*TITLES, "Dependence on a few dealers for most of the sales"])
    assert risky.read(strengths).items == [] and "could not be told apart" in risky.read(strengths).problem


def _alike(*after):
    """Headings and titles in one type style, the case where only the words tell them apart."""
    return Book().page(("b", "Our Strengths"), ("b", TITLES[0]), ("", BODY), ("b", TITLES[2]), ("", BODY), *after)


@pytest.mark.parametrize("next_heading", ["Our Weaknesses", "Risk Factors", "Threats", "Our Strategies", "Our Facilities", "2. Weaknesses", "(b) Threats",
                                          "Material Risk Factors", "3. Principal Risks", "Key risks and uncertainties", "Risks relating to our business"])
def test_the_next_section_is_never_read_as_a_strength(next_heading):
    book = _alike(("b", next_heading), ("b", "High dependence on one customer"), ("", BODY))
    assert [i[2] for i in book.read(strengths).items] == [TITLES[0], TITLES[2]]


def test_titles_that_look_like_headings_are_withheld_when_nothing_closes_the_section():
    claims = _alike(("b", "Dependence of the business on one large customer"), ("", BODY)).read(strengths)
    assert claims.items == [] and "PDF p.1" in claims.problem


def test_an_unknown_heading_in_the_same_style_withholds_the_list_and_names_the_page():
    claims = _alike(("b", "Matters needing attention"), ("b", "High dependence on one customer"), ("", BODY), ("b", "Our Strategy")).read(strengths)
    assert claims.items == [] and "PDF p.1" in claims.problem


@pytest.mark.parametrize("heading", ["Risk Factors.", "Risks specific to our business", "Business risks and mitigants", "Where we depend on others",
                                     "Matters needing attention"])
def test_a_doubtful_heading_stops_the_list_in_any_type_style_and_the_page_is_named(heading):
    book = Book().page(("h", "Our Strengths"), ("b", TITLES[0]), ("", BODY), ("b", TITLES[2]), ("", BODY),
                       ("b", heading), ("b", "High order volumes from one customer"), ("", BODY), ("h", "Our Strategy"))
    claims = book.read(strengths)
    assert [i[2] for i in claims.items] == [TITLES[0], TITLES[2]]
    assert heading == "Risk Factors." or "PDF p.1" in claims.problem and heading in claims.problem


def test_a_negative_title_is_never_a_strength_even_without_a_heading():
    book = Book().page(("h", "Our Strengths"), ("b", TITLES[0]), ("", BODY), ("b", TITLES[2]), ("", BODY),
                       ("b", "High dependence on one customer"), ("", BODY), ("h", "Our Strategy"))
    claims = book.read(strengths)
    assert [i[2] for i in claims.items] == [TITLES[0], TITLES[2]] and "High dependence on one customer" in claims.problem


@pytest.mark.parametrize("heading", ["Risk Factors.", "Risks specific to our business", "Business risks and mitigants", "Threats and challenges"])
@pytest.mark.parametrize("style", ["b", ""])
def test_a_doubtful_heading_stops_the_industry_quotes_and_the_page_is_named(heading, style):
    book = Book().page(("h", "INDUSTRY OVERVIEW"), ("", SIZED), (style, heading), ("", "The market was expected to grow by 70% in an unrealistic stress scenario."))
    texts = {i: p.get_text("text") for i, p in enumerate(book.pdf, start=1)}
    for claims in (book.read(industry), industry(None, texts)):
        assert "70%" not in str(claims.items) and "valued at INR 120 billion" in str(claims.items)
        assert heading == "Risk Factors." or "PDF p.1" in claims.problem and heading in claims.problem


def test_a_strength_that_mentions_risk_is_still_a_strength():
    book = Book().page(("h", "Our Strengths"), ("b", TITLES[0]), ("", BODY), ("b", "Strong risk management and quality control"), ("", BODY),
                       ("h", "Our Strategies"))
    assert [i[2] for i in book.read(strengths).items] == [TITLES[0], "Strong risk management and quality control"]


def test_a_mention_of_strengths_is_not_the_section():
    claims = Book().page(("b", "Risks"), ("", 'See "Our Business - Our Strengths" on page 90. Our strengths may not last.')).read(strengths)
    assert claims.items == [] and claims.problem is None


SOURCE = ('The figures in this section are taken from the report titled "Pumps in India" dated May 1, 2031 prepared by Beta Research, '
          "which was commissioned and paid for by our Company.")
SIZED = "The Indian pump market was valued at INR 120 billion in Fiscal 2030 and is expected to grow at a CAGR of 8.5% up to Fiscal 2035."
SHARE = "Demand for farm pumps grew by 6% in Fiscal 2030, supported by rural power supply."


def _industry_book():
    return (Book().page(("", "Table of Contents")).page(("h", "INDUSTRY OVERVIEW"), ("", SOURCE), ("b", "Global economy"),
                        ("", "India's GDP is projected to grow at 6.5% in the year, ahead of the industry average."),
                        ("b", "Indian pump market"), ("", SIZED + " Pumps move water from wells to fields."))
            .page(("", SHARE)).page(("h", "OUR BUSINESS"), ("", "We expect our market share to grow at 40% in the coming years.")))


def test_industry_lines_are_whole_printed_sentences_and_name_the_report_behind_them():
    claims = _industry_book().read(industry)
    assert [(page, name, words) for page, name, words, _key in claims.items] == [
        (2, "industry_statements", SIZED), (3, "industry_statements", SHARE), (2, "industry_report_source", SOURCE)]


@pytest.mark.parametrize("heading", ["RISK FACTORS", "Objects of the Offer", "SECTION V: FINANCIAL INFORMATION", "OUR MANAGEMENT", "2. Risk Factors",
                                     "Material Risk Factors"])
@pytest.mark.parametrize("style", ["h", "b", ""])
def test_the_industry_chapter_ends_where_any_other_chapter_starts(heading, style):
    after = [(style, heading), ("", "The market is expected to grow by 70% in a stress scenario that is unlikely.")]
    for book in (Book().page(("h", "INDUSTRY OVERVIEW"), ("", SIZED)).page(*after), Book().page(("h", "INDUSTRY OVERVIEW"), ("", SIZED), *after),
                 Book().page(("h", "INDUSTRY OVERVIEW"), ("", SIZED)).page(("", SHARE), *after)):
        assert {i[2] for i in book.read(industry).items} <= {SIZED, SHARE}
        texts = {i: p.get_text("text") for i, p in enumerate(book.pdf, start=1)}
        assert "70%" not in str(industry(None, texts).items) and SIZED.split(" and ")[0] in str(book.read(industry).items)


def test_text_above_the_industry_heading_belongs_to_another_chapter():
    book = Book().page(("", "The market is expected to grow by 70% in a stress scenario that is unlikely."), ("h", "INDUSTRY OVERVIEW"), ("", SIZED))
    assert [i[2] for i in book.read(industry).items] == [SIZED]


def test_a_reference_to_another_chapter_inside_a_sentence_ends_nothing():
    book = Book().page(("h", "INDUSTRY OVERVIEW"), ("", "For the matters that can affect these figures, see"), ("", '"Risk Factors"'), ("", "on page 30."), ("", SIZED))
    assert SIZED in [i[2] for i in book.read(industry).items]


def test_a_report_is_quoted_only_when_the_chapter_says_its_information_comes_from_it():
    book = Book().page(("h", "INDUSTRY OVERVIEW"), ("", "The report was prepared by Example Ltd. It covers adjacent sectors."), ("", SIZED))
    assert [i[1] for i in book.read(industry).items] == ["industry_statements"]


def test_statements_on_other_subjects_or_that_lean_on_an_earlier_sentence_are_not_quoted():
    about = 'The information in this section is derived from the industry report titled "Assessment of the Indian Irrigation Pump Market" dated May 2, 2031.'
    other = "Freeland's growth is projected at 4.4% in the year as demand for property weakens."
    leaning = "This makes the irrigation pump market likely to grow at 9% a year in the longer run."
    book = Book().page(("h", "INDUSTRY OVERVIEW"), ("", about), ("", other), ("", leaning), ("", SIZED))
    got = [i[2] for i in book.read(industry).items]
    assert other not in got and leaning not in got and SIZED in got
    # Without a title nothing says what the subject is, so the sentence stays for the reviewer.
    assert other in [i[2] for i in Book().page(("h", "INDUSTRY OVERVIEW"), ("", other)).read(industry).items]
    # A chapter with nothing on its own subject gives the source and no filler.
    assert [i[1] for i in Book().page(("h", "INDUSTRY OVERVIEW"), ("", about), ("", other)).read(industry).items] == ["industry_report_source"]


def test_an_industry_chapter_without_figures_says_so():
    claims = Book().page(("h", "INDUSTRY OVERVIEW"), ("", "Pumps move water from wells to fields. Rs. 5 coins are round.")).read(industry)
    assert claims.items == [] and "PDF p.1" in claims.problem
    assert Book().page(("", SIZED)).read(industry).items == []  # no industry chapter


def test_claims_reach_the_note_and_workbook_with_pages_and_follow_a_correction(workspace, reviewer_headers):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    url = f"/api/cases/{deal_id}"
    book = _strengths_book()
    book.pdf.insert_pdf(_industry_book().pdf)
    with TestClient(app, headers=reviewer_headers) as client:
        def upload(name, content, **data):
            r = client.post(f"{url}/documents", files={"file": (name, content, "application/pdf")}, data={"doc_type": "RHP", **data})
            assert r.status_code == 201, r.text
            assert client.post(f"{url}/extract", json={}).status_code == 200
            return r.json()["document"]["doc_id"]

        doc_id = upload("alpha.pdf", book.pdf.tobytes())
        fields = {(f["field_name"], f["period"]): f for f in client.get(f"{url}/fields").json()["fields"]}
        second = fields["issuer_strengths", "STRENGTH_02"]
        assert (second["raw_value"], second["pdf_page_index"], second["val_status"]) == (TITLES[1], 2, "EXTRACTED")
        assert fields["industry_statements", "INDUSTRY_01"]["pdf_page_index"] == 5

        pack = Pack(client, deal_id)
        assert pack.note["Strength 2"] == TITLES[1] and pack.note["Industry 1"] == SIZED and pack.note["Report the chapter cites"] == SOURCE
        assert "issuer's own claims" in pack.paragraphs and "could be quoted" not in pack.paragraphs
        cites = {row.cells[0].text: row.cells[3].text for t in pack.doc.tables for row in t.rows if len(row.cells) == 4}
        assert "alpha.pdf" in cites["Strength 3"] and "3" in cites["Strength 3"]
        rows = [r for r in pack.values["05_Risks_&_Peer_Market"].iter_rows(min_row=6, values_only=True) if r[0] == "issuer_strengths"]
        assert [(r[1], r[2]) for r in rows] == [(t, "ISSUER_CLAIM") for t in TITLES]

        r = client.post(f"{url}/overrides", json={"field_id": second["field_id"], "revised_value": "Long relationships with dealers",
                                                  "revised_unit": "TEXT", "reason": "Shortened after checking the page"})
        assert r.status_code == 201, r.text
        pack = Pack(client, deal_id)
        assert pack.note["Strength 2"] == "Long relationships with dealers"

        plain = Book().page(("h", "Our Strengths"), ("", BODY), ("", BODY))
        upload("plain.pdf", plain.pdf.tobytes(), supersedes_doc_id=doc_id)
        raised = [e["trigger_detail"] for e in client.get(f"{url}/exceptions").json() if e["category"] == "LOW_CONFIDENCE_OR_TABLE"]
        assert any("plain.pdf" in d and "could not be told apart" in d for d in raised)
        pack = Pack(client, deal_id)
        # The corrected strength is a reviewer's value and stays; the industry quotes went with their document.
        assert "No industry figures could be quoted" in pack.paragraphs
        assert [k for k in pack.note if k.startswith(("Strength ", "Industry "))] == ["Strength 1"]


EXPORTS = "Exports of the Indian pump industry grew at a CAGR of 9.3% over the last decade, from USD 42 million in 2021 to USD 101.5 million in 2031."
CHAPTER = (("h", "INDUSTRY OVERVIEW"), ("", "Pumps move water from wells to fields."))


def _quotes(*lines, text_only=False):
    book = Book().page(*CHAPTER, *lines)
    if not text_only:
        return [i[2] for i in book.read(industry).items]
    return [i[2] for i in industry(None, {i: p.get_text("text") for i, p in enumerate(book.pdf, start=1)}).items]


@pytest.mark.parametrize("text_only", [False, True])
@pytest.mark.parametrize("before", [
    (("", "5.5.2."), ("", "Export Surge and Strategic Reorientation")),
    (("", "5.5.2. Export Surge and Strategic Reorientation"),),
    (("", "6."), ("", "Exports of Pumps")),
    (("", "Key drivers of the market include:"), ("", "•"),),
    (("", "• The market is growing on rural demand by 2031"), ("", "3.4.2."), ("", "Exports and Imports"),),
    (("", "•"), ("", "The market is expected to reach USD 5 billion by 2035"), ("", "•"),),
])
def test_a_quote_starts_after_a_bullet_a_heading_or_a_section_number(before, text_only):
    assert _quotes(*before, ("", EXPORTS), text_only=text_only) == [EXPORTS]


def test_a_quote_ends_at_the_next_point_and_an_unfinished_point_is_left_out():
    second = "Farm demand is projected to grow at 7% a year up to 2035."
    assert _quotes(("", "•"), ("", EXPORTS), ("", "•"), ("", second), ("", "3.4.2."), ("", "Imports")) == [EXPORTS, second]
    assert _quotes(("", "•"), ("", "The pump market is expected to grow at 9% a year"), ("", "3.4.2."), ("", "Imports"), ("", "Imports are small.")) == []


def test_decimals_dates_and_wrapped_lines_are_not_cut():
    long = ("The Indian pump market, which stood at USD 14.4 billion on March 31, 2031 and had grown by 2.5 times in ten years, is expected "
            "to reach USD 20.6 billion by December 31, 2035.")
    assert _quotes(("", long)) == [long] and _quotes(("", long), text_only=True) == [long]
    # The last line of the sentence is a number of its own.
    page = Book().page(*CHAPTER)
    page.pdf[0].insert_text((60, 200), "The market for farm pumps in all the states of India taken together is valued at USD", fontsize=11)
    page.pdf[0].insert_text((60, 214), "14.4 billion, and the market for home pumps in all these states is valued at about USD", fontsize=11)
    page.pdf[0].insert_text((60, 228), "10.2.", fontsize=11)
    [quote] = [i[2] for i in page.read(industry).items]
    assert quote.startswith("The market for farm") and quote.endswith("USD 10.2.")


@pytest.mark.parametrize("sentence", [
    "This supports a market that is expected to grow at 9% a year.",
    "Rural power: This supports a market that is expected to grow at 9% a year.",
    "As a result, the pump market is expected to grow at 9% a year.",
])
def test_a_sentence_that_leans_on_the_one_before_is_not_quoted_alone(sentence):
    assert _quotes(("", sentence)) == []


def test_the_rest_of_a_sentence_from_the_page_before_is_not_quoted():
    book = Book().page(*CHAPTER, ("", "The largest and by far the fastest growing market is")).page(("", "India where demand is expected to grow at 9% a year up to 2035."), ("", EXPORTS))
    assert [i[2] for i in book.read(industry).items] == [EXPORTS]
