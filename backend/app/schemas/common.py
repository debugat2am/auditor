"""Shared schema types."""

from datetime import datetime, timezone
from typing import Annotated

from pydantic import AfterValidator


def as_utc(value: datetime) -> datetime:
    """SQLite returns naive datetimes that were written as UTC; make the offset explicit on the wire."""
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def utc_iso(value: datetime | None) -> str | None:
    return as_utc(value).isoformat() if value is not None else None


UtcDateTime = Annotated[datetime, AfterValidator(as_utc)]
