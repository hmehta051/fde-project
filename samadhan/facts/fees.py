"""Fee and EMI facts: what is next, what is overdue, and what a late payment would trigger."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from ..formatting import inr
from ..timeutil import fmt_date, parse_date
from .policies import PolicySet

_UPCOMING_SHOWN = 3
PAYMENT_REFLECT_HOURS = 48  # handbook "fees": payments can take up to 48 hours to reflect


def _installment_view(item: dict[str, Any], due: date | None) -> dict[str, Any]:
    return {
        "number": item.get("seq"),
        "amount": inr(item.get("amount_inr", 0)),
        "due_date": fmt_date(due),
        "status": item.get("status"),
    }


def build_fee_facts(fees: dict[str, Any] | None, policies: PolicySet, now: datetime) -> dict[str, Any]:
    if fees is None:
        return {"available": False}

    today = now.date()
    grace = policies.int_("emi_grace_days")
    late_fee = policies.int_("emi_late_fee_inr")
    pause_after = policies.int_("access_pause_after_overdue_days")

    installments = sorted(fees.get("installments") or [], key=lambda i: i.get("seq", 0))
    paid = [i for i in installments if i.get("status") == "paid"]
    unpaid = [i for i in installments if i.get("status") != "paid"]
    total = fees.get("total_fee_inr") or 0
    paid_total = fees.get("paid_inr") or 0

    facts: dict[str, Any] = {
        "available": True,
        "plan": fees.get("plan"),
        "account_status": fees.get("status"),
        "total_fee": inr(total),
        "paid_so_far": inr(paid_total),
        "outstanding": inr(max(total - paid_total, 0)),
        "installments_paid": len(paid),
        "installments_total": len(installments),
        "rules": {
            "grace_days": grace,
            "late_fee": inr(late_fee) if late_fee is not None else None,
            "access_paused_when_overdue_by_more_than_days": pause_after,
            "payments_can_take_hours_to_reflect": PAYMENT_REFLECT_HOURS,
        },
    }

    if paid:
        last = paid[-1]
        facts["last_payment"] = {
            "installment": last.get("seq"),
            "amount": inr(last.get("amount_inr", 0)),
            "paid_on": fmt_date(parse_date(last.get("paid_at"))),
        }

    overdue = []
    for item in unpaid:
        due = parse_date(item.get("due_date"))
        if due is None or due >= today:
            continue
        days = (today - due).days
        entry = _installment_view(item, due) | {"days_overdue": days}
        if grace is not None:
            entry["late_fee_applies"] = days > grace
            if late_fee is not None and days > grace:
                entry["late_fee_amount"] = inr(late_fee)
        if pause_after is not None:
            entry["access_pause_risk"] = days > pause_after
        overdue.append(entry)
    facts["overdue_installments"] = overdue

    if not unpaid:
        facts["next_installment"] = None
        facts["note"] = "All installments are paid."
        return facts

    nxt = unpaid[0]
    due = parse_date(nxt.get("due_date"))
    next_view = _installment_view(nxt, due)
    if due is not None:
        next_view["days_until_due"] = (due - today).days
        outlook: dict[str, Any] = {}
        if grace is not None:
            outlook["no_late_fee_if_paid_by"] = fmt_date(due + timedelta(days=grace))
            if late_fee is not None:
                outlook["late_fee_if_paid_after_that"] = inr(late_fee)
        if pause_after is not None:
            outlook["access_paused_if_still_unpaid_after"] = fmt_date(due + timedelta(days=pause_after))
        next_view["if_paid_late"] = outlook
    facts["next_installment"] = next_view

    following = unpaid[1 : 1 + _UPCOMING_SHOWN]
    facts["following_installments"] = [_installment_view(i, parse_date(i.get("due_date"))) for i in following]
    facts["remaining_installments"] = len(unpaid)
    final_due = parse_date(unpaid[-1].get("due_date"))
    facts["final_installment_due"] = fmt_date(final_due)
    return facts
