"""Wave 5A — Table 9.1 weighted acceptance scorecard regression tests.

Asserts the seven-criterion weighted matrix (FINAL.pdf Table 9.1 / AUDITOR_IMPLEMENTATION_PLAN.md:339)
is emitted with exact names, weights and ordering; that the weighted total is computed transparently;
that Productivity stays PENDING_MANUAL_BASELINE; and — critically — that missing/failed external
evidence can NEVER silently become a real-world PASS. COM/Office is not required by these tests.
"""

from __future__ import annotations

from scripts.run_phase5_evaluation import (
    _TABLE_9_1_CRITERIA,
    build_table_9_1_weighted_scorecard,
)

# Exact plan weights & order (AUDITOR_IMPLEMENTATION_PLAN.md:339).
_EXPECTED = [
    ("Extraction", 20),
    ("Numerical", 20),
    ("Traceability", 15),
    ("Policy", 15),
    ("Output Completeness", 10),
    ("Productivity", 10),
    ("Usability & Auditability", 10),
]

_ALL_PASS_METRICS = dict(
    citation_pct=100.0, extraction_populated=43, extraction_total=70,
    numerical_parity_passed=True, recalc_backend="com", cells_checked=16, formula_errors=0,
    number_lock_passed=True, unbound_literals_count=0, headings_matched=10, headings_total=10,
    external_llm_calls=0, output_completeness_pct=100.0, policy_gates_executed=8,
)


def test_5a_scorecard_has_exact_seven_criteria_names_and_order() -> None:
    sc = build_table_9_1_weighted_scorecard(_ALL_PASS_METRICS)
    names = [c["criterion"] for c in sc["criteria"]]
    assert names == [n for n, _w in _EXPECTED]
    # Source constant must match too (no drift between constant and output).
    assert [(n, w) for n, w, _t in _TABLE_9_1_CRITERIA] == _EXPECTED


def test_5a_scorecard_weights_match_plan_and_sum_to_100() -> None:
    sc = build_table_9_1_weighted_scorecard(_ALL_PASS_METRICS)
    weights = [(c["criterion"], c["weight_pct"]) for c in sc["criteria"]]
    assert weights == _EXPECTED
    assert sc["weights_sum_pct"] == 100
    assert sum(c["weight_pct"] for c in sc["criteria"]) == 100


def test_5a_weighted_total_is_calculated_transparently() -> None:
    sc = build_table_9_1_weighted_scorecard(_ALL_PASS_METRICS)
    for c in sc["criteria"]:
        assert c["weighted_points"] == round(c["weight_pct"] * c["synthetic_fraction"], 2)
    recomputed = round(sum(c["weighted_points"] for c in sc["criteria"]), 2)
    assert sc["synthetic_infrastructure_readiness_pct"] == recomputed
    # All synthetic machinery passing => 10+20+15+7.5+10+0+5.
    assert recomputed == 67.5


def test_5a_productivity_and_usability_stay_honest() -> None:
    sc = build_table_9_1_weighted_scorecard(_ALL_PASS_METRICS)
    by = {c["criterion"]: c for c in sc["criteria"]}
    prod = by["Productivity"]
    assert prod["synthetic_status"] == "PENDING_MANUAL_BASELINE"
    assert prod["synthetic_fraction"] == 0.0 and prod["weighted_points"] == 0.0
    assert "OQ-17" in prod["blocker_or_reason"]
    # Usability is partial (synthetic only), never a full real-world PASS.
    assert by["Usability & Auditability"]["real_world_status"] == "BLOCKED"
    assert by["Usability & Auditability"]["synthetic_fraction"] < 1.0


def test_5a_externally_blocked_criteria_cannot_become_real_world_pass() -> None:
    """Extraction and Policy depend on absent external evidence: real-world status must stay
    BLOCKED and their synthetic fraction capped below 1.0 regardless of synthetic metrics."""
    sc = build_table_9_1_weighted_scorecard(_ALL_PASS_METRICS)
    by = {c["criterion"]: c for c in sc["criteria"]}
    for name in ("Extraction", "Policy"):
        assert by[name]["real_world_status"] == "BLOCKED"
        assert by[name]["synthetic_fraction"] < 1.0
        assert by[name]["synthetic_status"] != "PASS"
    assert sc["real_world_acceptance"] == "NOT_COMPUTABLE_BLOCKED"
    assert "SYNTHETIC" in sc["disclaimer"] and "NOT a real-world acceptance" in sc["disclaimer"]


def test_5a_failed_or_missing_synthetic_evidence_never_scores_pass() -> None:
    # Numerical parity failed -> Numerical must drop to 0 and overall total must fall.
    failed_numerical = dict(_ALL_PASS_METRICS, numerical_parity_passed=False)
    sc = build_table_9_1_weighted_scorecard(failed_numerical)
    num = {c["criterion"]: c for c in sc["criteria"]}["Numerical"]
    assert num["synthetic_status"] == "FAIL"
    assert num["weighted_points"] == 0.0
    assert sc["synthetic_infrastructure_readiness_pct"] == 47.5

    # Formula errors present -> also Numerical FAIL.
    with_errors = dict(_ALL_PASS_METRICS, formula_errors=3)
    assert {c["criterion"]: c for c in build_table_9_1_weighted_scorecard(with_errors)["criteria"]}[
        "Numerical"
    ]["weighted_points"] == 0.0

    # Traceability evidence broken (unbound literal) -> Traceability FAIL.
    broken_trace = dict(_ALL_PASS_METRICS, unbound_literals_count=2)
    assert {c["criterion"]: c for c in build_table_9_1_weighted_scorecard(broken_trace)["criteria"]}[
        "Traceability"
    ]["synthetic_status"] == "FAIL"

    # External LLM call on restricted path -> Traceability cannot pass.
    leaked = dict(_ALL_PASS_METRICS, external_llm_calls=1)
    assert {c["criterion"]: c for c in build_table_9_1_weighted_scorecard(leaked)["criteria"]}[
        "Traceability"
    ]["weighted_points"] == 0.0
