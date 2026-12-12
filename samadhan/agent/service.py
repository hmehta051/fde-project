"""The support agent: identify the student, gather facts, ask the model, validate, remember."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections.abc import Callable
from datetime import datetime

from ..config import Settings
from ..facts import build_facts
from ..models import Action, AskRequest, AskResponse, Decision, SessionInfo
from ..support_api import InvalidStudentToken, SupportAPI
from ..timeutil import now_ist
from .guard import InvalidModelOutput, fallback_decision, finalize, parse_decision
from .llm import LLM, LLMError, Message
from .memory import ConversationStore, Turn
from .prompt import build_messages

log = logging.getLogger(__name__)

_REPAIR_PROMPT = (
    "Your previous output was not valid ({problem}). Reply again with ONLY the JSON object "
    'with keys "reasoning", "reply", "action" ("answered", "clarify" or "handoff") and "handoff_summary".'
)
_EMPTY_MESSAGE_REPLY = (
    "Hi! What can I help you with? You can ask about your fees, attendance, scores, classes or deadlines."
)


class SupportAgent:
    def __init__(
        self,
        api: SupportAPI,
        llm: LLM,
        memory: ConversationStore,
        settings: Settings,
        clock: Callable[[], datetime] = now_ist,
    ) -> None:
        self._api = api
        self._llm = llm
        self._memory = memory
        self._settings = settings
        self._clock = clock

    async def aclose(self) -> None:
        """Release network resources: the model client (if it holds one) and the customer-API client."""
        closer = getattr(self._llm, "aclose", None)
        try:
            if closer is not None:
                await closer()
        finally:
            await self._api.aclose()

    async def ask(self, request: AskRequest) -> AskResponse:
        """Answer one message. Raises :class:`InvalidStudentToken`; every other failure degrades to a handoff."""
        started = time.monotonic()
        session: SessionInfo | None = None
        try:
            async with asyncio.timeout(self._settings.overall_deadline_s):
                session = await self._api.session(request.student_token)
                decision = await self._respond(session, request)
        except InvalidStudentToken:
            raise
        except TimeoutError:
            decision = fallback_decision(session, request.message, "response deadline exceeded")
        except Exception as exc:  # the integration must always get a valid contract response
            log.exception("unhandled failure while answering")
            decision = fallback_decision(session, request.message, type(exc).__name__)
        log.info(
            "ask conversation=%s student=%s action=%s elapsed_ms=%d",
            hashlib.sha256(request.conversation_id.encode()).hexdigest()[:8],
            session.student_id if session else "unknown",
            decision.action.value,
            (time.monotonic() - started) * 1000,
        )
        return decision.to_response()

    async def _respond(self, session: SessionInfo, request: AskRequest) -> Decision:
        if not request.message:
            return Decision(_EMPTY_MESSAGE_REPLY, Action.CLARIFY)

        key = (session.student_id, request.conversation_id)
        async with self._memory.lock(key):
            snapshot = await self._api.snapshot(request.student_token, session)
            facts = build_facts(snapshot, self._clock())
            messages = build_messages(facts, self._memory.history(key), request.message)
            try:
                decision = await self._decide(messages, session, request.message)
            except (LLMError, InvalidModelOutput) as exc:
                log.warning("model unavailable or unusable: %s", exc)
                return fallback_decision(session, request.message, "assistant model unavailable")
            self._memory.record(key, Turn(request.message, decision.reply, decision.action.value))
            return decision

    async def _decide(self, messages: list[Message], session: SessionInfo, message: str) -> Decision:
        """Call the model; if its output is unusable, ask once more with the problem spelled out."""
        raw = await self._llm.complete(messages)
        try:
            return finalize(parse_decision(raw), session, message)
        except InvalidModelOutput as first_problem:
            retry = [
                *messages,
                {"role": "assistant", "content": raw[:2000]},
                {"role": "user", "content": _REPAIR_PROMPT.format(problem=first_problem)},
            ]
        return finalize(parse_decision(await self._llm.complete(retry)), session, message)
