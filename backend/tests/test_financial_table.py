"""One column per period, each with its accounting basis, in the note and as the calculations use them."""

from decimal import Decimal

from app.services.financial_engine import EffectiveValue
from app.services.financial_table import basis_sentence, financial_table, history_view

YEARS = ["FY27", "FY28", "FY29"]


def _v(name, period, basis="CONSOLIDATED", amount="10"):
    return EffectiveValue(field_id=f"{name}-{period}-{basis}", field_name=name, value_text=amount, dec_val=Decimal(amount), unit="INR_CRORE",
                          period=period, acct_basis=basis, val_status="EXTRACTED", source_desc="alpha.pdf p.4")


def _map(*values):
    out = {}
    for v in values:
        out.setdefault(v.field_name, []).append(v)
    return out


def test_each_year_shows_its_own_basis_and_the_change_is_explained():
    by_name = _map(_v("pat", "FY27", "STANDALONE"), *[_v("pat", y) for y in ("FY28", "FY29", "3MFY30")])
    table = financial_table(by_name, YEARS)
    assert table.columns == [*YEARS, "3MFY30"]
    assert [table.basis[c] for c in table.columns] == ["Standalone", "Consolidated", "Consolidated", "Consolidated"]
    text = basis_sentence(by_name, YEARS)
    assert "FY27 standalone; FY28, FY29, 3MFY30 consolidated" in text and "growth is not calculated between years on different bases" in text
    assert "EBITDA FY28" in table.missing and "PAT FY28" not in table.missing


def test_one_basis_makes_no_claim_about_growth():
    text = basis_sentence(_map(*[_v("pat", y) for y in YEARS]), YEARS)
    assert "FY27, FY28, FY29 consolidated." in text and "growth" not in text


def test_an_unstated_basis_is_said_and_never_assumed():
    text = basis_sentence(_map(*[_v("pat", y, "NOT_APPLICABLE") for y in YEARS]), YEARS)
    assert "do not state" in text and "consolidated." in text and "Accounting basis:" not in text


def test_lines_on_different_bases_in_one_year_are_named():
    by_name = _map(_v("pat", "FY29"), _v("ebitda", "FY29", "STANDALONE"))
    assert financial_table(by_name, YEARS).basis["FY29"] == "Mixed. Standalone: EBITDA; Consolidated: PAT"
    assert financial_table(by_name, YEARS).basis["FY28"] == "No figures"
    assert "FY29 has mixed bases" in basis_sentence(by_name, YEARS)


def test_the_same_amount_under_both_labels_shows_the_basis_used_for_growth():
    """A "consolidated" summary that repeats a standalone year must not show that year as consolidated."""
    by_name = _map(_v("pat", "FY27", "STANDALONE"), _v("pat", "FY27"), _v("pat", "FY28"), _v("pat", "FY29"))
    assert financial_table(by_name, YEARS).basis["FY27"] == "Standalone"
    assert basis_sentence({}, YEARS) == "No figure was read for any year."


def test_the_screen_shows_open_conflicts_and_gaps_as_words():
    conflict = _v("pat", "FY28")
    conflict.val_status = "CONFLICTING"
    view = history_view(_map(_v("pat", "FY27", "STANDALONE", "1234.5"), conflict, _v("ebitda", "FY29")), YEARS)
    pat = next(r for r in view["rows"] if r["label"] == "PAT")
    assert [c["text"] for c in pat["cells"]] == ["1234.50", "Conflict", ""] and pat["cells"][0]["source"] == "alpha.pdf p.4"
    assert view["basis"] == ["Standalone", "Consolidated", "Consolidated"] and "different bases" in view["note"]
