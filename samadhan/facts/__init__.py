"""Turns a raw :class:`~samadhan.support_api.Snapshot` into the facts the model is shown.

Everything that is arithmetic, date logic or policy resolution happens here, in plain code, so the
model only has to select and phrase facts. Staff-only fields and unreleased marks are removed first.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from ..sanitize import neutralize_text, redact_unreleased_scores, strip_internal
from ..support_api import Snapshot
from ..timeutil import fmt_date, fmt_dt, parse_date, parse_ts
from .assessments import build_assessment_facts
from .attendance import build_attendance_facts
from .fees import build_fee_facts
from .policies import PolicySet, resolve_policies
from .progress import build_progress_facts
from .schedule import build_schedule_facts

_ANNOUNCEMENTS_SHOWN = 12
_TICKETS_SHOWN = 10
_TICKET_BODY_CHARS = 700

_ISSUE_TEXT = {
    "fees": "Fee and installment details could not be loaded (the fee service is not responding).",
    "attendance": "Attendance records could not be loaded.",
    "progress": "Module progress could not be loaded.",
    "submissions": "Submissions and scores could not be loaded.",
    "exceptions": "Approved exceptions could not be loaded; deadlines may have been extended.",
    "tickets": "Support ticket history could not be loaded.",
    "student": "The student profile could not be loaded.",
    "batch": "Batch details could not be loaded.",
    "policies": "Batch policies could not be loaded.",
    "lectures": "The class schedule could not be loaded.",
    "assignments": "The assignment list could not be loaded.",
    "announcements": "Batch announcements could not be loaded.",
    "handbook": "The student handbook could not be loaded.",
}


def _batch_facts(batch: dict[str, Any] | None, policies: PolicySet, now: datetime) -> dict[str, Any]:
    if batch is None:
        return {"available": False}
    facts: dict[str, Any] = {
        "name": batch.get("name"),
        "code": batch.get("code"),
        "program": batch.get("program"),
        "mode": batch.get("mode"),
        "starts": fmt_date(parse_date(batch.get("start_date"))),
        "ends": fmt_date(parse_date(batch.get("end_date"))),
        "status": batch.get("status"),
    }
    start = parse_date(batch.get("start_date"))
    window = policies.int_("refund_window_days")
    if start is not None and window is not None:
        closes = start + timedelta(days=window)
        facts["refund_window"] = {
            "days_from_batch_start": window,
            "closes_on": fmt_date(closes),
            "still_open": now.date() <= closes,
            "decision_by": "Finance team (support cannot approve or promise refunds)",
        }
    return facts


def _ticket_facts(tickets: list[dict[str, Any]] | None) -> Any:
    if tickets is None:
        return {"available": False}
    shown = sorted(tickets, key=lambda t: t.get("created_at") or "", reverse=True)[:_TICKETS_SHOWN]
    result = []
    for ticket in shown:
        messages = [
            {
                "from": m.get("author_type"),
                "name": m.get("author_name"),
                "at": fmt_dt(parse_ts(m.get("created_at"))),
                "text": neutralize_text(m.get("body"))[:_TICKET_BODY_CHARS],
            }
            for m in ticket.get("messages") or []
        ]
        result.append(
            {
                "id": ticket.get("id"),
                "subject": ticket.get("subject"),
                "category": ticket.get("category"),
                "status": ticket.get("status"),
                "opened": fmt_dt(parse_ts(ticket.get("created_at"))),
                "resolved": fmt_dt(parse_ts(ticket.get("resolved_at"))),
                "messages": messages,
            }
        )
    return result


def _exception_facts(
    exceptions: list[dict[str, Any]] | None, assignments: list[dict[str, Any]] | None
) -> Any:
    if exceptions is None:
        return {"available": False}
    titles = {a.get("id"): a.get("title") for a in assignments or []}
    return [
        {
            "kind": e.get("kind"),
            "applies_to": titles.get(e.get("assignment_id")) or titles.get(e.get("lecture_id")),
            "new_due": fmt_dt(parse_ts(e.get("new_due_at"))),
            "granted_by": e.get("granted_by"),
            "granted_on": fmt_date(parse_ts(e.get("granted_at"))),
        }
        for e in exceptions
    ]


def _announcement_facts(announcements: list[dict[str, Any]] | None) -> Any:
    if announcements is None:
        return {"available": False}
    ordered = sorted(announcements, key=lambda a: a.get("published_at") or "", reverse=True)
    return [
        {
            "title": a.get("title"),
            "published": fmt_date(parse_ts(a.get("published_at"))),
            "pinned": bool(a.get("pinned")),
            "text": neutralize_text(a.get("body")),
        }
        for a in ordered[:_ANNOUNCEMENTS_SHOWN]
    ]


def build_facts(snapshot: Snapshot, now: datetime) -> dict[str, Any]:
    """Build the JSON-serialisable context for one student at ``now`` (naive IST)."""
    snap = Snapshot(**{**snapshot.__dict__})  # shallow copy; originals stay untouched (they are cached)
    for name in (
        "student",
        "fees",
        "attendance",
        "progress",
        "exceptions",
        "tickets",
        "batch",
        "policies",
        "lectures",
        "assignments",
        "announcements",
    ):
        setattr(snap, name, strip_internal(getattr(snapshot, name)))
    snap.submissions = redact_unreleased_scores(strip_internal(snapshot.submissions))

    session = snap.session
    policies = resolve_policies(snap.policies, now)

    student: dict[str, Any] = {
        "name": session.name,
        "roll_no": session.roll_no,
        "enrolment_status": session.enrolment_status,
    }
    if snap.student:
        if snap.student.get("status_reason"):
            student["status_reason"] = snap.student["status_reason"]
        if snap.student.get("status_changed_at"):
            student["status_changed"] = fmt_date(parse_ts(snap.student["status_changed_at"]))
        student["joined"] = fmt_date(parse_ts(snap.student.get("joined_at")))

    return {
        "now_ist": fmt_dt(now),
        "student": student,
        "batch": _batch_facts(snap.batch, policies, now),
        "policies": policies.as_facts() if snap.policies is not None else {"available": False},
        "fees": build_fee_facts(snap.fees, policies, now),
        "attendance": build_attendance_facts(snap.attendance, policies, now),
        "assignments_and_evaluations": build_assessment_facts(
            snap.assignments, snap.submissions, snap.exceptions, snap.announcements, policies, now
        ),
        "class_schedule": build_schedule_facts(snap.batch, snap.lectures, now),
        "module_progress": build_progress_facts(snap.progress, policies),
        "approved_exceptions": _exception_facts(snap.exceptions, snap.assignments),
        "announcements_newest_first": _announcement_facts(snap.announcements),
        "support_tickets": _ticket_facts(snap.tickets),
        "handbook": [{"title": a.get("title"), "text": a.get("body_md")} for a in (snap.handbook or [])],
        "data_issues": [_ISSUE_TEXT.get(name, f"{name} could not be loaded.") for name in snap.issues],
    }
