"""Freeze blind labels, save AUditor's first run, then score that saved run.

  python scripts/score_labels.py freeze labels.csv
  python scripts/score_labels.py capture labels.csv --case deal-abc --out first_run.json [--url http://127.0.0.1:8000]
  python scripts/score_labels.py score labels.csv --predictions first_run.json

Capture straight after the first extraction. It refuses a case that was extracted more than once, because
the first result is then gone, and it never overwrites a saved run. Only a captured file can support a
first-run claim. Any other predictions file is scored as a development check.

A field counts once and is correct only when every labelled period matches. Reviewer overrides are
ignored: the score is what the tool extracted by itself. A number is correct only through its normalised
value and unit. Wording that is not word-for-word equal is wrong until a person rules on it with
--adjudications (columns: field, period, decision, reviewer, reason). Numbers, dates and rating
grades cannot be ruled on: BBB- is not BBB or BBB+.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.code_version import code_revision  # noqa: E402
from app.services.config_loader import get_field_catalog  # noqa: E402
from app.services.financial_engine import normalize_override_decimal  # noqa: E402
from app.services.rating_text import canonical_rating, rating_grades  # noqa: E402

AVAILABILITY = {"PRESENT", "ABSENT", "NOT_APPLICABLE", "DERIVED_ONLY"}
SPEC = {s.name: s for s in get_field_catalog()}
MANDATORY = {s.name for s in get_field_catalog() if s.mandatory}
AMOUNTS = {"INR_CRORE", "INR_MILLION_OR_CRORE"}
NUMERIC = AMOUNTS | {"INR", "SHARES", "PERCENT", "RATIO", "COUNT", "DAYS"}
WORDING = {"TEXT", "ENUM"}  # only these can differ in wording and still mean the same
RATINGS = {"credit_rating_grade", "credit_rating_agency_outlook"}
READ = {"EXTRACTED", "NEEDS_REVIEW", "OVERRIDDEN"}


class LabelError(ValueError):
    pass


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def period_key(text: str) -> str:
    t = re.sub(r"\s+", "", text or "").upper()
    if t in {"", "OFFER", "IPO_OFFER", "N/A"}:
        return "IPO_OFFER"
    return re.sub(r"FY(?:20)?(\d{2})$", r"FY\1", t)


def scale(printed: str) -> str | None:
    t = printed.lower()
    return next((u for w, u in (("crore", "INR_CRORE"), ("cr", "INR_CRORE"), ("million", "INR_MILLION"), ("mn", "INR_MILLION"),
                                ("lakh", "INR_LAKH"), ("lac", "INR_LAKH")) if re.search(rf"(?:\b|_){w}s?\b", t)), None)


def load_labels(path: Path) -> list[dict[str, str]]:
    with open(path, encoding="utf-8-sig", newline="") as fh:
        rows = [{k: (v or "").strip() for k, v in r.items() if k} for r in csv.DictReader(fh)]
    problems = []
    for n, r in enumerate(rows, start=2):
        unit = SPEC[r["field"]].unit if r["field"] in SPEC else None
        r["availability"] = r["availability"].upper()
        if unit is None:
            problems.append(f"row {n}: unknown field {r['field']}")
        elif r["availability"] not in AVAILABILITY:
            problems.append(f"row {n}: {r['field']} needs an availability")
        elif r["availability"] != "PRESENT":
            if not r["quote_or_exclusion_reason"]:
                problems.append(f"row {n}: {r['field']} needs an exclusion reason")
        elif not (r["expected_value"] and r["source_file"] and r["page_or_section"]):
            problems.append(f"row {n}: {r['field']} needs a value, file and page")
        elif unit in AMOUNTS and scale(r["printed_unit"]) is None:
            problems.append(f"row {n}: {r['field']} needs crore, million or lakh as its printed unit")
    if gone := MANDATORY - {r["field"] for r in rows}:
        problems.append(f"missing mandatory fields: {', '.join(sorted(gone))}")
    if problems:
        raise LabelError("\n".join(problems))
    return rows


def git_revision() -> str:
    return code_revision()


def freeze(path: Path) -> dict:
    lock = path.with_suffix(".lock.json")
    if lock.exists():
        raise LabelError(f"{lock.name} already exists. Labels are frozen once.")
    rows = load_labels(path)
    data = {"sha256": sha(path), "frozen_at": datetime.now(timezone.utc).isoformat(), "code_revision": git_revision(), "rows": len(rows)}
    lock.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data


def _date(text: str) -> str | None:
    t = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", text.strip(), flags=re.I).replace(",", " ")
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d %B %Y", "%B %d %Y", "%d %b %Y", "%b %d %Y", "%d-%b-%Y"):
        try:
            return datetime.strptime(" ".join(t.split()), fmt).date().isoformat()
        except ValueError:
            pass
    return None


def wrong_grade(label: dict[str, str], pred: dict) -> bool:
    """A different notch is a different rating, so no wording ruling can accept it."""
    if label["field"] not in RATINGS:
        return False
    want, got = rating_grades(label["expected_value"]), rating_grades(str(pred.get("raw_value") or ""))
    # The outlook field may name only the agency and outlook, so a grade on one side alone is a wording question there.
    return want != got and (label["field"] == "credit_rating_grade" or bool(want and got))


def matches(label: dict[str, str], pred: dict) -> bool:
    if wrong_grade(label, pred):
        return False
    unit = SPEC[label["field"]].unit
    if unit in NUMERIC:
        want = normalize_override_decimal(label["expected_value"], scale(label["printed_unit"]) if unit in AMOUNTS else unit)[0]
        got = pred.get("norm_dec")
        # No fallback to the printed text: that would drop signs and scales.
        return (want is not None and got is not None and Decimal(str(got)) == want
                and pred.get("norm_unit") == ("INR_CRORE" if unit in AMOUNTS else unit))
    want_t, got_t = label["expected_value"], str(pred.get("raw_value") or "")
    if label["field"] in RATINGS:
        want_t, got_t = canonical_rating(want_t), canonical_rating(got_t)
    if unit == "DATE" and _date(want_t):
        return _date(want_t) == _date(got_t)
    words = lambda s: re.findall(r"\w+", s.casefold())  # noqa: E731
    return bool(words(want_t)) and words(want_t) == words(got_t)


def cited_page(label: dict[str, str]) -> int | None:
    m = re.search(r"\bp(?:g|p|age)?\.?\s*(\d+)", label["page_or_section"], re.I) or re.search(r"\d+", label["page_or_section"])
    return int(re.search(r"\d+", m[0])[0]) if m else None


def cited_correctly(label: dict[str, str], pred: dict) -> bool:
    """Same file and same PDF page. Page 3 of another file is a different source."""
    return (Path(label["source_file"]).name.casefold() == (pred.get("doc_name") or "").casefold()
            and cited_page(label) == pred.get("pdf_page_index"))


def score(labels: list[dict[str, str]], preds: list[dict], rulings: dict[tuple[str, str], str] | None = None) -> dict:
    rulings = rulings or {}
    if barred := sorted({name for name, _ in rulings if name not in SPEC or SPEC[name].unit not in WORDING}):
        raise LabelError(f"Only wording can be ruled on, not numbers, dates or flags: {', '.join(barred)}")
    by_field: dict[str, list[dict]] = defaultdict(list)
    for r in labels:
        by_field[r["field"]].append(r)
    found: dict[str, list[dict]] = defaultdict(list)
    for p in preds:
        found[p["field_name"]].append(p)
    out: dict = {"eligible": 0, "correct": 0, "correct_after_ruling": 0, "wrong": [], "missing": [], "held_conflict": [],
                 "to_adjudicate": [], "unsupported": [], "unlabelled": [], "excluded": defaultdict(list), "page_matches": 0, "page_checked": 0}
    for name in sorted(MANDATORY):
        rows = by_field[name]
        read = [p for p in found[name] if p.get("raw_value") and p["val_status"] in READ]
        states = {r["availability"] for r in rows}
        if "PRESENT" not in states:
            out["excluded"][" / ".join(sorted(states))].append(name)
            if read:
                out["unsupported"].append(name)
            continue
        key_of = lambda r: (period_key(r["period"]), r["basis"].upper())  # noqa: E731
        for p in read:
            at = period_key(p["period"])
            here = [r for r in rows if key_of(r)[0] == at and key_of(r)[1] in {"", p.get("acct_basis")}]
            tag = name if at == "IPO_OFFER" else f"{name} {at}"
            if not here:
                out["unlabelled"].append(tag)
            elif all(r["availability"] != "PRESENT" for r in here):
                out["unsupported"].append(tag)
        out["eligible"] += 1
        exact = ruled = True
        for r in (r for r in rows if r["availability"] == "PRESENT"):
            key = period_key(r["period"])
            tag = name if key == "IPO_OFFER" else f"{name} {key}"
            in_period = [p for p in found[name] if period_key(p["period"]) == key]
            same = [p for p in in_period if not r["basis"] or p.get("acct_basis") == r["basis"].upper()]
            hits = [p for p in same if p in read]
            if not hits and any(p in read for p in in_period):
                exact = ruled = False
                out["wrong"].append({"field": tag, "expected": f"{r['expected_value']} ({r['basis']})",
                                     "found": [f"{p['raw_value']} (basis {p.get('acct_basis') or 'not stated'})" for p in in_period if p in read]})
                continue
            if not hits:
                exact = ruled = False
                out["held_conflict" if any(p["val_status"] == "CONFLICTING" for p in same) else "missing"].append(tag)
                continue
            if all(matches(r, p) for p in hits):
                if cited_page(r) is not None:
                    out["page_checked"] += 1
                    out["page_matches"] += any(cited_correctly(r, p) for p in hits)
                continue
            exact = False
            barred_grade = any(wrong_grade(r, p) for p in hits)
            ruling = None if barred_grade else rulings.get((name, key))
            if SPEC[name].unit in WORDING and ruling is None and not barred_grade:
                out["to_adjudicate"].append(tag)
            if ruling != "CORRECT":
                ruled = False
                out["wrong"].append({"field": tag, "expected": r["expected_value"], "found": [p["raw_value"] for p in hits]})
        out["correct"] += exact
        out["correct_after_ruling"] += ruled
    out["excluded"] = dict(out["excluded"])
    out["accuracy_pct"] = round(100 * out["correct"] / out["eligible"], 1) if out["eligible"] else None
    out["accuracy_after_ruling_pct"] = round(100 * out["correct_after_ruling"] / out["eligible"], 1) if out["eligible"] else None
    return out


def _get(url: str):
    with urllib.request.urlopen(url, timeout=60) as r:  # noqa: S310 - the operator's own AUditor address
        return json.loads(r.read())


def capture(labels: Path, case: str, url: str, out: Path) -> dict:
    """Save the first run once. Refuse when the first result can no longer be shown."""
    if out.exists():
        raise LabelError(f"{out.name} already exists. A first run is saved once.")
    lock = read_lock(labels)
    base = f"{url.rstrip('/')}/api/cases/{case}"
    runs = [e for e in _get(f"{base}/audit-events") if e["action_type"] == "EXTRACTION_RUN_COMPLETED"]
    if len(runs) != 1:
        raise LabelError(f"This case has {len(runs)} completed extractions. Use a fresh case with exactly one.")
    fields = _get(f"{base}/fields")["fields"]
    run_ids = {f["run_id"] for f in fields if f.get("run_id")}
    if len(run_ids) != 1 or not runs[0]["source_ref"].startswith(next(iter(run_ids))):
        raise LabelError("The stored fields do not belong to the one recorded extraction.")
    server = _get(f"{url.rstrip('/')}/api/health").get("code_revision") or "unknown"
    docs = [{k: d.get(k) for k in ("doc_id", "file_name", "doc_type", "sha256")} for d in _get(f"{base}/documents")]
    data = {
        "kind": "FIRST_RUN", "case_id": case, "run_id": next(iter(run_ids)), "extracted_at": runs[0]["ts"],
        "captured_at": datetime.now(timezone.utc).isoformat(), "code_revision": git_revision(), "server_revision": server,
        "labels_sha256": lock["sha256"], "documents": docs, "fields": fields,
    }
    data["sha256"] = _digest(data)
    out.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    return {k: v for k, v in data.items() if k != "fields"}


def _digest(data: dict) -> str:
    body = {k: v for k, v in data.items() if k != "sha256"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def read_lock(labels: Path) -> dict:
    lock_path = labels.with_suffix(".lock.json")
    if not lock_path.exists():
        raise LabelError("Freeze the labels before the first extraction.")
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    if lock["sha256"] != sha(labels):
        raise LabelError("The labels changed after they were frozen. Restore the frozen file.")
    return lock


def first_run_problems(data: dict, lock: dict) -> list[str]:
    """Why this file cannot be presented as a blind first run."""
    if data.get("kind") != "FIRST_RUN":
        return ["the predictions were not saved with the capture command"]
    out = []
    if data["sha256"] != _digest(data):
        out.append("the saved run was edited")
    if data["labels_sha256"] != lock["sha256"]:
        out.append("it was saved against different labels")
    if datetime.fromisoformat(data["extracted_at"]) < datetime.fromisoformat(lock["frozen_at"]):
        out.append("the extraction ran before the labels were frozen")
    revisions = {lock["code_revision"], data["code_revision"], data.get("server_revision", "unknown")}
    if len(revisions) > 1 or any(r == "unknown" or r.endswith("-dirty") for r in revisions):
        out.append(f"the code was not frozen ({' then '.join(sorted(revisions))})")
    return out


def report(result: dict, meta: dict) -> str:
    lines = [
        "# Blind extraction score", "",
        f"- Labels frozen: {meta['frozen_at']} (code {meta['label_code_revision']}). Scored with code {meta['score_code_revision']}.",
        f"- First-run claim: {meta['claim']}",
        f"- **Values correct / eligible: {result['correct']} / {result['eligible']} = {result['accuracy_pct']}%** (target: 95%)",
        f"- Secondary, after human rulings on wording: {result['correct_after_ruling']} / {result['eligible']} = {result['accuracy_after_ruling_pct']}%",
        f"- Citation accuracy, same file and page among correct values: {result['page_matches']} / {result['page_checked']}",
        f"- Missing: {', '.join(result['missing']) or 'none'}",
        f"- Held as a conflict: {', '.join(result['held_conflict']) or 'none'}",
        f"- Values found where the label says there is none: {', '.join(result['unsupported']) or 'none'}",
        f"- Values found for a period or basis the labels do not mention: {', '.join(result['unlabelled']) or 'none'}",
        f"- Wording to rule on: {', '.join(result['to_adjudicate']) or 'none'}",
    ]
    lines += [f"- Excluded, {k}: {len(v)} ({', '.join(v)})" for k, v in result["excluded"].items()]
    if meta.get("saving_pct") is not None:
        lines.append(f"- Time: {meta['manual_min']} min by hand, {meta['assisted_min']} min with the tool, {meta['saving_pct']}% saved. "
                     "This is a two-operator pilot, not proof.")
    if result["wrong"]:
        lines += ["", "| Field | Expected | Found |", "|---|---|---|"]
        lines += ["| {} | {} | {} |".format(w["field"], w["expected"].replace("|", "/"), "; ".join(w["found"]).replace("|", "/")) for w in result["wrong"]]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("freeze")
    f.add_argument("labels", type=Path)
    c = sub.add_parser("capture")
    c.add_argument("labels", type=Path)
    c.add_argument("--case", required=True)
    c.add_argument("--url", default="http://127.0.0.1:8000")
    c.add_argument("--out", type=Path, required=True)
    s = sub.add_parser("score")
    s.add_argument("labels", type=Path)
    s.add_argument("--predictions", type=Path, required=True)
    s.add_argument("--adjudications", type=Path)
    s.add_argument("--manual-min", type=Decimal)
    s.add_argument("--assisted-min", type=Decimal)
    s.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "freeze":
            print(json.dumps(freeze(a.labels), indent=2))
            return 0
        if a.cmd == "capture":
            print(json.dumps(capture(a.labels, a.case, a.url, a.out), indent=2))
            return 0
        lock = read_lock(a.labels)
        labels = load_labels(a.labels)
        saved = json.loads(a.predictions.read_text(encoding="utf-8"))
        saved = saved if isinstance(saved, dict) else {"fields": saved}
        preds = saved["fields"]
        problems = first_run_problems(saved, lock)
        claim = f"NOT SUPPORTED, because {'; '.join(problems)}." if problems else (
            f"supported. Run {saved['run_id']} of case {saved['case_id']}, extracted {saved['extracted_at']}, code {saved['code_revision']}.")
        scorer = git_revision()
        if not problems and scorer != saved["code_revision"]:
            claim = (f"RESCORED with code {scorer}. The extraction is the first run ({saved['run_id']}), but the frozen scoring method was "
                     f"{saved['code_revision']}. Report the original score with this one.")
        rulings = {}
        if a.adjudications:
            with open(a.adjudications, encoding="utf-8-sig", newline="") as fh:
                for r in csv.DictReader(fh):
                    if r["decision"].upper() not in {"CORRECT", "INCORRECT"} or not r["reviewer"].strip() or not r["reason"].strip():
                        raise LabelError("Each ruling needs CORRECT or INCORRECT, a reviewer and a reason.")
                    rulings[(r["field"], period_key(r["period"]))] = r["decision"].upper()
        meta = {"frozen_at": lock["frozen_at"], "label_code_revision": lock["code_revision"], "score_code_revision": scorer,
                "claim": claim}
        if a.manual_min and a.assisted_min is not None:
            meta |= {"manual_min": str(a.manual_min), "assisted_min": str(a.assisted_min),
                     "saving_pct": str(round(100 * (a.manual_min - a.assisted_min) / a.manual_min, 1))}
        text = report(score(labels, preds, rulings), meta)
        if a.out and a.out.exists():
            raise LabelError(f"{a.out.name} already exists. Keep the earlier report and choose another name.")
        if a.out:
            a.out.write_text(text, encoding="utf-8")
        print(text)
        return 0
    except LabelError as exc:
        print(exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
