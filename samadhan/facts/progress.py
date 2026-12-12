"""Module progress for self-paced programs."""

from __future__ import annotations

import math
from statistics import mean
from typing import Any

from ..formatting import pct, ratio_pct
from .policies import PolicySet


def build_progress_facts(modules: list[dict[str, Any]] | None, policies: PolicySet) -> dict[str, Any]:
    if modules is None:
        return {"available": False}
    if not modules:
        return {"applicable": False, "reason": "This batch does not track module progress."}

    ordered = sorted(modules, key=lambda m: m.get("seq", 0))
    completed = [m for m in ordered if m.get("status") == "completed"]
    in_progress = [m for m in ordered if m.get("status") == "in_progress"]
    total = len(ordered)
    quiz_scores = [m["quiz_score_pct"] for m in completed if m.get("quiz_score_pct") is not None]
    quiz_average = mean(quiz_scores) if quiz_scores else None
    required_modules = policies.number("certificate_min_module_completion_pct")
    required_quiz = policies.number("certificate_min_avg_quiz_pct")

    facts: dict[str, Any] = {
        "modules_completed": len(completed),
        "modules_total": total,
        "completion_percent": pct(ratio_pct(len(completed), total) or 0),
        "in_progress": [f"Module {m['seq']} ({m['module_title']})" for m in in_progress],
        "next_not_started": next(
            (f"Module {m['seq']} ({m['module_title']})" for m in ordered if m.get("status") == "not_started"),
            None,
        ),
        "average_quiz_percent": pct(quiz_average) if quiz_average is not None else None,
        "modules": [
            {
                "number": m["seq"],
                "title": m["module_title"],
                "status": m["status"],
                **({"quiz_percent": m["quiz_score_pct"]} if m.get("quiz_score_pct") is not None else {}),
            }
            for m in ordered
        ],
        "certificate_requirements": {
            "module_completion_percent": pct(required_modules) if required_modules is not None else None,
            "average_quiz_percent": pct(required_quiz) if required_quiz is not None else None,
        },
    }
    if required_modules is not None:
        needed = math.ceil(required_modules / 100 * total)
        facts["modules_needed_for_certificate"] = needed
        facts["modules_still_to_complete_for_certificate"] = max(needed - len(completed), 0)
    if quiz_average is not None and required_quiz is not None:
        facts["quiz_average_meets_requirement_so_far"] = quiz_average >= required_quiz
    facts["unlock_order_note"] = "Modules unlock in order; the Final Assessment opens after the Mini Project."
    return facts
