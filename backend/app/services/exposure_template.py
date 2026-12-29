"""The file in which the bank gives the balances that the exposure limits need, and how its rows are named.

The template holds no figure. A row left empty stays missing, so its rule stays with a reviewer.
"""

from __future__ import annotations

import io
import re

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from app.services.exposure_source import LABELS, NAMES, same_value
from app.services.financial_engine import exposure_amount

FILE_NAME = "exposure_template.xlsx"
# key, what to enter, rules that use it. The order is the order of the sheet.
_ROWS = (
    ("as_of_date", "Date of the balances, for example 30-09-2026. PC-08 to PC-10 need the appraisal date of the case", "All"),
    ("sector_group_tag", "Name of the sector or group these balances belong to", "PC-06"),
    ("previous_audited_net_worth_cr", "The bank's net worth in its last audited accounts", "PC-08, PC-10"),
    ("application_cr", "Amount the bank applies for in this issue, not the expected allotment", "PC-08, PC-09, PC-10"),
    ("outstanding_subscriptions_cr", "Other subscriptions that are still open on that date. Enter 0 if there are none", "PC-10"),
    ("subscription_segment", "MAINBOARD or SME. It has to be the same as the case", "PC-08, PC-10"),
    ("industry_allotment_cr", "Existing investment in this industry", "PC-06"),
    ("group_allotment_cr", "Existing investment in this group", "PC-06"),
    ("existing_shares", "Shares of this company the bank already holds. Enter 0 if none", "PC-05"),
    ("eligible_float_shares", "Shares after the issue without promoter and locked-in shares", "PC-04"),
    ("tech_led", "Yes or No", "PC-03"),
    ("track_record_years", "Years of operation, for an SME issue", "PC-03"),
)
_KEYS = {" ".join(label.lower().split()): key for key, label in LABELS.items()}


# What people write in a cell they cannot fill. "Nil" or "-" for an amount may mean zero, so an amount keeps it and is
# then not a plain number.
_NOT_KNOWN = re.compile(r"n\W{0,3}a\W*|\?+|t\.?b\.?[acd]\.?|unknown|unspecified|pending|not\s+(?:available|applicable|known|stated|specified|provided|given)|"
                        r"to be (?:confirmed|added|provided|updated)", re.I)
_NOTHING = re.compile(r"nil|none|null|#(?:ref|name|value|num|null|div/0)[!?]|[\W\d_]*", re.I)


# The unit each number is asked for. Any other unit stays in the entry, so "1 Cr shares" is never read as one share.
_CRORE, _SHARES, _YEARS = (re.compile(rf"(?<![^\W\d_])(?:{unit})(?![^\W\d_])", re.I) for unit in (r"\u20b9|rs\.?|inr|crores?|crs?\.?", "shares?", "years?"))
_UNIT_OF = {"existing_shares": _SHARES, "eligible_float_shares": _SHARES, "track_record_years": _YEARS}


def _entry(key: str, value) -> str:
    """What was entered for an item, or nothing where the cell only says that the item is not known."""
    text = str(value).strip().removesuffix(" 00:00:00")  # an Excel date is read with a time
    names_nothing = key in NAMES - {"as_of_date"} | {"sector"} and _NOTHING.fullmatch(text)
    if _NOT_KNOWN.fullmatch(text) or names_nothing:
        return ""
    if key in LABELS and key not in NAMES:
        number = _UNIT_OF.get(key, _CRORE).sub(" ", text).strip()
        return number if exposure_amount(number) is not None else text
    return text


def key_of(name: str) -> str:
    """The internal key of a row name. A file may use the template's words or the key itself."""
    plain = " ".join(name.lower().split())
    return _KEYS.get(plain, plain)


def exposure_records(tables: list[list[list[str]]], page_text: str) -> list[dict[str, list[str]]]:
    """Every value a page states for each known item. An item with two values was filled in twice, differently.

    A table with the items as column heads gives one record for each of its rows.
    """
    records: list[dict[str, list[str]]] = []
    listed: list[tuple[str, str]] = []
    for table in tables:
        heads = [key_of(cell) for cell in table[0]] if table else []
        if len(table) >= 2 and sum(head in LABELS or head == "sector" for head in heads) >= 2:
            records += [_stated(zip(heads, row)) for row in table[1:]]
        else:
            listed += [(key_of(row[0]), row[1]) for row in table if len(row) >= 2]
    listed += [(key_of(name), value) for name, colon, value in (line.partition(":") for line in page_text.splitlines()) if colon]
    return [record for record in (*records, _stated(listed)) if record]


def _stated(pairs) -> dict[str, list[str]]:
    pairs = [(key, _entry(key, value)) for key, value in pairs]
    if not any(key == "sector_group_tag" and value for key, value in pairs):
        pairs = [("sector_group_tag" if key == "sector" else key, value) for key, value in pairs]
    out: dict[str, list[str]] = {}
    for key, value in pairs:
        if key in LABELS and value and not any(same_value(value, seen) for seen in out.get(key, ())):
            out.setdefault(key, []).append(value)
    return out


def template_bytes() -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = "Exposure"
    sheet.append(["Item", "Value", "What to enter", "Used by"])
    for key, meaning, rules in _ROWS:
        sheet.append([LABELS[key], None, meaning, rules])
    for cell in sheet[1]:
        cell.font, cell.fill = Font(bold=True), PatternFill("solid", fgColor="EAF1F8")
    for row in sheet.iter_rows(min_row=2):
        row[1].fill = PatternFill("solid", fgColor="FFF9DB")
        row[2].alignment = Alignment(wrap_text=True)
    for column, width in zip("ABCD", (34, 22, 72, 20)):
        sheet.column_dimensions[column].width = width
    for key, options in (("subscription_segment", '"MAINBOARD,SME"'), ("tech_led", '"Yes,No"')):
        choice = DataValidation(type="list", formula1=options, allow_blank=True)
        sheet.add_data_validation(choice)
        choice.add(f"B{[k for k, *_ in _ROWS].index(key) + 2}")
    sheet.append([])
    sheet.append(["Amounts are in INR crore. Leave a row empty when the figure is not known; its rule then stays with a reviewer. Do not enter an estimate."])
    sheet.freeze_panes = "A2"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
