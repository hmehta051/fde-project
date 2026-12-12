"""Attendance facts. The percentage is computed here, never by the model."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from typing import Any

from ..formatting import pct, ratio_pct
from ..timeutil import fmt_date, fmt_dt, parse_ts
from .policies import PolicySet

# P present, L late (still present), E excused (counts as present), R earned via recording.
PRESENT_STATUSES = frozenset({"P", "L", "E", "R"})
_RECENT_SHOWN = 20


def _recent_row(row: dict[str, Any]) -> dict[str, Any]:
    start = parse_ts(row.get("starts_at"))
    note = None
    if row.get("lecture_status") == "cancelled":
        note = "cancelled, does not count"
    elif not row.get("is_mandatory"):
        note = "optional, does not count"
    entry = {
        "date": fmt_date(start),
        "title": row.get("lecture_title"),
        "status": row.get("status"),
    }
    if note:
        entry["note"] = note
    return entry


def build_attendance_facts(
    rows: list[dict[str, Any]] | None, policies: PolicySet, now: datetime
) -> dict[str, Any]:
    if policies.flag("attendance_tracked") is False:
        return {
            "tracked": False,
            "reason": policies.notes.get("attendance_tracked") or "Attendance is not tracked for this batch.",
        }
    if rows is None:
        return {"available": False}

    counted = [r for r in rows if r.get("is_mandatory") and r.get("lecture_status") == "completed"]
    present = [r for r in counted if r.get("status") in PRESENT_STATUSES]
    percent = ratio_pct(len(present), len(counted))
    required = policies.number("certificate_min_attendance_pct")

    facts: dict[str, Any] = {
        "tracked": True,
        "mandatory_classes_held": len(counted),
        "counted_as_present": len(present),
        "attendance_percent": pct(percent) if percent is not None else None,
        "status_counts": dict(sorted(Counter(r.get("status") for r in counted).items())),
        "legend": "P present, L late (counts as present), E excused (counts as present), "
        "R earned from recording (counts as present), A absent",
        "certificate_requirement_percent": pct(required) if required is not None else None,
    }
    if percent is not None and required is not None:
        facts["meets_certificate_requirement_so_far"] = percent >= required

    recording_counts = policies.flag("recording_counts_for_attendance")
    window = policies.number("recording_window_hours")
    absences = []
    for row in sorted(counted, key=lambda r: r.get("starts_at") or "", reverse=True):
        if row.get("status") != "A":
            continue
        entry: dict[str, Any] = {
            "date": fmt_date(parse_ts(row.get("starts_at"))),
            "title": row.get("lecture_title"),
        }
        ends = parse_ts(row.get("ends_at"))
        if recording_counts and window and ends:
            deadline = ends + timedelta(hours=window)
            if now <= deadline:
                entry["can_still_earn_by_recording_until"] = fmt_dt(deadline)
        absences.append(entry)
    facts["absences"] = absences[:10]
    facts["recording_can_earn_attendance"] = recording_counts

    recent = sorted(rows, key=lambda r: r.get("starts_at") or "", reverse=True)[:_RECENT_SHOWN]
    facts["recent_classes"] = [_recent_row(r) for r in recent]
    return facts
