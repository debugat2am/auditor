"""Resolve reviewer authority from a server-configured, per-person credential."""

from hashlib import sha256
from secrets import compare_digest

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import settings

bearer = HTTPBearer(auto_error=False)


def require_reviewer(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> str:
    if not settings.REVIEWER_TOKEN_HASHES:
        raise HTTPException(503, "Configure reviewer credentials on the backend to enable review actions.")
    if credentials:
        # Pasted tokens often carry stray whitespace or line breaks; they are never part of a token.
        token = "".join(credentials.credentials.split())
        digest = sha256(token.encode()).hexdigest()
        for reviewer, expected in settings.REVIEWER_TOKEN_HASHES.items():
            if compare_digest(digest, expected):
                return reviewer
    raise HTTPException(401, "Enter a valid reviewer token.", headers={"WWW-Authenticate": "Bearer"})
