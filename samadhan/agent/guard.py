"""Validation of model output, and safe fallbacks. The contract is honoured even when the model is not."""

from __future__ import annotations

import json
import re
from typing import Any

from ..models import Action, Decision, SessionInfo

MAX_REPLY_CHARS = 2000
MAX_SUMMARY_CHARS = 1500

_ACTION_ALIASES = {
    "answered": Action.ANSWERED,
    "answer": Action.ANSWERED,
    "resolved": Action.ANSWERED,
    "clarify": Action.CLARIFY,
    "clarification": Action.CLARIFY,
    "clarifying": Action.CLARIFY,
    "handoff": Action.HANDOFF,
    "hand_off": Action.HANDOFF,
    "hand-off": Action.HANDOFF,
    "hand off": Action.HANDOFF,
    "escalate": Action.HANDOFF,
    "escalated": Action.HANDOFF,
}

# Credentials must never appear in anything shown to a student or staff.
_SECRET = re.compile(r"\b(?:stu|fde|sk-or|sk)[-_][A-Za-z0-9_-]{16,}\b")

FALLBACK_REPLY = (
    "Sorry, I'm having trouble looking this up right now. I've passed your message to the "
    "support team so they can help you directly."
)


class InvalidModelOutput(ValueError):
    """The model's output could not be turned into a valid decision."""


def redact_secrets(text: str) -> str:
    return _SECRET.sub("[redacted]", text)


def _extract_json(raw: str) -> dict[str, Any]:
    text = raw.strip()
    fenced = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.DOTALL | re.IGNORECASE)
    if fenced:
        text = fenced.group(1)
    for candidate in (text, text[text.find("{") : text.rfind("}") + 1] if "{" in text else ""):
        if not candidate:
            continue
        try:
            parsed = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(parsed, dict):
            return parsed
    raise InvalidModelOutput("output is not a JSON object")


def parse_decision(raw: str) -> Decision:
    """Parse and validate the model's JSON. Raises :class:`InvalidModelOutput` if unusable."""
    data = _extract_json(raw or "")
    action_raw = str(data.get("action", "")).strip().lower()
    action = _ACTION_ALIASES.get(action_raw)
    if action is None:
        raise InvalidModelOutput(f"unknown action {action_raw!r}")
    reply = data.get("reply")
    if not isinstance(reply, str) or not reply.strip():
        raise InvalidModelOutput("missing reply")
    summary = data.get("handoff_summary")
    return Decision(
        reply=redact_secrets(reply.strip())[:MAX_REPLY_CHARS],
        action=action,
        handoff_summary=redact_secrets(summary.strip())[:MAX_SUMMARY_CHARS]
        if isinstance(summary, str)
        else "",
        reasoning=str(data.get("reasoning") or "")[:500],
    )


def synthesize_summary(session: SessionInfo | None, message: str, note: str = "") -> str:
    """A minimal but useful staff note, used when the model did not provide one."""
    who = (
        f"{session.name} ({session.roll_no}, batch {session.batch_code})"
        if session
        else "An unverified student"
    )
    text = f'{who} asked: "{message[:400]}".'
    if note:
        text += f" {note}"
    return text + " Needs a staff review."


def finalize(decision: Decision, session: SessionInfo | None, message: str) -> Decision:
    """Enforce contract invariants: a handoff always carries a summary; other actions carry none."""
    if decision.action is Action.HANDOFF:
        summary = decision.handoff_summary or synthesize_summary(session, message)
        return Decision(decision.reply, Action.HANDOFF, summary, decision.reasoning)
    return Decision(decision.reply, decision.action, "", decision.reasoning)


def fallback_decision(session: SessionInfo | None, message: str, reason: str) -> Decision:
    """Used when no valid model output can be obtained in time. Never fabricates an answer."""
    return Decision(
        reply=FALLBACK_REPLY,
        action=Action.HANDOFF,
        handoff_summary=synthesize_summary(
            session, message, f"The assistant could not produce an answer automatically ({reason})."
        ),
        reasoning=reason,
    )
