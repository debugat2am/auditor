"""A held check names what is missing or what does not compare. The verdicts themselves are tested elsewhere."""

from decimal import Decimal

from app.services.financial_engine import EffectiveValue
from app.services.policy_engine import _profit_hold, _still_needed


def _pat(period, basis="CONSOLIDATED", amount="5", status="EXTRACTED"):
    return EffectiveValue(field_id=period, field_name="pat", value_text=amount, dec_val=Decimal(amount), unit="INR_CRORE", period=period,
                          acct_basis=basis, val_status=status, source_desc="alpha.pdf (p.4)")


def test_only_the_missing_inputs_are_named():
    assert _still_needed({"the bid": True, "the net worth": None, "the balances": False}) == "Not tested. Still needed: the net worth; the balances."


def test_a_change_of_basis_names_the_years_and_leaves_the_decision_open():
    text = _profit_hold([_pat("FY27", "STANDALONE"), _pat("FY28"), _pat("FY29")], 3)
    assert "FY27 standalone; FY28, FY29 consolidated" in text and "positive in each year" in text and "A reviewer decides" in text
    loss = _profit_hold([_pat("FY27", "STANDALONE", "-1"), _pat("FY28"), _pat("FY29")], 3)
    assert "positive" not in loss
    assert "basis not stated" in _profit_hold([_pat("FY27", "NOT_APPLICABLE"), _pat("FY28"), _pat("FY29")], 3)


def test_other_reasons_for_holding_the_profit_check():
    assert _profit_hold([_pat("FY29")], 3) == "PAT was read for 1 of the 3 required years."
    assert _profit_hold([], 3) == "PAT was read for 0 of the 3 required years."
    assert "not consecutive: FY25, FY28, FY29" in _profit_hold([_pat("FY25"), _pat("FY28"), _pat("FY29")], 3)
    assert "PAT for FY28 is in conflict" in _profit_hold([_pat("FY27"), _pat("FY28", status="CONFLICTING"), _pat("FY29")], 3)
