from hashlib import sha256

import pytest

from app.config import settings


@pytest.fixture
def reviewer_headers(monkeypatch):
    token = "synthetic-test-credential"
    monkeypatch.setattr(settings, "REVIEWER_TOKEN_HASHES", {"reviewer_test": sha256(token.encode()).hexdigest()})
    return {"Authorization": f"Bearer {token}"}
