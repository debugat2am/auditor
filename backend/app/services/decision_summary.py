"""The four questions a committee member asks first: what is ready, what is held, what changed, who acts next.

Every line restates a stored check, exception or reviewer record. It gives no recommendation.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import CalculatedMetric, ComplianceTest, Deal, ExceptionRecord, ExtractedField, FieldOverride
from app.schemas.export import ExportReviewStatus
from app.services.change_service import changes_since_decision
from app.services.display_labels import field_label, with_unit
from app.services.display_labels import label as code_label
from app.services.gap_reasons import critical_gaps

RATIOS = (
    ("Price to book", ("price_to_book_floor", "price_to_book_cap")),
    ("P/E against peers", ("pe_premium_floor_pct", "pe_premium_cap_pct")),
    ("EV / EBITDA", ("ev_ebitda_floor", "ev_ebitda_cap")),
    ("Growth per year", ("revenue_cagr_pct", "ebitda_cagr_pct", "pat_cagr_pct")),
    ("Anchor concentration", ("anchor_top_five_pct", "anchor_top_ten_pct")),
)
_SHOWN = 4


def _clip(text: str | None, limit: int = 60) -> str:
    text = " ".join((text or "no value").split())
    return text if len(text) <= limit else f"{text[:limit - 1]}…"


def _short(items: list[str], where: str = "", shown: int = _SHOWN) -> str:
    """The first few, how many are left out, and where the rest is printed."""
    rest = len(items) - shown
    return "; ".join(items[:shown]) + (f"; and {rest} more{f' ({where})' if where else ''}" if rest > 0 else "")


def _files(names: list[str], where: str = "") -> str:
    return _short([_clip(n, 40) for n in names], where, shown=2)


def _value(text: str | None, unit: str | None) -> str:
    return with_unit(_clip(text), unit) if text else "no value"


def correction_label(name: str, period: str | None) -> str:
    """The figure and its year, so that corrections to several years do not read as repeated edits to one."""
    if not period or period == "IPO_OFFER":
        return field_label(name)
    return f"{field_label(name)}, {period.replace('_', ' ')}"


def new_files(change: dict) -> list[str]:
    return [d["file_name"] + (f" (replaces {d['replaces']})" if d["replaces"] else "") for d in change["documents"]] if change["since"] else []


def correction_periods(db: Session, deal: Deal) -> dict[str, str]:
    """The year of each corrected field, by field id."""
    corrected = select(FieldOverride.field_id).where(FieldOverride.deal_id == deal.deal_id)
    return {f.field_id: f.period for f in db.execute(select(ExtractedField).where(ExtractedField.field_id.in_(corrected))).scalars()}


def decision_summary(
    db: Session,
    deal: Deal,
    *,
    review: ExportReviewStatus,
    metrics: list[CalculatedMetric],
    tests: list[ComplianceTest],
    exceptions: list[ExceptionRecord],
    overrides: list[FieldOverride],
) -> list[list[str]]:
    """Rows of (question, answer), kept short enough for the first page. What must be done comes before what has changed.

    `overrides` is newest first. `review.reasons` are the blocking conditions.
    """
    # Critical figures without a value stay here after an acknowledgement, because the approval gate still counts them.
    missing, periods = critical_gaps(db, deal), correction_periods(db, deal)
    calculated = {m.metric_code for m in metrics if m.exc_status == "OK"}
    done = [name for name, codes in RATIOS if all(c in calculated for c in codes)]
    part = [name for name, codes in RATIOS if name not in done and any(c in calculated for c in codes)]
    none = [name for name, _codes in RATIOS if name not in done and name not in part]
    passed = [t.rule_id for t in tests if t.status_4state == "PASS"]
    conditional = [t.rule_id for t in tests if t.status_4state == "CONDITIONAL"]
    pre_ic = [t for t in tests if t.lifecycle_stage == "PRE_IC"]
    failed = [t.rule_id for t in tests if t.status_4state == "FAIL"]
    manual = [t.rule_id for t in pre_ic if t.status_4state == "MANUAL_REVIEW"]
    unverified = [t.rule_id for t in tests if t.is_provisional_rule]
    still_open = [e for e in exceptions if e.resolution_status == "OPEN"]
    conflicts = [e for e in still_open if e.category == "CONFLICTING_SOURCE_VALUES"]
    gaps = [e for e in still_open if e.category == "MISSING_PAGES"]

    ready = [f"{len(passed)} of {len(tests)} policy checks pass" + (f": {', '.join(passed)}." if passed else ".")]
    if conditional:
        ready.append(f"Pass with conditions: {', '.join(conditional)}.")
    ready.append(f"Committee ratios calculated: {', '.join(done)}." if done else "No committee ratio is fully calculated.")

    held = []
    for reason in review.reasons:
        for name in review.pending_files:
            reason = reason.replace(name, _clip(name, 40))
        held.append(f"Blocks approval: {reason}")
    if conflicts:
        held.append(f"{len(conflicts)} value(s) differ between sources and are not used until a reviewer chooses.")
    held += [_clip(e.trigger_detail, 220) for e in gaps[:2]]
    if len(gaps) > 2:
        held.append(f"{len(gaps) - 2} more file(s) may have missing pages, listed on workbook sheet 09.")
    if part or none:
        lines = [f"Calculated only in part: {', '.join(part)}."] if part else []
        lines += [f"Not calculated: {', '.join(none)}."] if none else []
        held.append(f"Ratios for information, which do not block approval. {' '.join(lines)} Sections 4, 5 and 7 give the reasons.")

    changed = []
    change = changes_since_decision(db, deal)
    if change["since"]:
        files = new_files(change)
        changed.append(f"{len(files)} new file(s) since the last decision by {change['since']['by']}: {_files(files, 'all are listed from page 2')}.")
        moves: dict[str, list[str]] = {}
        for v in change["verdicts"]:
            moves.setdefault(f"from {code_label(v['before'])} to {code_label(v['after'])}", []).append(v["rule_id"])
        changed += [f"{', '.join(rules)} moved {move}." for move, rules in moves.items()]
    latest: dict[str, FieldOverride] = {}
    for o in overrides:
        latest.setdefault(o.field_id, o)
    if latest:
        corrected = [f"{correction_label(o.field_name, periods.get(o.field_id))}: {_value(o.original_value, o.original_unit)} to "
                     f"{_value(o.revised_value, o.revised_unit)}, by {o.user_id}" for o in latest.values()]
        changed.append(f"Corrected by a reviewer: {_short(corrected, 'all are listed in Section 8')}.")

    act = []
    if review.pending_files:
        act.append(f"Analyst: extract {len(review.pending_files)} pending file(s), then review what changed: "
                   f"{_files(review.pending_files, 'all are listed from page 2')}.")
    if review.scenario_version is None:
        act.append("Analyst: create the bid.")
    if gaps:
        act.append("Analyst: compare the files with possible missing pages with the originals, and upload complete copies.")
    for gap in (g for g in missing if g.waits):
        act.append(f"{gap.action} Until then {len(gap.names)} critical figure(s) are missing: {gap.labels}.")
    if supply := [field_label(n) for g in missing if not g.waits for n in g.names]:
        act.append(f"Reviewer: supply {_short(supply, 'all are listed in Section 8')}, with the source. Section 8 gives the reason for each gap. "
                   "Acknowledging a gap records it and leaves approval blocked.")
    if conflicts:
        act.append(f"Reviewer: choose the right value for {len(conflicts)} conflict(s).")
    if manual:
        act.append(f"Reviewer: settle {', '.join(manual)} by hand.")
    if failed:
        act.append(f"Analyst and reviewer: resolve the breach of {', '.join(failed)}. The bid cannot be approved while a check fails.")
    if unverified:
        act.append(f"Policy owner: confirm the policy clause for {', '.join(unverified)}.")
    approved = review.heading.startswith("APPROVED")
    if review.reasons and not act:
        act.append("Reviewer: settle the held points above.")
    if not review.reasons and not approved and review.scenario_version is not None:
        act.append(f"Reviewer: approve or reject bid v{review.scenario_version}.")
    act.append("Investment Committee: record its decision in Section 10" + (
        "." if approved else ", after a reviewer has approved the bid."))

    return [
        ["Ready", "\n".join(ready)],
        ["Held", "\n".join(held) or "Nothing is held."],
        ["Who acts next", "\n".join(act)],
        ["Changed", "\n".join(changed) or "No reviewer correction, and no new file since a reviewer's decision."],
    ]
