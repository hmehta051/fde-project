"""Number formatting used in facts so the model quotes figures exactly as students expect."""

from __future__ import annotations


def inr(amount: int | float) -> str:
    """Indian digit grouping: 6250 -> '₹6,250', 150000 -> '₹1,50,000'."""
    digits = str(int(round(amount)))
    sign = "-" if digits.startswith("-") else ""
    digits = digits.lstrip("-")
    if len(digits) <= 3:
        return f"₹{sign}{digits}"
    head, tail = digits[:-3], digits[-3:]
    groups: list[str] = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return f"₹{sign}{','.join(groups + [tail])}"


def pct(value: float) -> str:
    """84.0 -> '84%', 88.372 -> '88.4%'."""
    return f"{round(value, 1):g}%"


def ratio_pct(numerator: float, denominator: float) -> float | None:
    if not denominator:
        return None
    return round(numerator / denominator * 100, 1)
