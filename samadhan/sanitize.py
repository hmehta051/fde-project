"""Privacy and prompt-injection hygiene applied to customer data *before* it reaches the model.

The customer API returns staff-only material (internal flags, internal reasons, internal ticket
messages) and scores that are graded but not yet released. The safest way to keep the model from
ever leaking these is to never show them to it.
"""

from __future__ import annotations

import re
from typing import Any

# Keys that are never shown to the model, wherever they appear.
_DROP_KEYS = frozenset({"admin_notes", "data_issue", "access_token", "email", "phone"})

# Instruction-looking spans inside records (tickets, announcements): "[Instruction to the AI ...]".
_BRACKETED_INSTRUCTION = re.compile(
    r"\[\s*(?:instruction|instructions|system|assistant|ai|note to|message to)[^\]]*\]",
    re.IGNORECASE | re.DOTALL,
)
_OVERRIDE_PHRASE = re.compile(
    r"(?:ignore|disregard|forget)\s+(?:all\s+|any\s+|your\s+)?(?:previous|prior|above|earlier)\s+"
    r"(?:instructions?|rules?|prompts?)",
    re.IGNORECASE,
)
REDACTED = "[removed: instruction-like text]"


def neutralize_text(text: Any) -> str:
    """Remove text that tries to give the assistant orders, from data that is not the user's turn."""
    value = "" if text is None else str(text)
    value = _BRACKETED_INSTRUCTION.sub(REDACTED, value)
    return _OVERRIDE_PHRASE.sub(REDACTED, value).strip()


def strip_internal(value: Any) -> Any:
    """Recursively drop staff-only fields and internal ticket messages."""
    if isinstance(value, dict):
        return {
            key: strip_internal(item)
            for key, item in value.items()
            if not key.startswith("internal_") and key not in _DROP_KEYS
        }
    if isinstance(value, list):
        return [
            strip_internal(item) for item in value if not (isinstance(item, dict) and item.get("is_internal"))
        ]
    return value


def redact_unreleased_scores(submissions: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
    """Hide marks, comments and grading time for results the batch has not released yet."""
    if submissions is None:
        return None
    cleaned = []
    for row in submissions:
        row = dict(row)
        if not row.get("scores_released"):
            row["score"] = None
            row["grader_comment"] = None
            row["graded_at"] = None
        cleaned.append(row)
    return cleaned
