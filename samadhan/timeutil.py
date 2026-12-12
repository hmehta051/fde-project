"""Time handling.

The customer's API labels timestamps with a trailing ``Z`` but they are IST wall-clock times:
announcements describe the same instants as "7:30 PM IST" and "10:00 AM IST" for values stored as
``19:30Z`` and ``10:00Z``. We therefore never convert them; we read them as naive IST datetimes
and compare them with the current IST wall clock.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

IST = timezone(timedelta(hours=5, minutes=30))


def now_ist() -> datetime:
    """Current IST wall-clock time as a naive datetime."""
    return datetime.now(IST).replace(tzinfo=None)


def parse_ts(value: Any) -> datetime | None:
    """Parse an API timestamp as naive IST wall-clock time. Returns None if unparseable."""
    if not value:
        return None
    text = str(value).strip().replace(" ", "T")
    if text.endswith(("Z", "z")):
        text = text[:-1]
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is not None:  # an explicit offset is trustworthy: normalise to IST
        parsed = parsed.astimezone(IST).replace(tzinfo=None)
    return parsed


def parse_date(value: Any) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return None


def fmt_date(value: date | datetime | None) -> str | None:
    """'Thu 24 Dec 2026'"""
    if value is None:
        return None
    return f"{value:%a} {value.day} {value:%b} {value.year}"


def fmt_time(value: datetime) -> str:
    """'7:30 PM'"""
    hour = value.hour % 12 or 12
    return f"{hour}:{value:%M} {'AM' if value.hour < 12 else 'PM'}"


def fmt_dt(value: datetime | None) -> str | None:
    """'Thu 24 Dec 2026, 7:30 PM IST'"""
    if value is None:
        return None
    return f"{fmt_date(value)}, {fmt_time(value)} IST"
