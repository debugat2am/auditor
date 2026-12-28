"""The financial history as an analyst reads it: one column per period, with the accounting basis of each."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.services.financial_engine import EffectiveValue, _pick_latest_fy_series, _pick_stub_periods, format_decimal_display

STATEMENT_LINES = (("Revenue", "revenue_from_operations"), ("EBITDA", "ebitda"), ("PAT", "pat"),
                   ("Net Worth", "net_worth"), ("Borrowings", "total_debt"),
                   ("Operating cash flow", "operating_cash_flow"), ("EPS", "eps_basic_or_diluted"))
_NOT_STATED = "Not stated"
_NO_FIGURES = "No figures"


@dataclass(slots=True)
class FinancialTable:
    columns: list[str] = field(default_factory=list)      # full years, oldest first, then interim periods
    basis: dict[str, str] = field(default_factory=dict)   # column -> "Standalone", "Consolidated", "Not stated", "No figures" or what is mixed
    missing: list[str] = field(default_factory=list)      # "EBITDA FY24"


def _shown(by_name: dict[str, list[EffectiveValue]], name: str) -> dict[str, EffectiveValue]:
    """The figure the calculations use for each period."""
    found = {v.period: v for v in _pick_latest_fy_series(by_name, name)}
    for stub in _pick_stub_periods(by_name, name):
        found.setdefault(stub.period, stub)
    return found


def _basis(values: dict[str, EffectiveValue]) -> str:
    """One word when every line of the column has the same basis. Otherwise which line has which."""
    groups: dict[str, list[str]] = {}
    for label, v in values.items():
        name = v.acct_basis.title() if v.acct_basis in {"CONSOLIDATED", "STANDALONE"} else _NOT_STATED
        groups.setdefault(name, []).append(label)
    if len(groups) <= 1:
        return next(iter(groups), _NO_FIGURES)
    return "Mixed. " + "; ".join(f"{name}: {', '.join(labels)}" for name, labels in groups.items())


def financial_table(by_name: dict[str, list[EffectiveValue]], years: list[str]) -> FinancialTable:
    shown = {label: _shown(by_name, name) for label, name in STATEMENT_LINES}
    interim = sorted({p for values in shown.values() for p in values if not p.startswith("FY")}, key=lambda p: (p[-2:], p))
    table = FinancialTable(columns=[*years, *interim])
    for column in table.columns:
        table.basis[column] = _basis({label: values[column] for label, values in shown.items() if column in values})
        if column in years:
            table.missing += [f"{label} {column}" for label, values in shown.items() if column not in values]
    return table


def history_view(by_name: dict[str, list[EffectiveValue]], years: list[str]) -> dict:
    """The same table for the screen. A cell is an amount, "Conflict", "To confirm" or empty when nothing was read."""
    table = financial_table(by_name, years)
    rows = []
    for label, name in STATEMENT_LINES:
        values = _shown(by_name, name)
        cells = []
        for column in table.columns:
            v = values.get(column)
            text = "" if v is None else "Conflict" if v.val_status == "CONFLICTING" else "To confirm" if v.is_held else (
                format_decimal_display(v.dec_val, v.unit) if v.dec_val is not None else "")
            cells.append({"text": text, "source": v.source_desc if v else "", "corrected": bool(v and v.is_overridden)})
        rows.append({"label": f"{label} (₹ per share)" if name == "eps_basic_or_diluted" else label, "cells": cells})
    return {"columns": table.columns, "basis": [table.basis[c] for c in table.columns], "rows": rows, "note": basis_sentence(by_name, years)}


def basis_sentence(by_name: dict[str, list[EffectiveValue]], years: list[str]) -> str:
    """Which years are standalone and which consolidated, and what follows when that changes."""
    table = financial_table(by_name, years)
    groups: dict[str, list[str]] = {}
    for column in table.columns:
        if table.basis[column] != _NO_FIGURES:
            groups.setdefault(table.basis[column], []).append(column)
    if not groups:
        return "No figure was read for any year."
    if set(groups) == {_NOT_STATED}:
        return "Amounts are in INR Crore. The source pages do not state whether they are standalone or consolidated. A reviewer should confirm the basis."
    words = "; ".join(f"{', '.join(cols)} {'has mixed bases' if basis.startswith('Mixed') else basis.lower()}" for basis, cols in groups.items())
    annual = {table.basis[y] for y in years} - {_NO_FIGURES}
    changed = " The full years are not on one basis, so growth is not calculated between years on different bases." if len(annual) > 1 else ""
    return f"Amounts are in INR Crore. Accounting basis: {words}.{changed}"
