"""PUBLIC_DEMO_MODE: read-only, synthetic-only exposure for a public prototype deployment.

When ``settings.PUBLIC_DEMO_MODE`` is true:

1. ``PublicDemoWriteGuard`` (pure ASGI middleware) rejects every non-safe HTTP method on
   ``/api/*`` with ``403 PUBLIC_DEMO_READ_ONLY`` *before* the request body is read, with no
   exceptions: the synthetic demo case is pre-seeded by the operator-only
   ``scripts/seed_public_demo.py`` (in-process, not reachable over HTTP), so
   ``POST /api/cases/demo/ensure`` is blocked too. This blocks uploads, case creation, extraction runs, re-OCR / Vision fallback, evaluation,
   scenario creation/approval, overrides, exception resolution, comments, policy-clause
   verification and export generation at the API layer, independent of the frontend.
2. ``require_public_demo_case_scope`` (global FastAPI dependency) only lets case-scoped reads
   through for cases that are flagged ``is_synthetic_demo`` *and* hold no non-synthetic
   documents. Anything else answers ``404`` so non-synthetic case IDs are not even confirmed.
3. ``public_case_filter`` narrows ``GET /api/cases`` to those same cases.

When the flag is unset/false every function here is a no-op, preserving local development and
the existing test suite unchanged. Human-in-the-loop and confidentiality safeguards are not
relaxed by this module: it only removes capabilities.
"""

from __future__ import annotations

import json
import re
from typing import Any

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import and_, exists, not_, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.database import get_db
from app.db.models import Deal, DocumentRecord

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

_CASE_PATH_RE = re.compile(r"^/api/cases/(?P<deal_id>[^/]+)(?:/.*)?$")
_NON_CASE_SEGMENTS = frozenset({"demo"})

READ_ONLY_MESSAGE = (
    "Public demo is read-only: uploads, case creation, extraction runs, overrides, scenario "
    "changes/approvals, policy verification, comments and export generation are disabled. "
    "Only the pre-seeded synthetic demo case is available."
)
REDACTED = "[redacted: public demo]"


def is_public_demo_mode() -> bool:
    return bool(settings.PUBLIC_DEMO_MODE)


def is_blocked_write(method: str, path: str) -> bool:
    """True when the request must be refused in public demo mode."""
    if not path.startswith("/api/"):
        return False
    return method.upper() not in SAFE_METHODS


class PublicDemoWriteGuard:
    """ASGI middleware: refuse state-changing API calls before any body is consumed."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if (
            scope.get("type") == "http"
            and is_public_demo_mode()
            and is_blocked_write(scope.get("method", "GET"), scope.get("path", ""))
        ):
            body = json.dumps(
                {"detail": {"error": "PUBLIC_DEMO_READ_ONLY", "message": READ_ONLY_MESSAGE}}
            ).encode("utf-8")
            await send(
                {
                    "type": "http.response.start",
                    "status": status.HTTP_403_FORBIDDEN,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode("ascii")),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return
        await self.app(scope, receive, send)


def public_case_filter():
    """SQLAlchemy criterion: synthetic demo case with no non-synthetic documents."""
    has_real_doc = exists().where(
        and_(DocumentRecord.deal_id == Deal.deal_id, DocumentRecord.is_synthetic_doc.is_(False))
    )
    return and_(Deal.is_synthetic_demo.is_(True), not_(has_real_doc))


def is_public_case(db: Session, deal_id: str) -> bool:
    stmt = select(Deal.deal_id).where(Deal.deal_id == deal_id, public_case_filter())
    return db.execute(stmt).first() is not None


def require_public_demo_case_scope(request: Request, db: Session = Depends(get_db)) -> None:
    """Global dependency: hide non-synthetic cases (404) in public demo mode."""
    if not is_public_demo_mode():
        return
    match = _CASE_PATH_RE.match(request.url.path)
    if not match:
        return
    deal_id = match.group("deal_id")
    if deal_id in _NON_CASE_SEGMENTS:
        return
    if not is_public_case(db, deal_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Case '{deal_id}' was not found.",
        )


def redact_health_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Strip internal paths, binaries, versions and table names; keep the UI-facing shape."""
    database = dict(payload.get("database") or {})
    database["url"] = REDACTED
    database["tables"] = []

    storage = dict(payload.get("storage") or {})
    storage["root"] = REDACTED

    caps = payload.get("capabilities") or {}
    llm = caps.get("llm") or {}
    capabilities = {
        "ocr": {"selected": (caps.get("ocr") or {}).get("selected", "unknown")},
        "office": {"selected": (caps.get("office") or {}).get("selected", "unknown")},
        "llm": {
            "active_mode": llm.get("active_mode", "unknown"),
            "restricted_tiers_blocked_externally": llm.get("restricted_tiers_blocked_externally", []),
        },
    }
    return {
        **payload,
        "python_version": REDACTED,
        "code_revision": REDACTED,
        "database": database,
        "storage": storage,
        "capabilities": capabilities,
    }
