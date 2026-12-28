"""Which bank exposure figures govern a case, and what to do when two files disagree.

Every consumer (rules, metrics, ticket size, note, workbook, reviews) reads the figures from here, so
they cannot use different files. A disputed figure is returned as missing: no caller can use either
version until a reviewer picks a file or replaces one.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Deal, DocumentRecord, ExposureSnapshot
from app.services.case_integrity import evidence_revision
from app.services.financial_engine import concentration_base, exposure_amount

UNDATED, NO_SECTOR = "UNDATED", "UNSPECIFIED"
REPEATED = "_repeated"  # items to which one file gives two values, kept beside the usable inputs of a snapshot
SCOPED_INPUTS = (
    "previous_audited_net_worth_cr", "application_cr", "outstanding_subscriptions_cr", "eligible_float_shares", "tech_led",
    "track_record_years", "subscription_segment", "industry_allotment_cr", "group_allotment_cr",
)
_COLUMNS = ("existing_shares", "existing_exposure_cr", "issuer_limit_cr", "annual_limit_cr", "overall_limit_cr")
# These three feed one figure (the concentration base), so a dispute over one disputes them all.
_CONCENTRATION = frozenset({"existing_exposure_cr", "industry_allotment_cr", "group_allotment_cr"})
NAMES = frozenset({"as_of_date", "sector_group_tag", "subscription_segment", "tech_led"})  # every other item is a number
RULE_INPUTS = {
    "PC-03": {"tech_led", "track_record_years"},
    "PC-04": {"eligible_float_shares"},
    "PC-05": {"existing_shares", "as_of_date"},
    "PC-06": {*_CONCENTRATION, "as_of_date", "sector_group_tag"},
    "PC-08": {"as_of_date", "previous_audited_net_worth_cr", "application_cr", "subscription_segment"},
    "PC-09": {"as_of_date", "application_cr", "subscription_segment"},
    "PC-10": {"as_of_date", "previous_audited_net_worth_cr", "application_cr", "outstanding_subscriptions_cr", "subscription_segment"},
}
LABELS = {
    "as_of_date": "Balances as on (date)", "sector_group_tag": "Sector or group",
    "existing_shares": "Existing shares", "existing_exposure_cr": "Existing exposure (INR Cr)",
    "industry_allotment_cr": "Industry balance (INR Cr)", "group_allotment_cr": "Group balance (INR Cr)",
    "issuer_limit_cr": "Issuer limit (INR Cr)", "annual_limit_cr": "Annual limit (INR Cr)",
    "overall_limit_cr": "Overall limit (INR Cr)", "previous_audited_net_worth_cr": "Audited net worth (INR Cr)",
    "application_cr": "Application (INR Cr)", "outstanding_subscriptions_cr": "Outstanding subscriptions (INR Cr)",
    "subscription_segment": "Subscription segment", "eligible_float_shares": "Eligible float shares",
    "tech_led": "Technology-led", "track_record_years": "Track record (years)",
}


@dataclass
class ExposureView:
    """Same attributes as an ExposureSnapshot row, with disputed figures removed."""

    snapshot_id: str
    as_of_date: str
    sector_group_tag: str
    policy_inputs_json: str
    source_doc_id: str | None
    source_name: str
    existing_shares: str | None = None
    existing_exposure_cr: str | None = None
    issuer_limit_cr: str | None = None
    annual_limit_cr: str | None = None
    overall_limit_cr: str | None = None
    disputed: dict[str, list[dict[str, str | None]]] = field(default_factory=dict)
    chosen_by: str | None = None
    repeated: bool = False  # one of the files contradicts itself, so choosing between files does not settle it
    unfit: dict[str, str] = field(default_factory=dict)  # rule -> why its balances cannot be used as they stand
    undated: str | None = None  # why the date of the balances cannot be used; it applies to every balance

    def dispute_text(self, rule_id: str | None = None) -> str | None:
        keys = [k for k in self.disputed if rule_id is None or k in RULE_INPUTS.get(rule_id, ())]
        if not keys:
            return None
        parts = [f"{LABELS.get(k, k)}: " + " or ".join(f"{o['value']} ({o['file_name']})" for o in self.disputed[k]) for k in keys]
        if self.repeated:
            return f"An exposure file gives more than one value for the same item. {'; '.join(parts)}. Correct the file and upload it as a replacement."
        return f"Exposure files disagree. {'; '.join(parts)}. A reviewer must choose which file governs."

    def doubt_text(self, rule_id: str) -> str | None:
        return self.dispute_text(rule_id) or self.unfit.get(rule_id)


_CLOCK = re.compile(r"(?<=\d)(?:T|\s+)\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?\s*(?:Z|[+-]\d{2}:?\d{2})?$")


def iso_date(text: str | None) -> str | None:
    """The day a text states, when the whole text is one date, with or without a time. A range is not a day."""
    raw = " ".join(_CLOCK.sub("", (text or "").strip()).replace(",", " ").split())
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d %B %Y", "%d %b %Y", "%d-%b-%Y", "%B %d %Y", "%b %d %Y"):
        try:
            return datetime.strptime(raw, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _values(row: ExposureSnapshot) -> dict[str, str]:
    out = {k: getattr(row, k) for k in _COLUMNS} | json.loads(row.policy_inputs_json or "{}")
    if row.sector_group_tag != NO_SECTOR:
        out["sector_group_tag"] = row.sector_group_tag
    out |= {k: " and ".join(values) for k, values in out.pop(REPEATED, {}).items()}
    return {k: str(v).strip() for k, v in out.items() if v is not None and str(v).strip()}


def same_value(a: str, b: str) -> bool:
    for read in (exposure_amount, iso_date):
        x, y = read(a), read(b)
        if x is not None and y is not None:
            return x == y
    return " ".join(a.casefold().split()) == " ".join(b.casefold().split())


def _undated(as_of: str, appraisal: str) -> str | None:
    day, limit = iso_date(as_of), iso_date(appraisal)
    if day is None:
        return "The exposure file does not give a readable date for its balances. Add the date and upload the file as a replacement."
    if limit and day > limit:
        return f"The balances are as on {day}, after the appraisal date {limit}. Upload the balances as on or before that date."
    return None


def _unreadable(values: dict[str, str]) -> dict[str, str]:
    """Items that need a plain number and state something else, such as a percentage or another unit."""
    return {k: v for k, v in values.items() if k in LABELS and k not in NAMES and exposure_amount(v) is None}


def _unfit(undated: str | None, values: dict[str, str], has_sector: bool) -> dict[str, str]:
    """Rules whose balances have no usable date, no sector, or an item that is not a plain number. No figure is used for them."""
    out = {"PC-05": undated, "PC-06": undated} if undated else {}
    unreadable = _unreadable(values)
    for rule, inputs in RULE_INPUTS.items():
        if named := [f'{LABELS[k]} is given as "{unreadable[k]}"' for k in LABELS if k in unreadable and k in inputs]:
            out.setdefault(rule, f"{'; '.join(named)}. A plain number is needed, without a percent sign or another unit, and 0 if there is none. "
                                 "Correct the file and upload it as a replacement.")
    if not has_sector:
        out.setdefault("PC-06", "The exposure file does not name the sector or group of its balances. Add it and upload the file as a replacement.")
    return out


def _selected_doc(db: Session, deal: Deal) -> dict[str, Any]:
    choice = json.loads(deal.exposure_source_json or "{}")
    return choice if choice.get("evidence_revision") == evidence_revision(db, deal.deal_id) else {}


def governing_exposure(db: Session, deal: Deal) -> ExposureView | None:
    """The latest exposure figures. A file without a readable date always competes with the latest one."""
    rows = db.execute(
        select(ExposureSnapshot).where(ExposureSnapshot.deal_id == deal.deal_id).order_by(ExposureSnapshot.source_doc_id, ExposureSnapshot.snapshot_id)
    ).scalars().all()
    if not rows:
        return None
    dates = {r.snapshot_id: iso_date(r.as_of_date) for r in rows}
    latest = max((d for d in dates.values() if d), default=None)
    rows = [r for r in rows if dates[r.snapshot_id] in {latest, None}]
    names = dict(db.execute(select(DocumentRecord.doc_id, DocumentRecord.file_name).where(DocumentRecord.deal_id == deal.deal_id)).all())
    choice = _selected_doc(db, deal)
    chosen = [r for r in rows if r.source_doc_id and r.source_doc_id == choice.get("doc_id")]
    rows = chosen or rows

    values = {r.snapshot_id: _values(r) for r in rows}
    keys = {k for v in values.values() for k in v}

    def differs(items: list[Any], same) -> bool:
        return any(not same(items[0], other) for other in items[1:])

    disputed = {k for k in keys if differs([v[k] for v in values.values() if k in v], same_value)}
    repeated = {k for r in rows for k in json.loads(r.policy_inputs_json or "{}").get(REPEATED, {})}
    disputed |= repeated
    bases = [b for b in (concentration_base(r) for r in rows) if b is not None]
    if disputed & (_CONCENTRATION | {"sector_group_tag"}) or (bases and differs(bases, lambda a, b: a == b)):
        disputed |= _CONCENTRATION & keys

    main = max(rows, key=lambda r: (dates[r.snapshot_id] is not None, len(values[r.snapshot_id])))  # ties keep the stable order above
    keep = {k: v for k, v in values[main.snapshot_id].items() if k not in disputed}
    tags = sorted({r.sector_group_tag for r in rows})
    used = rows if disputed else [main]
    as_of = (dates[main.snapshot_id] or UNDATED) if not disputed or None not in {dates[r.snapshot_id] for r in rows} else UNDATED
    undated = _undated(as_of, deal.appraisal_as_of_date)
    unfit = _unfit(undated, keep, "sector_group_tag" in values[main.snapshot_id])
    # Balances that cannot be used are returned as missing, so no caller can calculate with them.
    blocked = set(_unreadable(keep)) | (RULE_INPUTS["PC-05"] if undated else set()) | (_CONCENTRATION if "PC-06" in unfit else set())
    keep = {k: v for k, v in keep.items() if k not in blocked}
    options = {
        k: [{"doc_id": r.source_doc_id, "file_name": names.get(r.source_doc_id, "Source not recorded"),
             "value": values[r.snapshot_id].get(k) or (dates[r.snapshot_id] if k == "as_of_date" else None) or "not stated"} for r in rows]
        for k in LABELS if k in disputed
    }
    # A figure withheld only because it belongs to a disputed one is not itself named as contradictory.
    stated = {k: o for k, o in options.items() if k in repeated or differs([x["value"] for x in o], same_value)} or options
    return ExposureView(
        snapshot_id=" / ".join(r.snapshot_id for r in used),
        as_of_date=as_of,
        sector_group_tag=" / ".join(tags) if disputed else main.sector_group_tag,
        policy_inputs_json=json.dumps({k: v for k, v in keep.items() if k in SCOPED_INPUTS}),
        source_doc_id=main.source_doc_id if not disputed else None,
        source_name=" / ".join(names.get(r.source_doc_id, "Source not recorded") for r in used),
        disputed=stated,
        repeated=bool(repeated),
        unfit=unfit,
        undated=undated,
        chosen_by=choice.get("reviewer") if chosen else None,
        **{k: keep.get(k) for k in _COLUMNS},
    )
