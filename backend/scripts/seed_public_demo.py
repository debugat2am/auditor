"""Operator-only seed for a PUBLIC_DEMO_MODE deployment.

Creates (or reuses) the labeled `Synthetic Aero Optics Ltd (DEMO)` case from generated fixtures and
generates one export bundle, so the read-only public demo has deliverables to download. Runs
in-process against the configured DATABASE_URL / STORAGE_ROOT; it is NOT reachable over HTTP.

Usage (e.g. from the Render Shell, in /app):
    python scripts/seed_public_demo.py            # seed case; generate export only if none exists
    python scripts/seed_public_demo.py --force-export
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api.routes.cases import ensure_synthetic_demo_case  # noqa: E402
from app.config import settings  # noqa: E402
from app.db.database import SessionLocal  # noqa: E402
from app.db.init_db import init_db  # noqa: E402
from app.db.models import Deal  # noqa: E402
from app.main import ensure_storage_directories  # noqa: E402
from app.services.bundle_exporter import generate_full_export_bundle  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--force-export", action="store_true", help="Generate a new export bundle even if one exists.")
    args = parser.parse_args()

    ensure_storage_directories()
    init_db()
    with SessionLocal() as db:
        detail = ensure_synthetic_demo_case(db)
        deal = db.get(Deal, detail.deal_id)
        if deal is None or not deal.is_synthetic_demo:
            print("Refusing to export: demo case missing or not flagged synthetic.", file=sys.stderr)
            return 1
        export_dir = settings.STORAGE_ROOT / "exports" / deal.deal_id
        has_export = export_dir.exists() and any(export_dir.glob("exp-*/manifest.json"))
        if has_export and not args.force_export:
            print(f"Demo case {deal.deal_id} ready; export already present (use --force-export to regenerate).")
            return 0
        summary = generate_full_export_bundle(db=db, deal=deal, actor_id="public_demo_seed")
        print(f"Demo case {deal.deal_id} ready; export {summary.export_run_id} generated ({len(summary.artifacts)} files).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
