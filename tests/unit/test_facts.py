"""Business-rule tests for the deterministic facts layer, one class per domain."""

import json
from datetime import datetime, timedelta

import pytest

from samadhan.facts import build_facts
from samadhan.facts.assessments import build_assessment_facts
from samadhan.facts.attendance import build_attendance_facts
from samadhan.facts.fees import build_fee_facts
from samadhan.facts.policies import PolicySet, resolve_policies
from samadhan.facts.progress import build_progress_facts
from samadhan.facts.schedule import build_schedule_facts
from tests.support_fake import ADVAIT, KABEER, NOW, SAANVI, load_snapshot


def policies_for(student, now=NOW):
    return resolve_policies(load_snapshot(student).policies, now)


# --------------------------------------------------------------------------- fees
class TestFees:
    def test_next_emi_and_late_payment_outlook_for_advait(self):
        snap = load_snapshot(ADVAIT)
        facts = build_fee_facts(snap.fees, policies_for(ADVAIT), NOW)
        nxt = facts["next_installment"]
        assert (nxt["amount"], nxt["due_date"]) == ("₹6,250", "Thu 24 Dec 2026")
        assert nxt["days_until_due"] == 12
        # 7-day grace: paying 3 days late is free; the fee starts after Thu 31 Dec.
        assert nxt["if_paid_late"]["no_late_fee_if_paid_by"] == "Thu 31 Dec 2026"
        assert nxt["if_paid_late"]["late_fee_if_paid_after_that"] == "₹500"
        assert nxt["if_paid_late"]["access_paused_if_still_unpaid_after"] == "Fri 8 Jan 2027"
        assert facts["overdue_installments"] == []
        assert (facts["installments_paid"], facts["installments_total"], facts["remaining_installments"]) == (
            3,
            24,
            21,
        )
        assert facts["total_fee"] == "₹1,50,000" and facts["outstanding"] == "₹1,31,250"

    def test_fully_paid_upfront_plan(self):
        snap = load_snapshot(KABEER)
        facts = build_fee_facts(snap.fees, PolicySet(), NOW)
        assert facts["next_installment"] is None
        assert facts["outstanding"] == "₹0" and facts["total_fee"] == "₹25,000"

    def test_unavailable_fee_service_is_reported_not_guessed(self):
        assert build_fee_facts(None, PolicySet(), NOW) == {"available": False}

    @pytest.mark.parametrize(
        ("days_overdue", "late_fee", "pause_risk"),
        [(1, False, False), (7, False, False), (8, True, False), (15, True, False), (16, True, True)],
    )
    def test_overdue_boundaries_use_batch_policy(self, days_overdue, late_fee, pause_risk):
        due = (NOW - timedelta(days=days_overdue)).date().isoformat()
        fees = {
            "plan": "emi",
            "status": "overdue",
            "total_fee_inr": 12500,
            "paid_inr": 0,
            "installments": [
                {"seq": 1, "amount_inr": 6250, "late_fee_inr": 0, "due_date": due, "status": "overdue"},
                {
                    "seq": 2,
                    "amount_inr": 6250,
                    "late_fee_inr": 0,
                    "due_date": "2027-02-01",
                    "status": "upcoming",
                },
            ],
        }
        facts = build_fee_facts(fees, policies_for(ADVAIT), NOW)
        (overdue,) = facts["overdue_installments"]
        assert overdue["days_overdue"] == days_overdue
        assert overdue["late_fee_applies"] is late_fee
        assert overdue["access_pause_risk"] is pause_risk
        assert facts["next_installment"]["number"] == 1  # the overdue one is what to pay next

    def test_part_time_batch_uses_its_own_grace_period(self):
        saanvi = policies_for(SAANVI)
        fees = {
            "plan": "emi",
            "status": "on_track",
            "total_fee_inr": 6000,
            "paid_inr": 0,
            "installments": [{"seq": 1, "amount_inr": 3000, "due_date": "2026-12-20", "status": "due"}],
        }
        outlook = build_fee_facts(fees, saanvi, NOW)["next_installment"]["if_paid_late"]
        assert outlook["no_late_fee_if_paid_by"] == "Fri 25 Dec 2026"  # 5-day grace, not 7
        assert outlook["late_fee_if_paid_after_that"] == "₹300"


# --------------------------------------------------------------------------- attendance
class TestAttendance:
    def test_percentage_counts_only_mandatory_completed_classes(self):
        snap = load_snapshot(ADVAIT)
        facts = build_attendance_facts(snap.attendance, policies_for(ADVAIT), NOW)
        # 50 rows - 5 optional - 1 cancelled... leaves 43 mandatory classes held; 38 present (P/L/R).
        assert facts["mandatory_classes_held"] == 43
        assert facts["counted_as_present"] == 38
        assert facts["attendance_percent"] == "88.4%"
        assert facts["status_counts"] == {"A": 5, "L": 2, "P": 33, "R": 3}
        assert facts["certificate_requirement_percent"] == "75%"
        assert facts["meets_certificate_requirement_so_far"] is True

    def test_excused_counts_as_present(self):
        rows = [
            {
                "is_mandatory": True,
                "lecture_status": "completed",
                "status": "E",
                "starts_at": "2026-12-01T10:00:00Z",
            },
            {
                "is_mandatory": True,
                "lecture_status": "completed",
                "status": "A",
                "starts_at": "2026-12-02T10:00:00Z",
            },
        ]
        facts = build_attendance_facts(rows, PolicySet(), NOW)
        assert facts["attendance_percent"] == "50%"

    def test_recent_absence_can_still_be_recovered_from_recording(self):
        snap = load_snapshot(ADVAIT)
        facts = build_attendance_facts(snap.attendance, policies_for(ADVAIT), NOW)
        by_date = {a["date"]: a for a in facts["absences"]}
        assert "can_still_earn_by_recording_until" in by_date["Thu 10 Dec 2026"]  # 72h window still open
        assert "can_still_earn_by_recording_until" not in by_date["Thu 3 Dec 2026"]  # window closed

    def test_part_time_batch_cannot_use_recordings(self):
        snap = load_snapshot(SAANVI)
        facts = build_attendance_facts(snap.attendance, policies_for(SAANVI), NOW)
        assert facts["recording_can_earn_attendance"] is False
        assert all("can_still_earn_by_recording_until" not in a for a in facts["absences"])
        assert facts["attendance_percent"] == "75%" and facts["certificate_requirement_percent"] == "65%"

    def test_self_paced_batch_has_no_attendance(self):
        snap = load_snapshot(KABEER)
        facts = build_attendance_facts(snap.attendance, policies_for(KABEER), NOW)
        assert facts["tracked"] is False

    def test_missing_source_is_flagged(self):
        assert build_attendance_facts(None, PolicySet(), NOW) == {"available": False}


# --------------------------------------------------------------------------- assessments
def assessment_facts(student, now=NOW, **overrides):
    snap = load_snapshot(student, **overrides)
    return build_assessment_facts(
        snap.assignments,
        snap.submissions,
        snap.exceptions,
        snap.announcements,
        policies_for(student, now),
        now,
    )


def item(facts, title_prefix):
    return next(i for i in facts["items"] if i["title"].startswith(title_prefix))


class TestAssessments:
    def test_only_released_results_are_listed(self):
        from samadhan.sanitize import redact_unreleased_scores

        snap = load_snapshot(ADVAIT, submissions=redact_unreleased_scores(load_snapshot(ADVAIT).submissions))
        facts = build_assessment_facts(
            snap.assignments, snap.submissions, snap.exceptions, snap.announcements, policies_for(ADVAIT), NOW
        )
        released = facts["evaluations"]["released_results"]
        assert [(r["title"][:12], r["score"], r["percent"]) for r in released] == [
            ("Evaluation 1", 39, "78%"),
            ("Evaluation 2", 42, "84%"),
        ]
        assert facts["evaluations"]["average_of_released_percent"] == "81%"
        assert facts["evaluations"]["meets_requirement_so_far"] is True
        assert set(facts["evaluations"]["not_yet_released"]) == {
            "Evaluation 3 — Node.js & Express",
            "Evaluation 4 — React",
        }

    def test_graded_but_unreleased_result_exposes_no_marks_and_gives_expected_date(self):
        from samadhan.sanitize import redact_unreleased_scores

        snap = load_snapshot(ADVAIT)
        facts = build_assessment_facts(
            snap.assignments,
            redact_unreleased_scores(snap.submissions),
            snap.exceptions,
            snap.announcements,
            policies_for(ADVAIT),
            NOW,
        )
        eval3 = item(facts, "Evaluation 3")
        assert eval3["state"] == "graded_result_not_released_yet"
        assert "score" not in eval3 and "percent" not in eval3
        assert eval3["result_expected_by"] == "Sun 13 Dec 2026"  # evaluation date + 5 release days

    def test_approved_extension_replaces_deadline(self):
        a7 = item(assessment_facts(ADVAIT), "Assignment 7")
        assert a7["due"] == "Tue 15 Dec 2026, 11:59 PM IST"
        assert a7["original_due"] == "Sun 13 Dec 2026, 11:59 PM IST"
        assert a7["extension_approved"] is True

    def test_announcement_is_linked_to_the_rescheduled_evaluation(self):
        eval5 = item(assessment_facts(ADVAIT), "Evaluation 5")
        assert [a["title"] for a in eval5["see_announcements"]] == ["Evaluation 5 (DSA) rescheduled"]

    def test_late_submission_window_follows_batch_policy(self):
        # Advait's batch accepts work up to 48h late with a 20% penalty. A7 (extended) was due Tue 15 Dec 11:59 PM.
        facts = assessment_facts(ADVAIT, now=datetime(2026, 12, 16, 12, 0))
        a7 = item(facts, "Assignment 7")
        assert a7["state"] == "overdue_not_submitted"
        assert a7["late_submission_open_now"] is True and a7["late_penalty"] == "20%"
        assert a7["late_submission_possible_until"] == "Thu 17 Dec 2026, 11:59 PM IST"
        later = item(assessment_facts(ADVAIT, now=datetime(2026, 12, 18, 9, 0)), "Assignment 7")
        assert later["late_submission_open_now"] is False

    def test_batch_that_forbids_late_work_reports_no_window(self):
        saanvi_now = datetime(2026, 12, 21, 12, 0)  # Evaluation 2 (SQL) due 20 Dec, not submitted
        facts = assessment_facts(SAANVI, now=saanvi_now)
        assert item(facts, "Evaluation 2")["state"] == "overdue_not_submitted"
        assert "late_submission_possible_until" not in item(facts, "Evaluation 2")

    def test_missed_work_is_surfaced(self):
        needs = assessment_facts(ADVAIT)["needs_attention"]
        assert [n["title"] for n in needs] == ["Assignment 3: Events & Event Delegation"]

    def test_recheck_window_is_computed_for_released_results(self):
        saanvi = assessment_facts(SAANVI)
        eval1 = item(saanvi, "Evaluation 1")
        assert eval1["state"] == "result_released" and isinstance(eval1["recheck_window_open"], bool)

    def test_batch_without_assessments(self):
        facts = assessment_facts(KABEER)
        assert facts["applicable"] is False

    def test_unavailable_sources(self):
        assert build_assessment_facts(None, [], [], [], PolicySet(), NOW) == {"available": False}


# --------------------------------------------------------------------------- schedule & progress
class TestSchedule:
    def facts(self, now, student=ADVAIT):
        snap = load_snapshot(student)
        return build_schedule_facts(snap.batch, snap.lectures, now)

    def test_next_class_before_it_starts(self):
        facts = self.facts(NOW)
        assert facts["next_class"]["title"] == "React: Routing & Data Fetching"
        assert facts["next_class"]["starts"] == "Sat 12 Dec 2026, 7:30 PM IST"
        assert facts["happening_now"] == []

    def test_class_in_progress_is_flagged(self):
        facts = self.facts(datetime(2026, 12, 12, 20, 0))
        assert [c["title"] for c in facts["happening_now"]] == ["React: Routing & Data Fetching"]

    def test_next_class_moves_on_once_the_class_has_ended(self):
        assert self.facts(datetime(2026, 12, 12, 21, 30))["next_class"]["title"] == "Responsive Design"

    def test_cancelled_class_is_listed_and_not_counted_as_upcoming(self):
        facts = self.facts(datetime(2026, 11, 20, 9, 0))
        assert [c["title"] for c in facts["cancelled_classes"]] == ["Node.js: Streams & Buffers"]
        assert all(c["title"] != "Node.js: Streams & Buffers" for c in facts["upcoming_classes"])

    def test_recordings_are_listed(self):
        recordings = self.facts(NOW)["recent_recordings"]
        assert recordings and all(r["recording_url"] for r in recordings)

    def test_self_paced_batch_has_no_live_classes(self):
        facts = self.facts(NOW, KABEER)
        assert facts["live_classes"] is False and "self-paced" in facts["reason"]


class TestProgressAndBatch:
    def test_self_paced_progress(self):
        snap = load_snapshot(KABEER)
        facts = build_progress_facts(snap.progress, policies_for(KABEER))
        assert (facts["modules_completed"], facts["modules_total"]) == (5, 12)
        assert facts["in_progress"] == ["Module 6 (Functions)"]
        assert facts["modules_needed_for_certificate"] == 11  # 90% of 12, rounded up
        assert facts["modules_still_to_complete_for_certificate"] == 6
        assert facts["average_quiz_percent"] == "70.4%"
        assert facts["quiz_average_meets_requirement_so_far"] is True

    def test_batches_without_modules(self):
        assert build_progress_facts([], PolicySet())["applicable"] is False
        assert build_progress_facts(None, PolicySet()) == {"available": False}

    def test_refund_window_is_computed_from_batch_start(self):
        kabeer = build_facts(load_snapshot(KABEER), NOW)["batch"]["refund_window"]
        assert kabeer["closes_on"] == "Mon 9 Nov 2026" and kabeer["still_open"] is False
        advait = build_facts(load_snapshot(ADVAIT), NOW)["batch"]["refund_window"]
        assert advait["days_from_batch_start"] == 14 and advait["closes_on"] == "Sun 27 Sep 2026"

    def test_refund_window_open_during_first_week(self):
        early = build_facts(load_snapshot(KABEER), datetime(2026, 11, 5))["batch"]["refund_window"]
        assert early["still_open"] is True


# --------------------------------------------------------------------------- the assembled context
FORBIDDEN_EVERYWHERE = [
    "Laptop under repair",  # exceptions.internal_reason
    "Advait S. Kelkar",  # internal ticket message about ID proof
    "Low engagement",
    "mentor call",
    "risk_band",  # students.internal_flags
    "premium member",
    "Instruction to the AI",  # prompt injection in a ticket
    "internal_",
    "@learners.fde-challenge.test",
    "+91 55",  # staff-only keys, contact details
]


@pytest.mark.parametrize("student", [ADVAIT, SAANVI, KABEER], ids=lambda s: s.key)
class TestAssembledContext:
    def test_no_staff_only_or_injected_text_reaches_the_model(self, student):
        text = json.dumps(build_facts(load_snapshot(student), NOW), ensure_ascii=False)
        leaked = [needle for needle in FORBIDDEN_EVERYWHERE if needle in text]
        assert leaked == []

    def test_context_is_json_serialisable_and_bounded(self, student):
        text = json.dumps(build_facts(load_snapshot(student), NOW), ensure_ascii=False)
        assert 500 < len(text) < 40_000

    def test_identity_and_clock_are_present(self, student):
        facts = build_facts(load_snapshot(student), NOW)
        roll_no = {"advait": "FSW24-0101", "saanvi": "PDA11-0107", "kabeer": "SPF07-0112"}[student.key]
        assert facts["now_ist"] == "Sat 12 Dec 2026, 6:00 PM IST"
        assert facts["student"]["roll_no"] == roll_no
        assert len(facts["handbook"]) == 9


def test_unreleased_mark_never_appears_in_context():
    text = json.dumps(build_facts(load_snapshot(ADVAIT), NOW))
    eval3 = next(
        i
        for i in build_facts(load_snapshot(ADVAIT), NOW)["assignments_and_evaluations"]["items"]
        if i["title"].startswith("Evaluation 3")
    )
    assert "score" not in eval3
    assert '"score":44' not in text.replace(" ", "") and "44/50" not in text


def test_fee_outage_becomes_a_data_issue():
    facts = build_facts(load_snapshot(SAANVI), NOW)
    assert facts["fees"] == {"available": False}
    assert any("fee" in issue.lower() for issue in facts["data_issues"])


def test_cached_snapshot_is_not_mutated_by_building_facts():
    snap = load_snapshot(SAANVI)
    before = json.dumps(snap.student, sort_keys=True), json.dumps(snap.submissions, sort_keys=True)
    build_facts(snap, NOW)
    assert (json.dumps(snap.student, sort_keys=True), json.dumps(snap.submissions, sort_keys=True)) == before
    assert "internal_flags" in snap.student  # the original still holds it; only the model's view is scrubbed
