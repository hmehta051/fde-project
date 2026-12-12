"""Resolve the batch's versioned policy rows into the values in force *today*."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from ..timeutil import fmt_date, parse_ts

_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
_PURE_NUMBER = re.compile(r"^\s*-?\d+(?:\.\d+)?\s*%?\s*$")
_FLAGS = {"yes": True, "true": True, "no": False, "false": False}
_NUMERIC_SUFFIXES = ("_pct", "_days", "_hours", "_inr")


def _number(raw: Any) -> float | None:
    match = _NUMBER.search(str(raw))
    return float(match.group()) if match else None


def _display(key: str, raw: Any) -> Any:
    """Normalise inconsistent source formatting ('65%' vs '65', 'yes' vs 'Yes').

    Only values that are *purely* numeric are converted, so free text such as
    'Mon–Sat, 10:00–19:00 IST' (a ``*_hours`` key) is kept verbatim.
    """
    text = str(raw).strip()
    if text.lower() in _FLAGS:
        return _FLAGS[text.lower()]
    if key.endswith(_NUMERIC_SUFFIXES) and _PURE_NUMBER.match(text):
        number = float(_NUMBER.search(text).group())
        return int(number) if number == int(number) else number
    return text


@dataclass(frozen=True)
class PolicySet:
    """Policy values in force at ``now`` plus changes that are already scheduled."""

    values: dict[str, Any] = field(default_factory=dict)
    notes: dict[str, str] = field(default_factory=dict)
    scheduled: tuple[dict[str, Any], ...] = ()

    def get(self, key: str) -> Any:
        return self.values.get(key)

    def number(self, key: str) -> float | None:
        value = self.values.get(key)
        if isinstance(value, bool) or value is None:
            return None
        return float(value) if isinstance(value, (int, float)) else _number(value)

    def int_(self, key: str) -> int | None:
        number = self.number(key)
        return None if number is None else int(number)

    def flag(self, key: str) -> bool | None:
        value = self.values.get(key)
        return value if isinstance(value, bool) else None

    def as_facts(self) -> dict[str, Any]:
        facts: dict[str, Any] = {"in_force": dict(sorted(self.values.items()))}
        if self.notes:
            facts["notes"] = dict(sorted(self.notes.items()))
        if self.scheduled:
            facts["scheduled_changes"] = list(self.scheduled)
        return facts


def resolve_policies(rows: list[dict[str, Any]] | None, now: datetime) -> PolicySet:
    """Pick, per key, the newest row whose ``effective_from`` has passed; list future rows separately."""
    if not rows:
        return PolicySet()
    by_key: dict[str, list[tuple[datetime, dict[str, Any]]]] = {}
    for row in rows:
        key = row.get("policy_key")
        if not key:
            continue
        effective = parse_ts(row.get("effective_from")) or datetime.min
        by_key.setdefault(key, []).append((effective, row))

    values: dict[str, Any] = {}
    notes: dict[str, str] = {}
    scheduled: list[dict[str, Any]] = []
    for key, versions in by_key.items():
        versions.sort(key=lambda item: item[0])
        in_force = [v for v in versions if v[0] <= now]
        if in_force:
            row = in_force[-1][1]
            values[key] = _display(key, row.get("value"))
            if row.get("note"):
                notes[key] = str(row["note"])
        for effective, row in versions:
            if effective > now:
                scheduled.append(
                    {
                        "policy": key,
                        "new_value": _display(key, row.get("value")),
                        "effective_from": fmt_date(effective),
                        "note": row.get("note"),
                    }
                )
    scheduled.sort(key=lambda item: (item["effective_from"] or "", item["policy"]))
    return PolicySet(values=values, notes=notes, scheduled=tuple(scheduled))
