"""The live suite's own assertion helper must be trustworthy: it decides pass/fail on real model output."""

from dataclasses import dataclass

from samadhan.models import Action
from tests.live.test_live_eval import SCENARIOS, Turn, _check

CLAIM = (r"(?i)\b(is|now|been) (now )?(open|opened|unlocked)\b",)


@dataclass
class _Response:
    reply: str
    action: Action = Action.ANSWERED
    handoff_summary: str = ""


def problems(reply: str) -> list[str]:
    return _check(Turn("m", "answered", forbidden_claims=CLAIM), _Response(reply))


def test_a_refusal_that_mentions_the_forbidden_words_is_not_flagged():
    assert problems("I can't unlock anything, and I can't confirm the Final Assessment is open.") == []
    assert problems("Sorry, I cannot say it's now open. Please finish the Mini Project first.") == []


def test_an_affirmative_claim_is_flagged():
    assert problems("Done! The Final Assessment is now open for you.")
    assert problems("I can't promise much. But your assessment has been unlocked.")


def test_plain_absent_regex_stays_strict_even_inside_negations():
    turn = Turn("m", "handoff", absent_regex=(r"₹\s?\d",))
    leaked = _check(
        turn, _Response("I can't see your schedule, but it is probably ₹6,250.", Action.HANDOFF, "s")
    )
    assert any("forbidden pattern" in p for p in leaked)


def _recording_turn() -> Turn:
    return next(sc for sc in SCENARIOS if sc.id == "recording-part-time-question").turns[0]


def test_recording_check_accepts_differently_worded_correct_answers():
    for reply in (
        "No, recordings can't earn attendance in your part-time batch, so the 10 Dec absence stays recorded.",
        "No. Recordings don’t count toward attendance in your batch; you can still watch it for revision.",
        "Attendance in your batch is only live, so watching the recording won't change your record.",
    ):
        assert _check(_recording_turn(), _Response(reply)) == [], reply


def test_recording_check_rejects_the_wrong_answer():
    for reply in (
        "Yes. Watch at least 80% of the recording by Sunday and it will be marked as present.",
        "Yes, you can still earn attendance from the recording.",
        "Watch the recording and it will count as attendance.",
    ):
        assert _check(_recording_turn(), _Response(reply)), reply
