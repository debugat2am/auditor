"""Wave 4 Unit 4A — Server-side MASKED_VIEWER authorization & confidentiality redaction.

Security model (reviewed architecture, GAP-15):
  * The effective role is derived ONLY from a trusted, server-side identity validated against the
    `UserRole` (`roles`) table. Client-supplied signals (e.g. an `X-AUditor-Role` header or a
    `?viewer_mode=` query parameter) are NEVER read and can NEVER grant or elevate access.
  * There is no production authentication provider in this MVP, so by default every request resolves
    to an UNAUTHENTICATED, fail-closed context limited to PUBLIC_FILING data. A single-tenant deployer
    MAY configure a trusted server-side principal via the `AUDITOR_PRINCIPAL_USER_ID` environment
    variable (validated against an active `UserRole` row) — this is server-controlled, not client input.
  * Restricted confidentiality tiers (INTERNAL_POLICY, RESTRICTED_EXPOSURE) are masked / 403'd for any
    context that is not authorized to view them. Reuses the existing `RESTRICTED_CONFIDENTIALITY` set.
  * R-4 decision: the AUDITOR role is least-privilege (PUBLIC_FILING only) until written AU Bank /
    organizer clarification (OQ-15) is received; it is clamped here regardless of any stored tier.

Tests inject an authorized ANALYST/REVIEWER context via FastAPI `dependency_overrides` (see
`backend/tests/conftest.py`). There is NO production bypass: the override lives only in test code.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from fastapi import Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import UserRole
from app.services.document_classifier import RESTRICTED_CONFIDENTIALITY

REDACTED = "[REDACTED — CONFIDENTIALITY POLICY]"

# Tiers whose holder may view restricted (INTERNAL_POLICY / RESTRICTED_EXPOSURE) data.
_RESTRICTED_CLEARANCE_TIERS = frozenset({"INTERNAL_POLICY", "RESTRICTED_EXPOSURE"})

# Roles permitted to perform state-changing (write) operations once authenticated server-side.
_WRITE_ROLES = frozenset({"ANALYST", "REVIEWER"})

# Rule IDs whose compliance evidence is derived from the RESTRICTED_EXPOSURE ExposureSnapshot.
# Their lineage/threshold/actual/headroom are redacted for non-authorized callers (OQ-15 provisional).
EXPOSURE_DEPENDENT_RULE_IDS = frozenset({"PC-05", "PC-08_10"})


@dataclass(frozen=True)
class AccessContext:
    """Resolved, server-side-trusted access context for a single request."""

    effective_role: str
    max_conf_tier: str
    authenticated: bool

    @property
    def can_view_restricted(self) -> bool:
        """True only if this context may see INTERNAL_POLICY / RESTRICTED_EXPOSURE data."""
        return self.max_conf_tier.strip().upper() in _RESTRICTED_CLEARANCE_TIERS

    @property
    def can_write(self) -> bool:
        """True only for an authenticated ANALYST/REVIEWER server-side identity."""
        return self.authenticated and self.effective_role.strip().upper() in _WRITE_ROLES


def _unauthenticated_context() -> AccessContext:
    """The fail-closed default: no trusted identity → PUBLIC_FILING ceiling only."""
    return AccessContext(effective_role="UNAUTHENTICATED", max_conf_tier="PUBLIC_FILING", authenticated=False)


def require_access_context(db: Session = Depends(get_db)) -> AccessContext:
    """Resolve the effective access context from a trusted server-side identity only.

    NEVER inspects request headers or query parameters. Returns a fail-closed UNAUTHENTICATED context
    unless a server-configured `AUDITOR_PRINCIPAL_USER_ID` maps to an active `UserRole` row.
    """
    principal = os.getenv("AUDITOR_PRINCIPAL_USER_ID", "").strip()
    if principal:
        row = db.get(UserRole, principal)
        if row is not None and bool(row.active):
            role = (row.role or "UNAUTHENTICATED").strip().upper()
            tier = (row.max_conf_tier or "PUBLIC_FILING").strip().upper()
            # R-4: AUDITOR is least-privilege PUBLIC_FILING regardless of any stored tier.
            if role == "AUDITOR":
                tier = "PUBLIC_FILING"
            return AccessContext(effective_role=role, max_conf_tier=tier, authenticated=True)
    return _unauthenticated_context()


def can_view_confidentiality(ctx: AccessContext, tier: str | None) -> bool:
    """Whether `ctx` may view data at the given document confidentiality tier."""
    if tier is None:
        return True
    if tier.strip().upper() in RESTRICTED_CONFIDENTIALITY:
        return ctx.can_view_restricted
    return True


def require_write_access(ctx: AccessContext) -> None:
    """Fail-closed guard for state-changing endpoints; raises 403 for masked/unauthenticated callers."""
    if not ctx.can_write:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Write access requires an authorized ANALYST or REVIEWER session.",
        )
