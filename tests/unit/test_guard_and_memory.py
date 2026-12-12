import asyncio
import json

import pytest

from samadhan.agent.guard import (
    FALLBACK_REPLY,
    InvalidModelOutput,
    fallback_decision,
    finalize,
    parse_decision,
    redact_secrets,
    synthesize_summary,
)
from samadhan.agent.memory import ConversationStore, Turn
from samadhan.models import Action, Decision, SessionInfo
from tests.support_fake import decision_json

SESSION = SessionInfo(637045, "SPF07-0112", "Kabeer Talwar", 104, "SPF07", "active")


class TestParseDecision:
    def test_plain_json(self):
        decision = parse_decision(decision_json("clarify", "Which one?"))
        assert (decision.action, decision.reply) == (Action.CLARIFY, "Which one?")

    def test_markdown_fenced_json(self):
        raw = "```json\n" + decision_json("answered", "Hi") + "\n```"
        assert parse_decision(raw).reply == "Hi"

    def test_json_surrounded_by_prose(self):
        raw = "Sure! Here is my answer:\n" + decision_json("answered", "Hi") + "\nHope that helps."
        assert parse_decision(raw).action is Action.ANSWERED

    @pytest.mark.parametrize("alias", ["Hand-off", "HANDOFF", "hand_off", "escalate", " handoff "])
    def test_action_aliases_and_case(self, alias):
        raw = json.dumps({"reply": "r", "action": alias, "handoff_summary": "s"})
        assert parse_decision(raw).action is Action.HANDOFF

    @pytest.mark.parametrize(
        "raw",
        [
            "",
            "not json",
            "[1, 2]",
            '{"reply": "x"}',
            '{"reply": "x", "action": "maybe"}',
            '{"reply": "   ", "action": "answered"}',
            '{"reply": 5, "action": "answered"}',
        ],
    )
    def test_unusable_output_raises(self, raw):
        with pytest.raises(InvalidModelOutput):
            parse_decision(raw)

    def test_secrets_are_redacted_from_reply_and_summary(self):
        raw = decision_json(
            "handoff", "token stu_c5641acbb19dab5107ae5b75 here", "key fde_0123456789abcdef01234567"
        )
        decision = parse_decision(raw)
        assert "stu_" not in decision.reply and "fde_" not in decision.handoff_summary
        assert redact_secrets("plain text") == "plain text"

    def test_overlong_reply_is_truncated(self):
        assert len(parse_decision(decision_json(reply="x" * 9000)).reply) == 2000


class TestFinalize:
    def test_handoff_without_summary_gets_a_useful_one(self):
        decision = finalize(Decision("r", Action.HANDOFF, ""), SESSION, "I want a refund")
        assert "Kabeer Talwar" in decision.handoff_summary and "SPF07-0112" in decision.handoff_summary
        assert "I want a refund" in decision.handoff_summary

    def test_handoff_keeps_the_models_summary(self):
        assert finalize(Decision("r", Action.HANDOFF, "mine"), SESSION, "m").handoff_summary == "mine"

    @pytest.mark.parametrize("action", [Action.ANSWERED, Action.CLARIFY])
    def test_other_actions_never_carry_a_summary(self, action):
        assert finalize(Decision("r", action, "stray"), SESSION, "m").handoff_summary == ""

    def test_fallback_is_a_valid_handoff(self):
        decision = fallback_decision(SESSION, "help", "timeout")
        assert decision.action is Action.HANDOFF and decision.reply == FALLBACK_REPLY
        assert "Kabeer Talwar" in decision.handoff_summary and "timeout" in decision.handoff_summary

    def test_summary_without_a_session(self):
        assert "unverified" in synthesize_summary(None, "hi").lower()


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class TestConversationStore:
    def test_records_and_returns_history_in_order(self):
        store = ConversationStore()
        store.record((1, "c"), Turn("q1", "a1", "clarify"))
        store.record((1, "c"), Turn("q2", "a2", "answered"))
        assert [t.user for t in store.history((1, "c"))] == ["q1", "q2"]

    def test_history_is_capped(self):
        store = ConversationStore(max_turns=3)
        for i in range(10):
            store.record((1, "c"), Turn(f"q{i}", "a", "answered"))
        assert [t.user for t in store.history((1, "c"))] == ["q7", "q8", "q9"]

    def test_conversations_are_isolated_by_student_even_with_the_same_id(self):
        store = ConversationStore()
        store.record((1, "c-123"), Turn("secret question", "a", "answered"))
        assert store.history((2, "c-123")) == []

    def test_idle_conversations_expire(self):
        clock = FakeClock()
        store = ConversationStore(ttl_seconds=100, clock=clock)
        store.record((1, "c"), Turn("q", "a", "answered"))
        clock.now = 99
        assert len(store.history((1, "c"))) == 1
        clock.now = 250
        assert store.history((1, "c")) == []

    def test_oldest_conversation_is_evicted_when_full(self):
        store = ConversationStore(max_conversations=2)
        for cid in ("a", "b", "c"):
            store.record((1, cid), Turn("q", "r", "answered"))
        assert store.history((1, "a")) == [] and len(store) == 2

    def test_history_returns_a_copy(self):
        store = ConversationStore()
        store.record((1, "c"), Turn("q", "r", "answered"))
        store.history((1, "c")).clear()
        assert len(store.history((1, "c"))) == 1

    async def test_requests_in_one_conversation_are_serialised(self):
        store = ConversationStore()
        order: list[str] = []

        async def worker(name: str, delay: float):
            async with store.lock((1, "c")):
                order.append(f"{name}-start")
                await asyncio.sleep(delay)
                order.append(f"{name}-end")

        await asyncio.gather(worker("a", 0.05), worker("b", 0))
        assert order == ["a-start", "a-end", "b-start", "b-end"]

    async def test_different_conversations_do_not_block_each_other(self):
        store = ConversationStore()
        order: list[str] = []

        async def worker(key, name: str, delay: float):
            async with store.lock(key):
                order.append(f"{name}-start")
                await asyncio.sleep(delay)
                order.append(f"{name}-end")

        await asyncio.gather(worker((1, "x"), "a", 0.05), worker((2, "y"), "b", 0))
        assert order.index("b-end") < order.index("a-end")
