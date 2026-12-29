"""Committee ratios the bank asks for, held with a stated reason whenever an input is missing or unsuitable.

One block of rows drives every output. The engine stores the rows that carry a metric, the workbook writes the same
rows with live formulas, and the parity check compares the two. The Decimal result and the Excel formula are written
separately on purpose: neither is generated from the other.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from decimal import Decimal, localcontext
from typing import Any

from app.config import settings
from app.services.config_loader import get_field_catalog
from app.services.financial_engine import (
    EffectiveValue,
    ONE_CRORE,
    _pick_latest_fy_series,
    other_series_note,
    _pick_single,
    _print_tolerance_ok,
    fiscal_window,
    format_decimal_display,
)

VALUATION_SHEET = "02_Valuation_&_Peers"
FINANCIALS_SHEET = "03_Restated_Financials"
ANCHOR_SHEET = "06_Anchor_&_Exposure"
_ABSENT = {"MISSING_CRITICAL", "MISSING_NON_CRITICAL", "DERIVED"}


@dataclass(slots=True)
class Checked:
    """An input after its suitability checks. `reason` is None only when it may be used."""

    value: EffectiveValue | None
    status: str = "OK"
    reason: str | None = None
    basis: str = ""
    detail: str = ""  # what a cross-check found, for the reader
    number: Decimal | None = None  # an intermediate result, which has no source row of its own

    @property
    def dec(self) -> Decimal | None:
        if self.number is not None:
            return self.number if self.reason is None else None
        return self.value.dec_val if self.reason is None and self.value else None

    @property
    def check(self) -> str:
        return self.reason or "OK"


@dataclass(slots=True)
class Row:
    """One workbook row. `{key}` in a formula is the value cell of that row; `{key!}` is its check cell. A note may be a formula."""

    key: str
    label: str
    unit: str = ""
    value: Any = None
    formula: str | None = None
    source: str = ""
    check: str = ""
    note: str = ""
    header: bool = False
    metric: dict[str, Any] | None = field(default=None)


def _shown(checked: Checked) -> float | None:
    """The figure as read, even when it is held. The formula looks at the check cell, never at the number alone."""
    ev = checked.value
    return float(ev.dec_val) if ev is not None and ev.is_usable_numeric else None


def _guarded(keys: list[str], body: str) -> str:
    """A live formula that repeats the first failed check of the rows it uses, then calculates."""
    checks = "".join(f'IF({{{k}!}}<>"OK","N/A - "&{{{k}!}},' for k in keys)
    return f"={checks}{body}{')' * len(keys)}"


def _held(checked: list[Checked]) -> Checked | None:
    return next((c for c in checked if c.reason is not None), None)


def _metric(code: str, formula: str, unit: str, period: str, inputs: dict[str, Checked], compute, variant: str,
            lineage: dict[str, Any] | None = None) -> dict[str, Any]:
    """Compute only when every input passed its checks. Otherwise keep the first reason."""
    stop = _held(list(inputs.values()))
    result = None
    if stop is None:
        with localcontext() as ctx:
            ctx.prec = settings.DECIMAL_PRECISION
            result = compute(*(c.dec for c in inputs.values()))
    return {
        "metric_code": code, "scenario_id": None, "formula": formula, "formula_variant": variant,
        "input_lineage": {**{k: c.value.lineage_dict() for k, c in inputs.items() if c.value is not None}, **(lineage or {})},
        "unrounded_dec_str": None if result is None else str(result),
        "rounded_display_str": f"N/A — {stop.reason}" if stop else format_decimal_display(result, unit),
        "unit": unit, "period": period, "stub_flag": False, "excel_cell": None,
        "exc_status": stop.status if stop else "OK",
    }


def _expected_units(name: str) -> set[str]:
    unit = next((s.unit for s in get_field_catalog() if s.name == name), None)
    return {"INR_CRORE", unit} if unit == "INR_MILLION_OR_CRORE" else {unit}


def _positive(ev: EffectiveValue | None, label: str) -> Checked:
    """The checks every input shares: found, settled, cited, one number, in the right unit, above zero.

    A reviewer's correction carries its own reason and source, so it needs no page quote.
    """
    if ev is None or ev.val_status in _ABSENT:
        return Checked(ev, "MISSING_INPUT", f"{label} not found")
    if ev.val_status == "CONFLICTING":
        return Checked(ev, "BLOCKED_CONFLICT", f"{label}: sources disagree, reviewer decision needed")
    if ev.is_held and ev.dec_val is not None:
        return Checked(ev, "PROVISIONAL_INPUT", f"{label} was found but is not confirmed, reviewer to confirm")
    if not ev.is_usable_numeric or ev.parsed_from_text and len(re.findall(r"\d[\d,]*(?:\.\d+)?", ev.value_text or "")) != 1:
        return Checked(ev, "UNPARSEABLE_INPUT", f"{label} is not one clear number")
    if ev.val_status == "NEEDS_REVIEW":
        return Checked(ev, "PROVISIONAL_INPUT", f"{label} is a low-confidence reading, reviewer to confirm")
    if not ev.is_overridden and not ev.cited:
        return Checked(ev, "UNCITED_INPUT", f"{label} has no recorded source page and quote")
    if ev.unit not in _expected_units(ev.field_name):
        return Checked(ev, "UNIT_MISMATCH", f"{label} is recorded in {ev.unit}, which is not the unit of this figure")
    if ev.dec_val <= 0:
        return Checked(ev, "UNSUPPORTED_NON_POSITIVE_BASE", f"{label} is zero or negative")
    return Checked(ev)


def _not_negative(ev: EffectiveValue | None, label: str) -> Checked:
    """A balance may be nil, but only when the filing says so. A missing balance is never read as nil."""
    checked = _positive(ev, label)
    if checked.status == "UNSUPPORTED_NON_POSITIVE_BASE":
        return Checked(ev) if ev.dec_val == 0 else Checked(ev, checked.status, f"{label} is negative")
    return checked


def _year(period: str) -> int | None:
    m = re.fullmatch(r"FY(\d{2}|\d{4})", period.upper())
    return int(m[1]) + (2000 if len(m[1]) == 2 else 0) if m else None


def _annual(by_name: dict[str, list[EffectiveValue]], name: str, period: str) -> EffectiveValue | None:
    """The figure of one full year. Two different figures for that year on one basis are a conflict, not a choice."""
    chosen = next((v for v in _pick_latest_fy_series(by_name, name) if _year(v.period) == _year(period)), None)
    if chosen is None:
        return None
    rivals = {v.dec_val for v in by_name.get(name, []) if v.val_status not in _ABSENT and v.acct_basis == chosen.acct_basis
              and _year(v.period) == _year(period)}
    return replace(chosen, val_status="CONFLICTING") if len(rivals) > 1 else chosen


def _price(by_name: dict[str, list[EffectiveValue]], end: str) -> Checked:
    """The floor or cap price. A band printed upside down settles neither."""
    floor, cap = (_positive(_pick_single(by_name, f"price_band_{e}"), f"{e.title()} price") for e in ("floor", "cap"))
    own = floor if end == "floor" else cap
    if floor.dec is not None and cap.dec is not None and floor.dec > cap.dec:
        return Checked(own.value, "INCONSISTENT_BAND", "the floor price is above the cap price")
    return own


def _statement_basis(by_name: dict[str, list[EffectiveValue]], period: str) -> str | None:
    """The accounting basis the case uses for this year, or None when no page states it."""
    for name in ("net_worth", "pat", "revenue_from_operations"):
        ev = _annual(by_name, name, period)
        if ev and ev.acct_basis in {"CONSOLIDATED", "STANDALONE"}:
            return ev.acct_basis
    return None


def book_value_per_share(by_name: dict[str, list[EffectiveValue]]) -> Checked:
    """Printed NAV per share for the latest full year, if it can be compared with today's offer price."""
    latest = fiscal_window(by_name)[-1]
    if not re.fullmatch(r"FY\d{2,4}", latest):
        return Checked(None, "MISSING_INPUT", "no annual statement confirms the latest full year")
    ev = _annual(by_name, "nav_per_share", latest)
    if ev is None:
        others = [v for v in by_name.get("nav_per_share", []) if v.val_status not in _ABSENT]
        if not others:
            return Checked(None, "MISSING_INPUT", f"NAV per share for {latest} not found")
        found = ", ".join(sorted({"no stated year" if v.period == "IPO_OFFER" else v.period for v in others}))
        return Checked(None, "NON_COMPARABLE_PERIOD", f"NAV per share for {latest} not found (found: {found})")
    checked = _positive(ev, f"NAV per share for {latest}")
    if checked.reason:
        return checked
    statements = _statement_basis(by_name, latest)
    if statements and ev.acct_basis != "NOT_APPLICABLE" and ev.acct_basis != statements:
        return Checked(ev, "NON_COMPARABLE_BASIS", f"NAV per share is {ev.acct_basis.lower()} but the statements are {statements.lower()}")
    worked_out, gap, against = _worked_out_book_value(by_name, latest, ev.acct_basis)
    if against and not ev.is_overridden:
        return Checked(ev, against, f"NAV per share for {latest} cannot be relied on: {gap}")
    if against == "UNRECONCILED_INPUT":
        checked.basis = "REVIEWER_NAV_DIFFERS"
        checked.detail = f"Set by a reviewer, but {gap}. The reviewer's reason is in the override ledger, Section 8 of the note"
        return checked
    if worked_out is None:
        checked.basis = "REVIEWER_CONFIRMED_NAV" if ev.is_overridden else "PRINTED_NAV_NOT_CROSS_CHECKED"
        checked.detail = f"{'Set by a reviewer' if ev.is_overridden else 'Printed figure'}, not cross-checked: {gap}"
        return checked
    shown = format_decimal_display(worked_out, "INR")
    if _print_tolerance_ok(ev.value_text, ev.dec_val, worked_out):
        checked.basis = "REVIEWER_CONFIRMED_NAV" if ev.is_overridden else "PRINTED_NAV_RECONCILED"
        checked.detail = f"{'Set by a reviewer. ' if ev.is_overridden else ''}Agrees with net worth divided by shares"
    elif ev.is_overridden:
        # The reviewer has taken the decision and given a reason. The difference stays in front of the committee.
        checked.basis = "REVIEWER_NAV_DIFFERS"
        checked.detail = (f"Set by a reviewer, but net worth divided by shares gives INR {shown}. "
                          "The reviewer's reason is in the override ledger, Section 8 of the note")
    else:
        # A bonus issue, split or placement after the year end is one possible cause. The figures alone do not show which.
        return Checked(ev, "UNRECONCILED_INPUT", f"NAV per share for {latest} does not agree with net worth divided by shares (INR {shown})")
    return checked


def _worked_out_book_value(by_name: dict[str, list[EffectiveValue]], year: str, basis: str) -> tuple[Decimal | None, str, str]:
    """Net worth divided by shares for one year, or why it cannot be worked out. It does not matter which reader found the NAV.

    The last item is the status to hold the NAV with when the net worth speaks against it. That is different from having
    nothing to check with: a positive NAV cannot stand beside a net worth that is nil or negative, nor beside a net worth or
    year-end share count that is itself in dispute.
    """
    worth = _positive(_annual(by_name, "net_worth", year), f"net worth for {year}")
    if worth.value is not None and {basis, worth.value.acct_basis} == {"CONSOLIDATED", "STANDALONE"}:
        return None, f"net worth for {year} is on another basis", ""
    # Without any year-end count, the count before the offer is the nearest printed one. It is only a stand-in, so a dispute
    # about it holds nothing. A dispute about the year-end count does: the NAV may be stated on either count.
    at_year_end = any(v.val_status not in _ABSENT for v in by_name.get("period_end_shares", []))
    shares = _positive(_annual(by_name, "period_end_shares", year), f"share count at the end of {year}") if at_year_end else _positive(
        _pick_single(by_name, "pre_post_issue_share_count"), "share count before the offer")
    if at_year_end and shares.status == "BLOCKED_CONFLICT":
        return None, shares.reason, "BLOCKED_CONFLICT"
    if worth.reason:
        return None, worth.reason, {"UNSUPPORTED_NON_POSITIVE_BASE": "UNRECONCILED_INPUT", "BLOCKED_CONFLICT": "BLOCKED_CONFLICT"}.get(worth.status, "")
    if shares.reason:
        return None, shares.reason, ""
    with localcontext() as ctx:
        ctx.prec = settings.DECIMAL_PRECISION
        return worth.dec * ONE_CRORE / shares.dec, "", ""


def price_to_book_rows(by_name: dict[str, list[EffectiveValue]]) -> list[Row]:
    nav = book_value_per_share(by_name)
    latest = fiscal_window(by_name)[-1]
    year = latest if re.fullmatch(r"FY\d{2,4}", latest) else "latest year"
    rows = [
        Row("pb_head", "Price to book", header=True),
        Row("nav", f"NAV per share ({year})", "INR", _shown(nav),
            source=nav.value.source_desc if nav.value else "[DATA UNAVAILABLE]", check=nav.check,
            note=nav.detail),
    ]
    for end in ("floor", "cap"):
        price = _price(by_name, end)
        formula = _guarded([end, "nav"], f'IF(COUNT({{{end}}},{{nav}})<2,"N/A - Missing price or NAV",'
                                         f'IF(MIN({{{end}}},{{nav}})<=0,"N/A - Price or NAV not positive",{{{end}}}/{{nav}}))')
        rows.append(Row(
            f"pb_{end}", f"Price to book at {end}", "RATIO", formula=formula, source=f"Offer price ({end}) / NAV per share",
            check="CALCULATED", note="Before offer proceeds",
            metric=_metric(f"price_to_book_{end}", f"price_band_{end} / nav_per_share ({year})", "RATIO", latest,
                           {f"price_band_{end}": price, "nav_per_share": nav}, lambda p, n: p / n,
                           nav.basis or "LATEST_FULL_YEAR_NAV"),
        ))
    return rows


# ---------------------------------------------------------------- peer median P/E, and the offer against it


@dataclass(slots=True)
class PeerPE:
    name: str
    period: str
    checked: Checked


def peer_list(by_name: dict[str, list[EffectiveValue]]) -> list[EffectiveValue]:
    """Named peers in the order the workbook lists them from row 20."""
    return [v for v in by_name.get("peer_company_names", []) if v.period.startswith("PEER_")]


def _plain_name(text: str | None) -> str:
    return re.sub(r"\b(?:limited|ltd|private|pvt)\b|[^a-z0-9]", "", (text or "").lower())


def peer_pe_values(by_name: dict[str, list[EffectiveValue]]) -> list[PeerPE]:
    """Each peer with its printed P/E, or the reason it is left out of the median."""
    issuer = _pick_single(by_name, "issuer_legal_name")
    own = _plain_name(issuer.value_text) if issuer and issuer.is_usable_text else None
    prices = {v.period: v for v in by_name.get("peer_pe_ratio", [])}
    seen: dict[str, Decimal] = {}
    out = []
    for peer in peer_list(by_name):
        ev = prices.get(peer.period)
        checked = _positive(ev, "P/E")
        if checked.status == "MISSING_INPUT":
            checked.reason = "no P/E read from the filing"
        elif checked.status == "UNSUPPORTED_NON_POSITIVE_BASE":
            checked.reason = "P/E is zero or negative"
        if peer.val_status in {"CONFLICTING", "NEEDS_REVIEW"} or not peer.is_usable_text:
            # Whose multiple this is stays open, so it cannot be ranked, matched with the issuer or left out quietly.
            checked = Checked(ev, "BLOCKED_CONFLICT" if peer.val_status == "CONFLICTING" else "PROVISIONAL_INPUT",
                              "the company's name is not settled, reviewer to confirm")
        name = _plain_name(peer.value_text) if checked.status not in {"BLOCKED_CONFLICT", "PROVISIONAL_INPUT"} else ""
        if own and name == own:
            checked = Checked(ev, "EXCLUDED", "this is the issuer")
        elif name and checked.reason is None:
            if name in seen:
                same = seen[name] == ev.dec_val
                checked = Checked(ev, "EXCLUDED" if same else "BLOCKED_CONFLICT", "listed twice" if same else "listed twice with different P/Es")
            seen.setdefault(name, ev.dec_val)
        out.append(PeerPE(peer.value_text or peer.period, peer.period, checked))
    return out


def _median(values: list[Decimal]) -> Decimal:
    ordered, mid = sorted(values), len(values) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


_LEFT_OUT = {"MISSING_INPUT", "UNSUPPORTED_NON_POSITIVE_BASE", "EXCLUDED"}


def peer_set(by_name: dict[str, list[EffectiveValue]]) -> tuple[list[PeerPE], Checked]:
    """The peers, and their median when the set can be used. An unresolved P/E stops it: leaving that peer out would move the answer."""
    peers = peer_pe_values(by_name)
    if not peers:
        return peers, Checked(None, "MISSING_INPUT", "no peer company identified")
    if clash := next((p for p in peers if p.checked.reason and p.checked.status not in _LEFT_OUT), None):
        return peers, Checked(None, clash.checked.status, f"{clash.name}: {clash.checked.reason}")
    used = [p.checked.dec for p in peers if p.checked.reason is None]
    if not used:
        return peers, Checked(None, "MISSING_INPUT", "no peer has a positive P/E")
    with localcontext() as ctx:
        ctx.prec = settings.DECIMAL_PRECISION
        return peers, Checked(None, number=_median(used), basis=f"MEDIAN_OF_{len(used)}_POSITIVE_PE" if len(used) > 1 else "SINGLE_PEER")


def peer_summary(by_name: dict[str, list[EffectiveValue]]) -> str:
    """Who is in the median and who is not, for the note."""
    peers, _ = peer_set(by_name)
    if not peers:
        return ""
    used = [p.name for p in peers if p.checked.reason is None]
    left = [f"{p.name} ({p.checked.reason})" for p in peers if p.checked.reason is not None]
    text = f"Peers used: {', '.join(used) or 'none'}. Peers left out: {', '.join(left) or 'none'}. The peers' accounting years are not compared with the issuer's."
    return text + (" One peer is a single observation, not a peer average." if len(used) == 1 else "")


def issuer_eps_on_peer_basis(by_name: dict[str, list[EffectiveValue]]) -> Checked:
    """Issuer EPS for the latest full year on the basis, basic or diluted, that the peer P/Es use."""
    stated = _pick_single(by_name, "peer_pe_basis")
    if stated is not None and stated.val_status == "CONFLICTING":
        return Checked(stated, "BLOCKED_CONFLICT", "sources disagree on the EPS basis of the peer P/Es")
    if stated is not None and stated.val_status == "NEEDS_REVIEW":
        return Checked(stated, "PROVISIONAL_INPUT", f"a note suggests that the peer P/Es use {(stated.value_text or '').lower()} EPS ({stated.source_desc}), but this is not settled, reviewer to confirm")
    if stated is not None and stated.is_usable_text and not stated.is_overridden and not stated.cited:
        return Checked(stated, "UNCITED_INPUT", "the EPS basis of the peer P/Es has no recorded source page and quote, reviewer to confirm")
    # Only the plain choice counts. "Not basic" or "basic or diluted" is not an answer.
    choice = re.fullmatch(r"\s*(basic|diluted)(?:\s+eps)?\s*", (stated.value_text or "").lower()) if stated and stated.is_usable_text else None
    if choice is None:
        return Checked(None, "UNCONFIRMED_BASIS", "no sentence was read that says whether the peer P/Es use basic or diluted EPS, reviewer to confirm")
    basis, latest = choice[1], fiscal_window(by_name)[-1]
    ev = _annual(by_name, "eps_basic_or_diluted" if basis == "basic" else "diluted_eps", latest)
    if ev is None:
        return Checked(None, "MISSING_INPUT", f"issuer {basis} EPS for the latest full year not found")
    checked = _positive(ev, f"Issuer {basis} EPS for {latest}")
    if checked.reason is None and basis == "basic" and not ev.is_overridden and "basic" not in ev.quote.lower():
        return Checked(ev, "UNCONFIRMED_BASIS", "the source line does not say that the issuer EPS is basic")
    checked.basis = f"{basis.upper()}_EPS_BOTH_SIDES"
    return checked


def peer_rows(by_name: dict[str, list[EffectiveValue]]) -> list[Row]:
    peers, median = peer_set(by_name)
    eps = issuer_eps_on_peer_basis(by_name)
    latest = fiscal_window(by_name)[-1]
    stated = _pick_single(by_name, "peer_pe_basis")
    stated_basis = {"peer_pe_basis": stated.lineage_dict()} if stated is not None and stated.val_status not in _ABSENT else {}
    rows = [Row("peer_head", "Peer median P/E", header=True)]
    for i, peer in enumerate(peers):
        rows.append(Row(f"peer{i}", peer.name, "RATIO", formula=f'=IF({{peer{i}!}}="OK",C{20 + i},"Left out")',
                        source=peer.checked.value.source_desc if peer.checked.value else "[DATA UNAVAILABLE]", check=peer.checked.check))
    span = f"{{peer0}}:{{peer{len(peers) - 1}}}" if peers else ""
    rows.append(Row("peers", "Peers used in the median", "COUNT", formula=f"=COUNT({span})" if peers else None, value=None if peers else 0,
                    source="Positive printed P/Es only", check=median.check))
    rows.append(Row(
        "median", "Peer median P/E", "RATIO",
        formula=(f'=IF({{peers!}}<>"OK","N/A - "&{{peers!}},IF({{peers}}=0,"N/A - No usable peer P/E",MEDIAN({span})))' if peers
                 else '=IF({peers!}<>"OK","N/A - "&{peers!},"N/A - No peer")'),
        source="Median of the peers marked OK", check="CALCULATED", note="No outlier is removed",
        metric=_metric("peer_median_pe", "median(positive printed peer P/E)", "RATIO", "IPO_OFFER", {"median": median}, lambda x: x,
                       median.basis or "MEDIAN_OF_POSITIVE_PE",
                       {p.period: {**p.checked.value.lineage_dict(), "company": p.name, "used": p.checked.reason is None,
                                   "left_out_because": p.checked.reason} for p in peers if p.checked.value is not None}),
    ))
    rows.append(Row("eps", "Issuer EPS on the peer basis", "INR", _shown(eps),
                    source=eps.value.source_desc if eps.value else "[DATA UNAVAILABLE]", check=eps.check,
                    note=eps.basis.replace("_", " ").lower()))
    for end in ("floor", "cap"):
        price = _price(by_name, end)
        rows.append(Row(
            f"prem_{end}", f"P/E premium (+) or discount (-) to peer median at {end}", "PERCENT",
            formula=_guarded(["peers", "eps", end], f'IF(COUNT({{median}},{{eps}},{{{end}}})<3,"N/A - Missing price, EPS or median",'
                                                    f'IF(MIN({{median}},{{eps}},{{{end}}})<=0,"N/A - Price, EPS or median not positive",({{{end}}}/{{eps}}/{{median}}-1)*100))'),
            source=f"Offer price ({end}) / EPS, against the median", check="CALCULATED",
            metric=_metric(f"pe_premium_{end}_pct", f"((price_band_{end} / issuer EPS) / peer median P/E - 1) * 100", "PERCENT", latest,
                           {"peer_median_pe": median, "issuer_eps": eps, f"price_band_{end}": price},
                           lambda m, e, p: (p / e / m - 1) * 100, eps.basis or "SAME_EPS_BASIS_REQUIRED",
                           {**{p.period: p.checked.value.lineage_dict() for p in peers if p.checked.reason is None}, **stated_basis}),
        ))
    return rows


# ---------------------------------------------------------------- enterprise value

FINANCIALS = f"'{FINANCIALS_SHEET}'!"


def _one_basis(items: list[Checked]) -> str | None:
    """The accounting bases stated by these figures, if they state more than one."""
    bases = sorted({c.value.acct_basis.lower() for c in items if c.value is not None and c.value.acct_basis != "NOT_APPLICABLE"})
    return " and ".join(bases) if len(bases) > 1 else None


def _comparable(items: list[tuple[str, Checked]]) -> str | None:
    """Why these balances cannot be combined, or None. An unknown basis counts against them until a page or a reviewer states it.

    A reviewer's corrected amount says nothing about its basis, so it is treated like any other figure.
    """
    if mixed := _one_basis([c for _label, c in items]):
        return f"{', '.join(label for label, _c in items)} mix {mixed} figures"
    unknown = [label for label, c in items if c.value is not None and c.value.acct_basis == "NOT_APPLICABLE"]
    if unknown:
        return f"the source does not say whether {' and '.join(unknown)} {'is' if len(unknown) == 1 else 'are'} standalone or consolidated, reviewer to state it"
    return None


def ev_inputs(by_name: dict[str, list[EffectiveValue]]) -> tuple[Checked, Checked, Checked]:
    """Debt, cash and EBITDA for the latest full year, on one basis. A part year is never used."""
    latest = fiscal_window(by_name)[-1]
    if not re.fullmatch(r"FY\d{2,4}", latest):
        gap = "no annual statement confirms the latest full year"
        return tuple(Checked(None, "MISSING_INPUT", gap) for _ in range(3))  # type: ignore[return-value]
    debt = _not_negative(_annual(by_name, "total_debt", latest), f"Total debt for {latest}")
    cash = _not_negative(_annual(by_name, "cash_and_equivalents", latest), f"Cash for {latest}")
    ebitda = _positive(_annual(by_name, "ebitda", latest), f"EBITDA for {latest}")
    if debt.reason is None and cash.reason is None and (problem := _comparable([("debt", debt), ("cash", cash)])):
        cash = Checked(cash.value, "NON_COMPARABLE_BASIS", problem)
    if ebitda.reason is None and (problem := _comparable([("EBITDA", ebitda), ("debt", debt), ("cash", cash)])):
        ebitda = Checked(ebitda.value, "NON_COMPARABLE_BASIS", problem)
    return debt, cash, ebitda


def ev_note(by_name: dict[str, list[EffectiveValue]]) -> str:
    latest = fiscal_window(by_name)[-1]
    return (f"Enterprise value is the post-issue market cap plus total debt less cash and cash equivalents. Debt, cash and EBITDA are for the "
            f"full year {latest}, before the offer, while the market cap counts the new shares. No adjustment is made for offer proceeds, "
            f"minority interest or other bank balances.")


def ev_rows(by_name: dict[str, list[EffectiveValue]]) -> list[Row]:
    debt, cash, ebitda = ev_inputs(by_name)
    shares = _positive(_pick_single(by_name, "post_issue_total_shares"), "Post-issue share count")
    latest = fiscal_window(by_name)[-1]

    def given(key: str, label: str, item: Checked, link: str | None) -> Row:
        return Row(key, f"{label} ({latest})", "INR_CRORE", None if link else _shown(item),
                   formula=f'=IF(ISNUMBER({link}),{link},"N/A - Not found")' if link else None,
                   source=item.value.source_desc if item.value else "[DATA UNAVAILABLE]", check=item.check)

    rows = [
        Row("ev_head", "Enterprise value", header=True),
        given("debt", "Total debt", debt, FINANCIALS + "E11"),
        given("cash", "Cash and cash equivalents", cash, None),
        given("ebitda", "EBITDA", ebitda, FINANCIALS + "E8"),
    ]
    totals = {}
    for end, cell in (("floor", "C10"), ("cap", "C11")):
        price = _price(by_name, end)
        inputs = {"post_issue_total_shares": shares, f"price_band_{end}": price, "total_debt": debt, "cash_and_equivalents": cash}
        metric = _metric(f"enterprise_value_{end}_cr", f"post-issue market cap at {end} + total_debt - cash_and_equivalents", "INR_CRORE", latest,
                         inputs, lambda s, p, d, c: s * p / 10**7 + d - c, "POST_ISSUE_CAP_AND_PRE_OFFER_BALANCES")
        totals[end] = (metric, inputs)
        rows.append(Row(
            f"ev_{end}", f"Enterprise value at {end}", "INR_CRORE",
            formula=_guarded(["shares", end, "debt", "cash"],
                             f'IF(COUNT({cell},{{debt}},{{cash}})<3,"N/A - Missing market cap, debt or cash",{cell}+{{debt}}-{{cash}})'),
            source="Post-issue market cap + debt - cash", check="CALCULATED", note="No adjustment for offer proceeds", metric=metric))
    for end in ("floor", "cap"):
        total, inputs = totals[end]
        if total["unrounded_dec_str"] is None:
            ev = Checked(None, total["exc_status"], total["rounded_display_str"].removeprefix("N/A — "))
        elif Decimal(total["unrounded_dec_str"]) <= 0:
            ev = Checked(None, "UNSUPPORTED_NON_POSITIVE_BASE", "enterprise value is zero or negative")
        else:
            ev = Checked(None, number=Decimal(total["unrounded_dec_str"]))
        rows.append(Row(
            f"evx_{end}", f"EV / EBITDA at {end}", "RATIO",
            formula=_guarded(["shares", end, "debt", "cash", "ebitda"],
                             f'IF(COUNT({{ev_{end}}},{{ebitda}})<2,"N/A - Missing EV or EBITDA",'
                             f'IF(MIN({{ev_{end}}},{{ebitda}})<=0,"N/A - EV or EBITDA not positive",{{ev_{end}}}/{{ebitda}}))'),
            source=f"Enterprise value at {end} / EBITDA", check="CALCULATED", note="Full year, never a part year",
            metric=_metric(f"ev_ebitda_{end}", f"enterprise value at {end} / ebitda ({latest})", "RATIO", latest, {"enterprise_value": ev, "ebitda": ebitda},
                           lambda e, x: e / x, "POST_ISSUE_CAP_AND_PRE_OFFER_BALANCES",
                           {k: c.value.lineage_dict() for k, c in inputs.items() if c.value is not None})))
    return rows


# ---------------------------------------------------------------- multi-year growth

GROWTH = (("revenue", "Revenue", "revenue_from_operations", 7), ("ebitda", "EBITDA", "ebitda", 8), ("pat", "PAT", "pat", 9))


def growth_years(by_name: dict[str, list[EffectiveValue]], name: str, label: str) -> dict[str, Checked]:
    """The three latest full years of one line. All three must be read, positive and on one stated basis."""
    years = fiscal_window(by_name)
    if not all(re.fullmatch(r"FY\d{2,4}", y) for y in years):
        return {years[-1]: Checked(None, "MISSING_INPUT", "no annual statement was read")}
    out = {year: _positive(_annual(by_name, name, year), f"{label} for {year}") for year in years}
    for item in out.values():
        if item.status == "UNSUPPORTED_NON_POSITIVE_BASE":
            item.reason = f"{item.reason}, so a growth rate has no meaning"
    note = other_series_note(by_name, name, years)
    if stop := _held(list(out.values())):
        if note:
            stop.reason = f"{stop.reason}; {note}"
        return out
    last = out[years[-1]]
    if any(c.value.other_series for c in out.values()):
        last = Checked(last.value, "NON_COMPARABLE_BASIS", note)
    elif mixed := _one_basis(list(out.values())):
        last = Checked(last.value, "NON_COMPARABLE_BASIS", f"the years mix {mixed} figures" + (f"; {note}" if note else ""))
    elif unknown := [year for year, c in out.items() if c.value.acct_basis == "NOT_APPLICABLE"]:
        last = Checked(last.value, "NON_COMPARABLE_BASIS",
                       f"the source pages do not say whether {', '.join(unknown)} is standalone or consolidated, reviewer to state it")
    return {**out, years[-1]: last}


def growth_rows(by_name: dict[str, list[EffectiveValue]]) -> list[Row]:
    years = fiscal_window(by_name)
    span = f"{years[0]} to {years[-1]}"
    rows = [Row("growth_head", "Compound annual growth, three full years", header=True)]
    for key, label, name, at in GROWTH:
        inputs = growth_years(by_name, name, label)
        stop = _held(list(inputs.values()))
        rows.append(Row(
            key, f"{label} growth per year, {span}", "PERCENT",
            formula=(f'=IF({{{key}!}}<>"OK","N/A - "&{{{key}!}},IF(COUNT(C{at}:E{at})<3,"N/A - A year is missing",'
                     f'IF(MIN(C{at}:E{at})<=0,"N/A - A year is zero or negative",((E{at}/C{at})^(1/2)-1)*100)))'),
            source=f"(Latest year / first year) ^ (1/2) - 1, row {at}", check=stop.reason if stop else "OK",
            note="Part years are never used",
            metric=_metric(f"{key}_cagr_pct", f"(({name} {years[-1]} / {years[0]}) ^ (1/2) - 1) * 100", "PERCENT", f"{years[0]}_TO_{years[-1]}",
                           inputs, lambda first, _middle, last: ((last / first).sqrt() - 1) * 100,
                           "THREE_FULL_YEARS"),
        ))
    return rows


# ---------------------------------------------------------------- anchor concentration


@dataclass(slots=True)
class Investor:
    name: str
    shares: Decimal
    cells: list[int]  # rows of the allocation table on the anchor sheet
    lineage: list[EffectiveValue]


def allocation_list(by_name: dict[str, list[EffectiveValue]]) -> list[EffectiveValue]:
    """Investor rows of the anchor letter in the order the workbook lists them from row 27."""
    return [v for v in by_name.get("anchor_investor_names", []) if v.period.startswith("ALLOCATION_")]


def _printed_name(text: str | None) -> str:
    """One spelling per printed name. "Private" and "Limited" stay: they can be all that separates two legal entities."""
    words = re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).split()
    return " ".join({"ltd": "limited", "pvt": "private"}.get(w, w) for w in words)


def anchor_book(by_name: dict[str, list[EffectiveValue]]) -> tuple[list[Investor], Checked]:
    """Investors, largest first, and the printed total once their shares add up to it exactly.

    Rows under one name are one investor. Funds of one house stay separate, as printed: a name does not prove common control.
    """
    total = _pick_single(by_name, "anchor_total_shares")
    if total is not None and total.val_status == "NOT_APPLICABLE":
        return [], Checked(total, "NOT_APPLICABLE", "no anchor book applies to this offer")
    checked = _positive(total, "Total anchor shares")
    names = allocation_list(by_name)
    if not names:
        return [], Checked(total, "MISSING_INPUT", "no investor allocation was read from an anchor letter")
    counts = {v.period: v for v in by_name.get("anchor_per_investor_shares", [])}
    keys = [v.period for v in names]
    rows = [v.period for v in by_name.get("anchor_per_investor_shares", []) if v.period.startswith("ALLOCATION_") and v.val_status not in _ABSENT]
    if len(set(keys)) != len(keys) or len(set(rows)) != len(rows) or not set(rows) <= set(keys):
        return [], Checked(total, "BLOCKED_CONFLICT", "investor names and share counts do not pair up one to one")
    grouped: dict[str, Investor] = {}
    for i, investor in enumerate(names):
        # A matching total proves neither who holds the shares nor each count, so every row must stand on its own.
        line = investor.period.replace("_", " ").lower()
        shares = _positive(counts.get(investor.period), f"Shares of {investor.value_text or line}")
        if shares.reason is None and shares.dec != shares.dec.to_integral_value():
            shares = Checked(shares.value, "UNPARSEABLE_INPUT", f"Shares of {investor.value_text or line} is not a whole number")
        if investor.val_status == "CONFLICTING":
            shares = Checked(investor, "BLOCKED_CONFLICT", f"{line}: sources disagree on the investor")
        elif investor.val_status == "NEEDS_REVIEW":
            shares = Checked(investor, "PROVISIONAL_INPUT", f"{line}: the investor's name is a low-confidence reading, reviewer to confirm")
        elif not investor.is_usable_text or not _printed_name(investor.value_text):
            shares = Checked(investor, "MISSING_INPUT", f"{line}: the investor's name was not read")
        if shares.reason:
            return [], Checked(total, shares.status, shares.reason)
        entry = grouped.setdefault(_printed_name(investor.value_text), Investor(investor.value_text or investor.period, Decimal(0), [], []))
        entry.shares += shares.dec
        entry.cells.append(27 + i)
        entry.lineage.append(shares.value)
    investors = sorted(grouped.values(), key=lambda v: -v.shares)
    if checked.reason:
        return investors, checked
    read = sum(v.shares for v in investors)
    if read != total.dec_val:
        return investors, Checked(total, "INCOMPLETE_BOOK", f"the investor rows add up to {read:,.0f} shares, not the printed total of {total.dec_val:,.0f}")
    return investors, checked


def anchor_note(by_name: dict[str, list[EffectiveValue]]) -> str:
    investors, book = anchor_book(by_name)
    if book.reason:
        return ""
    few = ""
    if len(investors) < 10:
        size, share = ("five", "top-five and top-ten shares are both") if len(investors) < 5 else ("ten", "top-ten share is")
        few = f" The book has fewer than {size} investors ({len(investors)}), so the {share} the whole book."
    return (f"The shares of {len(investors)} investors add up to the printed anchor total.{few} Each investor is listed as printed: funds of one house "
            f"are not combined. The share of domestic institutions is not calculated, because a name does not show an investor's category.")


def anchor_rows(by_name: dict[str, list[EffectiveValue]]) -> list[Row]:
    investors, book = anchor_book(by_name)
    rows = [
        Row("anchor_head", "Anchor concentration", header=True, note="Share of book (%)"),
        Row("book", "Total anchor shares, as printed", "SHARES", _shown(book), source=book.value.source_desc if book.value else "[DATA UNAVAILABLE]",
            check=book.check),
    ]
    for i, v in enumerate(investors):
        rows.append(Row(f"inv{i}", v.name, "SHARES", formula=f'=IF(COUNT({",".join(f"C{c}" for c in v.cells)})={len(v.cells)},{"+".join(f"C{c}" for c in v.cells)},"N/A - Missing")',
                        source=v.lineage[0].source_desc, check="OK", note=f'=IF(AND({{book!}}="OK",ISNUMBER({{inv{i}}})),{{inv{i}}}/{{book}}*100,"N/A")'))
    span = f"{{inv0}}:{{inv{len(investors) - 1}}}"
    for size, word in ((5, "five"), (10, "ten")):
        top = f"SUM({span})" if len(investors) <= size else f"SUMPRODUCT(LARGE({span},{{{','.join(str(n) for n in range(1, size + 1))}}}))"
        rows.append(Row(
            f"top_{word}", f"Share of the {word} largest investors", "PERCENT",
            formula=(f'=IF({{book!}}<>"OK","N/A - "&{{book!}},IF(SUM({span})<>{{book}},"N/A - Investor rows do not add up",{top}/{{book}}*100))' if investors
                     else '=IF({book!}<>"OK","N/A - "&{book!},"N/A - No investor rows")'),
            source="Shares of the largest investors / total anchor shares", check="CALCULATED",
            metric=_metric(f"anchor_top_{word}_pct", f"sum of the {size} largest investor allocations / anchor_total_shares * 100", "PERCENT", "IPO_OFFER",
                           {"anchor_total_shares": book}, lambda total, n=size: sum(v.shares for v in investors[:n]) / total * 100,
                           f"WHOLE_BOOK_OF_{len(investors)}" if 0 < len(investors) <= size else f"TOP_{size}_OF_{len(investors)}",
                           {ev.period: {**ev.lineage_dict(), "company": v.name} for v in investors[:size] for ev in v.lineage}),
        ))
    return rows


# ---------------------------------------------------------------- placement, shared by the engine and the workbook


def offer_input_rows(by_name: dict[str, list[EffectiveValue]]) -> list[Row]:
    """The offer price and share count with their checks, linked to the cells above."""
    items = [("floor", "Floor price", "INR", "C8", _price(by_name, "floor")), ("cap", "Cap price", "INR", "C9", _price(by_name, "cap")),
             ("shares", "Post-issue shares", "SHARES", "C6", _positive(_pick_single(by_name, "post_issue_total_shares"), "Post-issue share count"))]
    return [Row("input_head", "Inputs to the ratios below", header=True)] + [
        Row(key, label, unit, formula=f'=IF(ISNUMBER({cell}),{cell},"N/A - Not found")', check=item.check,
            source=item.value.source_desc if item.value else "[DATA UNAVAILABLE]") for key, label, unit, cell, item in items]


def valuation_rows(by_name: dict[str, list[EffectiveValue]]) -> tuple[int, list[Row]]:
    """First row and rows of the block below the peer table, so no existing cell moves."""
    return 20 + len(peer_list(by_name)) + 1, [*offer_input_rows(by_name), *price_to_book_rows(by_name), *peer_rows(by_name), *ev_rows(by_name)]


def resolve_formula(text: str, start: int, rows: list[Row]) -> str:
    at = {r.key: start + i for i, r in enumerate(rows)}
    return re.sub(r"\{([a-z]\w*)(!?)\}", lambda m: f"{'E' if m[2] else 'C'}{at[m[1]]}", text)


RECONCILIATIONS = ("self_reconcile_ronw_", "self_reconcile_eps_", "self_reconcile_nav_", "self_reconcile_pe_", "stub_annualised_revenue_guard_")


def financial_rows(by_name: dict[str, list[EffectiveValue]], codes: Iterable[str]) -> tuple[int, list[Row]]:
    """Below the reconciliation rows, which start at row 20 and take one row per check."""
    return 20 + len({c for c in codes if c.startswith(RECONCILIATIONS)}) + 1, growth_rows(by_name)


def anchor_sheet_rows(by_name: dict[str, list[EffectiveValue]]) -> tuple[int, list[Row]]:
    """Below the allocation table."""
    return 27 + len(allocation_list(by_name)) + 1, anchor_rows(by_name)


def committee_metrics(by_name: dict[str, list[EffectiveValue]], codes: Iterable[str]) -> list[dict[str, Any]]:
    out = []
    for sheet, (start, rows) in ((VALUATION_SHEET, valuation_rows(by_name)), (FINANCIALS_SHEET, financial_rows(by_name, codes)),
                                 (ANCHOR_SHEET, anchor_sheet_rows(by_name))):
        out += [{**r.metric, "excel_cell": f"{sheet}!C{start + i}"} for i, r in enumerate(rows) if r.metric]
    return out
