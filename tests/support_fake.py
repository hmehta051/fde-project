"""Test doubles: a fake customer API served from recorded practice data, and a scripted LLM.

The fake deliberately mirrors a property of the real API that we verified: it authenticates the
caller but does NOT stop one student's token from reading another student's paths. Tests use the
recorded ``calls`` to prove that *our* code never asks for anything but the caller's own resources.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from samadhan.agent.llm import LLMError, Message
from samadhan.agent.prompt import FORMAT_REMINDER
from samadhan.models import SessionInfo
from samadhan.support_api import Snapshot

FIXTURES = Path(__file__).parent / "fixtures" / "practice"
API_KEY = "test-key"
BASE_URL = "https://support.test/v1"

# Fixed "now" for deterministic tests: Saturday 12 Dec 2026, 6:00 PM IST.
NOW = datetime(2026, 12, 12, 18, 0)


@dataclass(frozen=True)
class Student:
    key: str
    token: str
    student_id: int
    batch_id: int


ADVAIT = Student("advait", "stu_c5641acbb19dab5107ae5b75", 418273, 101)  # full-time, EMI, extension
SAANVI = Student("saanvi", "stu_1a0b40b4b27c7afae9b3da25", 529164, 102)  # part-time, fee service down
KABEER = Student("kabeer", "stu_7a986e742a1536020a04d292", 637045, 104)  # self-paced, paid upfront
STUDENTS = (ADVAIT, SAANVI, KABEER)

_STUDENT_FILES = {
    "student": "student",
    "fees": "fees",
    "attendance": "attendance",
    "progress": "progress",
    "submissions": "submissions",
    "exceptions": "exceptions",
    "tickets": "tickets",
}
_BATCH_FILES = {
    "": "batch_batch",
    "policies": "batch_policies",
    "lectures": "batch_lectures",
    "assignments": "batch_assignments",
    "announcements": "batch_announcements",
}


def read_fixture(student_id: int, name: str) -> Any:
    path = FIXTURES / str(student_id) / f"{name}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _rows(payload: Any) -> Any:
    return payload["data"] if isinstance(payload, dict) and "data" in payload else payload


def handbook_articles() -> list[dict[str, Any]]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted((FIXTURES / "handbook").glob("*.json"))]


def load_snapshot(student: Student, **overrides: Any) -> Snapshot:
    """Build a Snapshot straight from the fixtures (no HTTP), with optional per-field overrides."""
    fees = read_fixture(student.student_id, "fees")
    fees_down = isinstance(fees, dict) and "error" in fees
    attendance_name = (
        "attendance_all"
        if (FIXTURES / str(student.student_id) / "attendance_all.json").exists()
        else "attendance"
    )
    snapshot = Snapshot(
        session=SessionInfo.from_api(read_fixture(student.student_id, "session")),
        student=read_fixture(student.student_id, "student"),
        fees=None if fees_down else fees,
        attendance=_rows(read_fixture(student.student_id, attendance_name)),
        progress=_rows(read_fixture(student.student_id, "progress")),
        submissions=_rows(read_fixture(student.student_id, "submissions")),
        exceptions=_rows(read_fixture(student.student_id, "exceptions")),
        tickets=_rows(read_fixture(student.student_id, "tickets")),
        batch=read_fixture(student.student_id, "batch_batch"),
        policies=_rows(read_fixture(student.student_id, "batch_policies")),
        lectures=_rows(read_fixture(student.student_id, "batch_lectures")),
        assignments=_rows(read_fixture(student.student_id, "batch_assignments")),
        announcements=_rows(read_fixture(student.student_id, "batch_announcements")),
        handbook=handbook_articles(),
        issues={"fees": "HTTP 500"} if fees_down else {},
    )
    for name, value in overrides.items():
        setattr(snapshot, name, value)
    return snapshot


class FakeSupportServer:
    """An ``httpx.MockTransport`` handler that behaves like the customer's read-only API."""

    def __init__(self) -> None:
        self.calls: list[str] = []  # "path?query" of every request received
        self.headers: list[httpx.Headers] = []
        self._tokens = {s.token: s for s in STUDENTS}
        self._overrides: dict[tuple[int, str], Any] = {}
        self._scripted: dict[str, list[int]] = {}
        self.transport = httpx.MockTransport(self._handle)

    # -- scenario controls -------------------------------------------------
    def set(self, student: Student, name: str, payload: Any) -> None:
        """Replace one fixture file (e.g. ``fees``) with ``payload``."""
        self._overrides[(student.student_id, name)] = payload

    def script_statuses(self, path_suffix: str, statuses: list[int]) -> None:
        """Return these HTTP statuses (in order) for paths ending with ``path_suffix``, then behave normally."""
        self._scripted[path_suffix] = list(statuses)

    # -- request handling --------------------------------------------------
    def _load(self, student_id: int, name: str) -> Any:
        if (student_id, name) in self._overrides:
            return self._overrides[(student_id, name)]
        return read_fixture(student_id, name)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/v1")
        self.calls.append(path + (f"?{request.url.query.decode()}" if request.url.query else ""))
        self.headers.append(request.headers)

        for suffix, statuses in self._scripted.items():
            if path.endswith(suffix) and statuses:
                status = statuses.pop(0)
                if status == 401:
                    return httpx.Response(401, json={"error": "invalid_student_token"})
                if status != 200:
                    return httpx.Response(status, json={"error": "scripted_failure"})

        if request.headers.get("X-API-Key") != API_KEY:
            return httpx.Response(401, json={"error": "missing_api_key", "message": "Send your team key."})
        student = self._tokens.get(request.headers.get("X-Student-Token", ""))

        if path in ("/handbook",) or path.startswith("/handbook/"):
            return self._handbook(path)
        if student is None:
            return httpx.Response(
                401, json={"error": "invalid_student_token", "message": "Unknown or expired student token."}
            )
        if path == "/session":
            return httpx.Response(200, json=read_fixture(student.student_id, "session"))

        # NOTE: like the real API, we do not check that the path belongs to the caller.
        match = re.fullmatch(r"/students/(\d+)(?:/(\w+))?", path)
        if match:
            sid, sub = int(match.group(1)), match.group(2) or "student"
            if sub not in _STUDENT_FILES or not (FIXTURES / str(sid)).exists():
                return httpx.Response(404, json={"error": "not_found"})
            if sub == "attendance":
                return self._attendance(sid, request)
            payload = self._load(sid, _STUDENT_FILES[sub])
            if isinstance(payload, dict) and "error" in payload:
                return httpx.Response(500, json=payload)
            return httpx.Response(200, json=payload)

        match = re.fullmatch(r"/batches/(\d+)(?:/(\w+))?", path)
        if match:
            bid, sub = int(match.group(1)), match.group(2) or ""
            owner = next((s for s in STUDENTS if s.batch_id == bid), None)
            if owner is None or sub not in _BATCH_FILES:
                return httpx.Response(404, json={"error": "not_found"})
            return httpx.Response(200, json=self._load(owner.student_id, _BATCH_FILES[sub]))
        return httpx.Response(404, json={"error": "not_found"})

    def _attendance(self, sid: int, request: httpx.Request) -> httpx.Response:
        name = "attendance_all" if (FIXTURES / str(sid) / "attendance_all.json").exists() else "attendance"
        rows = _rows(self._load(sid, name))
        page = int(request.url.params.get("page", 1))
        per_page = min(int(request.url.params.get("per_page", 10)), 20)
        chunk = rows[(page - 1) * per_page : page * per_page]
        return httpx.Response(
            200,
            json={"data": chunk, "page": page, "per_page": per_page, "has_more": page * per_page < len(rows)},
        )

    def _handbook(self, path: str) -> httpx.Response:
        if path == "/handbook":
            return httpx.Response(
                200, json=json.loads((FIXTURES / "handbook.json").read_text(encoding="utf-8"))
            )
        slug = path.removeprefix("/handbook/")
        article = FIXTURES / "handbook" / f"{slug}.json"
        if not article.exists():
            return httpx.Response(404, json={"error": "not_found"})
        return httpx.Response(200, json=json.loads(article.read_text(encoding="utf-8")))


def decision_json(
    action: str = "answered", reply: str = "Here you go.", summary: str = "", reasoning: str = "test"
) -> str:
    return json.dumps({"reasoning": reasoning, "reply": reply, "action": action, "handoff_summary": summary})


def user_turns(messages: list[Message]) -> list[str]:
    """The user turns exactly as the student wrote them.

    Only the newest turn carries the output-format reminder; earlier turns must not, or it would pile up.
    """
    contents = [m["content"] for m in messages if m["role"] == "user"]
    *earlier, newest = contents
    assert all(FORMAT_REMINDER not in turn for turn in earlier), "format reminder leaked into history"
    suffix = f"\n\n{FORMAT_REMINDER}"
    assert newest.endswith(suffix), "newest user turn is missing the format reminder"
    return [*earlier, newest.removesuffix(suffix)]


class ScriptedLLM:
    """Returns pre-scripted outputs in order and records every prompt it was given.

    A script item may be a string, an exception to raise, or a callable taking the messages.
    """

    def __init__(self, *script: str | Exception | Callable[[list[Message]], str]) -> None:
        self._script = list(script) or [decision_json()]
        self.calls: list[list[Message]] = []

    async def complete(self, messages: list[Message]) -> str:
        self.calls.append(messages)
        item = self._script.pop(0) if len(self._script) > 1 else self._script[0]
        if isinstance(item, Exception):
            raise item
        return item(messages) if callable(item) else item

    @property
    def last_system_prompt(self) -> str:
        return self.calls[-1][0]["content"]

    @property
    def last_context(self) -> dict[str, Any]:
        """The <student_context> JSON from the most recent prompt."""
        text = self.last_system_prompt
        body = text.split("<student_context>\n", 1)[1].rsplit("\n</student_context>", 1)[0]
        return json.loads(body)


class HangingLLM:
    """Never answers within any reasonable time (to exercise the response deadline)."""

    async def complete(self, messages: list[Message]) -> str:
        import asyncio

        await asyncio.sleep(3600)
        raise LLMError("unreachable")
