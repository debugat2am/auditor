"""Measure populated / cited extraction counts on the long synthetic RHP fixture (Phase 2 report).

Usage:  python scripts/measure_rhp_extraction.py [--no-outline] [--json]
All data is synthetic (Synthetic Aero Optics Limited).
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def run(with_outline: bool = True) -> dict:
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker

    from app.config import settings
    from app.db.database import get_db
    from app.db.init_db import init_db
    from app.main import create_app
    from app.services.synthetic_rhp_fixture import GROUND_TRUTH, build_synthetic_rhp

    tmp = Path(tempfile.mkdtemp(prefix="rhp_measure_"))
    (tmp / "storage").mkdir()
    eng = create_engine(f"sqlite:///{(tmp / 'm.db').as_posix()}", connect_args={"check_same_thread": False}, future=True)

    @event.listens_for(eng, "connect")
    def _p(c, _r):
        cur = c.cursor(); cur.execute("PRAGMA foreign_keys=ON;"); cur.close()

    sf = sessionmaker(autocommit=False, autoflush=False, bind=eng, future=True)
    init_db(target_engine=eng, session_factory=sf)
    settings.STORAGE_ROOT = tmp / "storage"
    import app.main as m
    m.init_db = lambda: None
    app = create_app()

    def _db():
        with sf() as s:
            yield s

    app.dependency_overrides[get_db] = _db
    with TestClient(app) as c:
        deal_id = c.post("/api/cases", json={
            "issuer_name": "Synthetic Aero Optics Limited (DEMO)", "segment": "MAINBOARD", "offer_type": "MIXED",
            "appraisal_as_of_date": "2026-10-15", "prepared_by": "measure", "is_synthetic_demo": True}).json()["deal_id"]
        pdf = build_synthetic_rhp(with_outline=with_outline)
        up = c.post(f"/api/cases/{deal_id}/documents", files={"file": ("synthetic_long_rhp.pdf", pdf, "application/pdf")},
                    data={"doc_type": "RHP", "confidentiality": "PUBLIC_FILING", "is_synthetic_doc": "true"})
        assert up.status_code == 201, up.text
        ext = c.post(f"/api/cases/{deal_id}/extract", json={})
        assert ext.status_code == 200, ext.text
        body = ext.json()
        fields = body["fields"]
        populated = [f for f in fields if f["raw_value"] is not None and f["val_status"] not in ("MISSING_CRITICAL", "MISSING_NON_CRITICAL")]
        cited = [f for f in populated if f.get("verbatim_quote") and f.get("pdf_page_index")]
        catalog_names = {f["field_name"] for f in fields}
        names_pop = {f["field_name"] for f in populated}
        wrong = []
        for fname, per in GROUND_TRUTH.items():
            for f in populated:
                if f["field_name"] == fname and f["acct_basis"] == "CONSOLIDATED" and f["period"] in per:
                    if f["norm_dec"] is None or abs(float(f["norm_dec"]) - float(per[f["period"]])) > 1e-6:
                        wrong.append((fname, f["period"], f["norm_dec"], per[f["period"]]))
        missing_gt = [(fname, p) for fname, per in GROUND_TRUTH.items() for p in per
                      if not any(f["field_name"] == fname and f["period"] == p and f["acct_basis"] == "CONSOLIDATED" and f["raw_value"] for f in populated)]
        return {
            "pages": up.json()["document"]["page_count"],
            "catalog_fields": len(catalog_names),
            "distinct_fields_populated": len(names_pop),
            "observation_rows_populated": len(populated),
            "observation_rows_cited": len(cited),
            "ground_truth_wrong_values": wrong,
            "ground_truth_missing": missing_gt,
            "missing_names": sorted(catalog_names - names_pop),
        }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-outline", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    r = run(with_outline=not a.no_outline)
    print(json.dumps(r, indent=2) if a.json else r)
