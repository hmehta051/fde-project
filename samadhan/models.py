"""Public contract (request/response) and the small domain types shared across modules."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, field_validator

MAX_MESSAGE_CHARS = 4000


class Action(StrEnum):
    ANSWERED = "answered"
    CLARIFY = "clarify"
    HANDOFF = "handoff"


class AskRequest(BaseModel):
    student_token: str = Field(min_length=1, max_length=200)
    conversation_id: str = Field(default="default", max_length=200)
    message: str = ""

    @field_validator("student_token", mode="before")
    @classmethod
    def _strip_token(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value

    @field_validator("conversation_id", mode="before")
    @classmethod
    def _coerce_conversation_id(cls, value: Any) -> str:
        return "default" if value is None else str(value)

    @field_validator("message", mode="before")
    @classmethod
    def _clean_message(cls, value: Any) -> str:
        text = "" if value is None else str(value)
        return text.strip()[:MAX_MESSAGE_CHARS]


class AskResponse(BaseModel):
    reply: str
    action: Action
    handoff_summary: str = ""


@dataclass(frozen=True)
class Decision:
    """What the agent decided for one turn, before it is serialised to the contract."""

    reply: str
    action: Action
    handoff_summary: str = ""
    reasoning: str = ""

    def to_response(self) -> AskResponse:
        return AskResponse(
            reply=self.reply,
            action=self.action,
            handoff_summary=self.handoff_summary if self.action is Action.HANDOFF else "",
        )


@dataclass(frozen=True)
class SessionInfo:
    """Identity of the authenticated student, as reported by the customer's /session."""

    student_id: int
    roll_no: str
    name: str
    batch_id: int
    batch_code: str
    enrolment_status: str

    @classmethod
    def from_api(cls, body: dict[str, Any]) -> SessionInfo:
        return cls(
            student_id=int(body["student_id"]),
            roll_no=str(body.get("roll_no") or ""),
            name=str(body.get("name") or "Student"),
            batch_id=int(body["batch_id"]),
            batch_code=str(body.get("batch_code") or ""),
            enrolment_status=str(body.get("enrolment_status") or ""),
        )
