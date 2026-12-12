"""Assignments and evaluations: effective deadlines, released scores, and certificate progress."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from statistics import mean
from typing import Any

from ..formatting import pct, ratio_pct
from ..timeutil import fmt_date, fmt_dt, parse_ts
from .policies import PolicySet

RECHECK_WINDOW_DAYS = 3  # handbook "evaluations": a re-check may be requested within 3 days of release

_LABEL = re.compile(r"\b(evaluation|assignment|milestone)\s*(\d+)\b", re.IGNORECASE)
_LATE_WINDOW = re.compile(r"up to\s+(\d+)\s*(hour|day)s?", re.IGNORECASE)
_PENALTY = re.compile(r"(\d+)\s*%")


def _labels(text: str) -> set[tuple[str, str]]:
    return {(m.group(1).lower(), m.group(2)) for m in _LABEL.finditer(text or "")}


def _late_window(policy_text: Any) -> tuple[timedelta | None, str | None]:
    """Parse e.g. 'Accepted up to 48 hours after the deadline with a 20% penalty'."""
    text = str(policy_text or "")
    window = _LATE_WINDOW.search(text)
    penalty = _PENALTY.search(text)
    delta = None
    if window:
        amount = int(window.group(1))
        delta = timedelta(hours=amount) if window.group(2).lower() == "hour" else timedelta(days=amount)
    return delta, (f"{penalty.group(1)}%" if penalty else None)


def _state(sub: dict[str, Any] | None, due: datetime | None, now: datetime) -> str:
    status = (sub or {}).get("status", "not_submitted")
    if status == "graded":
        return "result_released" if sub.get("scores_released") else "graded_result_not_released_yet"
    if status == "submitted":
        return "submitted_awaiting_grading"
    if status == "missed":
        return "missed"
    if due is not None and due < now:
        return "overdue_not_submitted"
    return "open_not_submitted"


def build_assessment_facts(
    assignments: list[dict[str, Any]] | None,
    submissions: list[dict[str, Any]] | None,
    exceptions: list[dict[str, Any]] | None,
    announcements: list[dict[str, Any]] | None,
    policies: PolicySet,
    now: datetime,
) -> dict[str, Any]:
    if assignments is None or submissions is None:
        return {"available": False}
    if not assignments:
        return {"applicable": False, "reason": "This batch has no assignments or evaluations."}

    subs = {s.get("assignment_id"): s for s in submissions}
    extensions = {
        e.get("assignment_id"): e
        for e in (exceptions or [])
        if e.get("kind") == "deadline_extension" and e.get("assignment_id")
    }
    announcement_labels = [
        (a, _labels(f"{a.get('title', '')} {a.get('body', '')}")) for a in (announcements or [])
    ]
    late_delta, late_penalty = _late_window(policies.get("late_submission_policy"))
    release_days = policies.int_("scores_release_days")

    items: list[dict[str, Any]] = []
    for assignment in sorted(assignments, key=lambda a: a.get("due_at") or ""):
        sub = subs.get(assignment["id"])
        original_due = parse_ts(assignment.get("due_at"))
        due = original_due
        item: dict[str, Any] = {
            "title": assignment.get("title"),
            "kind": assignment.get("kind"),
            "mandatory": assignment.get("is_mandatory"),
            "max_score": assignment.get("max_score"),
        }
        extension = extensions.get(assignment["id"])
        if extension and parse_ts(extension.get("new_due_at")):
            due = parse_ts(extension["new_due_at"])
            item["original_due"] = fmt_dt(original_due)
            item["extension_approved"] = True
        item["due"] = fmt_dt(due)
        state = _state(sub, due, now)
        item["state"] = state

        if sub and sub.get("status") in {"graded", "submitted"}:
            item["submitted_on"] = fmt_dt(parse_ts(sub.get("submitted_at")))
            item["submitted_late"] = bool(sub.get("is_late"))
        if state == "result_released":
            score, maximum = sub.get("score"), assignment.get("max_score")
            item["score"] = score
            item["percent"] = ratio_pct(score, maximum) if score is not None else None
            released = parse_ts(sub.get("released_at"))
            if released:
                item["released_on"] = fmt_date(released)
                recheck_until = released + timedelta(days=RECHECK_WINDOW_DAYS)
                item["recheck_requestable_until"] = fmt_date(recheck_until)
                item["recheck_window_open"] = now.date() <= recheck_until.date()
            if sub.get("grader_comment"):
                item["grader_comment"] = sub["grader_comment"]
        if state in {"graded_result_not_released_yet", "submitted_awaiting_grading"} and due and release_days:
            item["result_expected_by"] = fmt_date(due + timedelta(days=release_days))
        if state == "overdue_not_submitted" and due and late_delta is not None:
            item["late_submission_possible_until"] = fmt_dt(due + late_delta)
            item["late_submission_open_now"] = now <= due + late_delta
            if late_penalty:
                item["late_penalty"] = late_penalty
        if state == "open_not_submitted" and due:
            item["days_left"] = (due.date() - now.date()).days

        related = [
            {"title": a.get("title"), "published": fmt_date(parse_ts(a.get("published_at")))}
            for a, labels in announcement_labels
            if labels & _labels(str(assignment.get("title", "")))
        ]
        if related:
            item["see_announcements"] = related
        items.append(item)

    evaluations = [i for i in items if i["kind"] == "evaluation"]
    released = [i for i in evaluations if i["state"] == "result_released" and i.get("percent") is not None]
    required = policies.number("certificate_min_avg_evaluation_pct")
    average = mean(i["percent"] for i in released) if released else None
    summary: dict[str, Any] = {
        "released_results": [
            {
                "title": i["title"],
                "score": i["score"],
                "max_score": i["max_score"],
                "percent": pct(i["percent"]),
            }
            for i in released
        ],
        "average_of_released_percent": pct(average) if average is not None else None,
        "required_average_percent": pct(required) if required is not None else None,
        "not_yet_released": [
            i["title"]
            for i in evaluations
            if i["state"] in {"graded_result_not_released_yet", "submitted_awaiting_grading"}
        ],
        "upcoming": [
            {"title": i["title"], "due": i["due"]} for i in evaluations if i["state"] == "open_not_submitted"
        ],
    }
    if average is not None and required is not None:
        summary["meets_requirement_so_far"] = average >= required

    return {
        "items": items,
        "evaluations": summary,
        "needs_attention": [
            {"title": i["title"], "due": i["due"], "state": i["state"]}
            for i in items
            if i["state"] in {"missed", "overdue_not_submitted"}
        ],
        "extensions_could_not_be_loaded": exceptions is None,
    }
