"""Live-class schedule and recordings."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from ..timeutil import fmt_dt, parse_ts

_UPCOMING_SHOWN = 6
_RECENT_SHOWN = 6
JOIN_LINK_OPENS_MINUTES_BEFORE = 15  # handbook "live-class-help"


def _class_view(row: dict[str, Any], *, with_join: bool = False) -> dict[str, Any]:
    view = {
        "title": row.get("title"),
        "type": row.get("kind"),
        "starts": fmt_dt(parse_ts(row.get("starts_at"))),
        "ends": fmt_dt(parse_ts(row.get("ends_at"))),
        "instructor": row.get("instructor"),
        "mandatory": row.get("is_mandatory"),
    }
    if with_join and row.get("join_url"):
        view["join_url"] = row["join_url"]
    return view


def build_schedule_facts(
    batch: dict[str, Any] | None, lectures: list[dict[str, Any]] | None, now: datetime
) -> dict[str, Any]:
    if batch and batch.get("mode") == "self_paced":
        return {
            "live_classes": False,
            "reason": "This batch is self-paced: there are no live classes. Learning is by modules.",
        }
    if lectures is None:
        return {"available": False}

    def starts(row: dict[str, Any]) -> datetime:
        return parse_ts(row.get("starts_at")) or datetime.max

    def ends(row: dict[str, Any]) -> datetime:
        return parse_ts(row.get("ends_at")) or datetime.min

    upcoming = sorted((r for r in lectures if r.get("status") == "scheduled" and ends(r) > now), key=starts)
    in_progress = [r for r in upcoming if starts(r) <= now]
    cancelled = sorted((r for r in lectures if r.get("status") == "cancelled"), key=starts, reverse=True)
    completed = sorted(
        (r for r in lectures if r.get("status") == "completed" and r.get("recording_url")),
        key=starts,
        reverse=True,
    )

    facts: dict[str, Any] = {
        "live_classes": True,
        "join_link_opens_minutes_before": JOIN_LINK_OPENS_MINUTES_BEFORE,
        "next_class": _class_view(upcoming[0], with_join=True) if upcoming else None,
        "happening_now": [_class_view(r, with_join=True) for r in in_progress],
        "upcoming_classes": [_class_view(r) for r in upcoming[:_UPCOMING_SHOWN]],
        "cancelled_classes": [
            _class_view(r) | {"note": "cancelled; does not count toward attendance"} for r in cancelled[:3]
        ],
    }
    next_mandatory = next((r for r in upcoming if r.get("is_mandatory")), None)
    if next_mandatory is not None and next_mandatory is not (upcoming[0] if upcoming else None):
        facts["next_mandatory_class"] = _class_view(next_mandatory, with_join=True)

    recordings = []
    for row in completed[:_RECENT_SHOWN]:
        available_at = parse_ts(row.get("recording_available_at"))
        recordings.append(
            {
                "title": row.get("title"),
                "class_held": fmt_dt(parse_ts(row.get("starts_at"))),
                "recording_url": row.get("recording_url"),
                "recording_ready": available_at is None or available_at <= now,
            }
        )
    facts["recent_recordings"] = recordings
    return facts
