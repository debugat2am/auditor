"""The summary of contingent liabilities, on an invented company."""

import pytest

from app.services.contingent import contingent_liabilities, parse_item, printed_unit, read_summary
from app.services.filing_layouts import contingent_total

PAGE = """92
SUMMARY OF CONTINGENT LIABILITIES
The summary of our contingent liabilities as at June 30, 2031 is set forth below:
(in ₹ million)
Particulars
As at June 30, 2031
Contingent liabilities (A)
Bank guarantees
{first}
Demands for income tax raised for various years, order under
Section 73
3.50
Demand for levy
-
Total (A)
{total}
Capital commitments
99.00
For further details, see page 300.
"""


def page(first="30.00", total="33.50"):
    return PAGE.format(first=first, total=total)


def words(text):
    return [w for _n, _name, w, _key in contingent_liabilities({7: text}).items]


def test_every_item_with_an_amount_is_quoted_and_a_dash_is_not():
    assert words(page()) == ["(in ₹ million) Particulars As at June 30, 2031 Contingent liabilities (A)", "Bank guarantees 30.00",
                             "Demands for income tax raised for various years, order under Section 73 3.50"]
    assert [k for *_x, k in contingent_liabilities({7: page()}).items] == ["HEAD", "ITEM_01", "ITEM_02"]


def test_a_section_number_is_not_the_amount():
    assert parse_item("Demand under Section 73 3.50") == ("Demand under Section 73", ["3.50"])
    assert parse_item("Bank guarantees 30.00 28.00 -") == ("Bank guarantees", ["30.00", "28.00", "-"])


def test_the_unit_comes_from_the_table_head():
    assert [printed_unit(h) for h in ("(in ₹ million) Particulars", "(₹ in lakhs) Sr.No", "Particulars")] == ["₹ million", "₹ lakhs", "as printed"]


def test_the_total_is_a_figure_only_if_the_items_add_up_to_it():
    (name, raw, quote, crore, *_rest), = contingent_total(page(), [])
    assert (name, raw, quote, float(crore)) == ("contingent_liabilities_cr", "33.50", "Total (A) 33.50", 3.35)
    assert list(contingent_total(page(total="43.50"), [])) == []


def test_a_share_of_net_worth_is_kept_and_no_total_is_made_up():
    text = page().split("Particulars")[0] + """Particulars
As at September 30,
2031
Net Worth as of
September 30, 2031
As a % of Net Worth
Legal claims
9.00
600.00
1.50%
Indirect tax claims
900.00
150.00%
Notes:
(1) The company has replied.
"""
    assert words(text)[1:] == ["Legal claims 9.00 600.00 1.50%", "Indirect tax claims 900.00 150.00%"]
    assert read_summary(text).total_crore is None and list(contingent_total(text, [])) == []


@pytest.mark.parametrize("change", [
    ("As at June 30, 2031\nContingent", "As at March 31, 2030\nAs at June 30, 2031\nContingent"),  # the first column is not the latest
    ("30.00\n", "30.00\n28.00\n"),                                                                # one row has a figure more than the others
    ("(in ₹ million)\n", ""),                                                                      # no unit
])
def test_an_unsure_table_gives_nothing(change):
    assert words(page().replace(*change)) == []
