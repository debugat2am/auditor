"""Shared pytest fixtures for the AUditor backend test suite.

Wave 4 Unit 4A (R-1): the eight pre-existing phase/alignment suites were written before server-side
MASKED_VIEWER authorization existed and assert full (unredacted) payloads. To keep them passing without
weakening production security, this autouse fixture injects an authorized ANALYST access context via
FastAPI `dependency_overrides` — a TEST-ONLY override, never a production code path.

Mechanism: each existing test module does `from app.main import create_app` then `app = create_app()`.
The fixture monkeypatches that module-local `create_app` name to a wrapper that installs the authorized
`require_access_context` override on every app it builds. The new security regression suite imports
`create_app` under a different alias, so it is intentionally NOT wrapped and can exercise the real
fail-closed / masked / authorized contexts itself.
"""

from __future__ import annotations

import sys

import pytest

import app.main as _app_main
from app.services.access_control import AccessContext, require_access_context


def _authorized_analyst_context() -> AccessContext:
    return AccessContext(effective_role="ANALYST", max_conf_tier="RESTRICTED_EXPOSURE", authenticated=True)


_REAL_CREATE_APP = _app_main.create_app


def _wrapped_create_app():
    application = _REAL_CREATE_APP()
    application.dependency_overrides[require_access_context] = _authorized_analyst_context
    return application


@pytest.fixture(autouse=True)
def _inject_authorized_access(monkeypatch):
    """Inject an authorized ANALYST context into every app built by the pre-existing suites.

    The eight phase/alignment suites build their FastAPI app in heterogeneous ways — directly via
    `create_app()`, or through a shared helper (`tests.test_phase3_engine._make_isolated_env`) that
    binds `create_app` in its own module namespace. To cover all of them, we replace the `create_app`
    name wherever it is bound — in `app.main` and in every already-imported `tests.*` module — with a
    wrapper that installs the authorized `require_access_context` override (TEST-ONLY; production code
    is never touched). The security suite imports `create_app` under the alias `build_app`, so it has
    no `create_app` attribute here and is intentionally left on the real fail-closed dependency.
    """
    monkeypatch.setattr(_app_main, "create_app", _wrapped_create_app, raising=False)
    # Match purely by identity so BOTH the top-level collected test modules (pytest imports test files
    # as top-level names — there is no tests/__init__.py) and any package-path helper copies
    # (tests.test_phase3_engine) and app.main are covered. No module-name prefix filter.
    for _mod_name, mod in list(sys.modules.items()):
        if mod is None:
            continue
        if getattr(mod, "create_app", None) is _REAL_CREATE_APP:
            monkeypatch.setattr(mod, "create_app", _wrapped_create_app, raising=False)
    yield
