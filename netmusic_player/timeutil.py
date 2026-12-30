"""UTC timestamp helpers.

All persisted and API timestamps use UTC ISO 8601 with second precision and a
trailing `Z`: ``YYYY-MM-DDTHH:MM:SSZ```.
"""

from __future__ import annotations

from datetime import datetime, timezone

ISO_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def utcnow() -> datetime:
    """Return the current time as a timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    """Format a datetime as `YYYY-MM-DDTHH:MM:SSZ` in UTC.

    Naive datetimes are treated as UTC.
    """
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime(ISO_FORMAT)


def utc_now_iso() -> str:
    """Return the current UTC time formatted with `iso()`."""
    return iso(utcnow())


def parse_iso(value: str) -> datetime:
    """Parse a `YYYY-MM-DDTHH:MM:SSZ` timestamp into an aware UTC datetime."""
    if not isinstance(value, str):
        raise ValueError(f"invalid ISO timestamp: {value!r}")
    try:
        return datetime.strptime(value, ISO_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise ValueError(f"invalid ISO timestamp: {value!r}") from exc
