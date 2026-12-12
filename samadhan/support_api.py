"""Client for the customer's read-only Student Support API.

Security model
--------------
The customer API authenticates the caller but does **not** isolate students from each other
(a valid token can fetch any ``/students/{id}`` path). Isolation is therefore enforced here:

* the student ID and batch ID come **only** from ``GET /session`` for the presented token;
* request paths are built from those integers, never from message text;
* ``GET /students`` (the global lookup) is never called.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx

from .models import SessionInfo

log = logging.getLogger(__name__)

_RETRYABLE_STATUS = {429, 500, 502, 503, 504}
_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_MAX_PAGES = 25
_ATTENDANCE_PAGE_SIZE = 20  # the API caps per_page at 20

Kind = Literal["object", "list"]

# name -> (path template, kind). Only ever formatted with integers taken from /session.
_STUDENT_SOURCES: dict[str, tuple[str, Kind]] = {
    "student": ("/students/{sid}", "object"),
    "fees": ("/students/{sid}/fees", "object"),
    "attendance": ("/students/{sid}/attendance", "list"),
    "progress": ("/students/{sid}/progress", "list"),
    "submissions": ("/students/{sid}/submissions", "list"),
    "exceptions": ("/students/{sid}/exceptions", "list"),
    "tickets": ("/students/{sid}/tickets", "list"),
}
_BATCH_SOURCES: dict[str, tuple[str, Kind]] = {
    "batch": ("/batches/{bid}", "object"),
    "policies": ("/batches/{bid}/policies", "list"),
    "lectures": ("/batches/{bid}/lectures", "list"),
    "assignments": ("/batches/{bid}/assignments", "list"),
    "announcements": ("/batches/{bid}/announcements", "list"),
}


class SupportAPIError(Exception):
    """Base class for customer-API failures."""


class InvalidStudentToken(SupportAPIError):
    """The student token is unknown or expired."""


class SourceUnavailable(SupportAPIError):
    """A resource could not be loaded (upstream error, timeout, unexpected response)."""


@dataclass
class Snapshot:
    """Everything the customer system knows that is relevant to one student, fetched together.

    A field is ``None`` when its source failed; ``issues`` says which and why.
    """

    session: SessionInfo
    student: dict[str, Any] | None = None
    fees: dict[str, Any] | None = None
    attendance: list[dict[str, Any]] | None = None
    progress: list[dict[str, Any]] | None = None
    submissions: list[dict[str, Any]] | None = None
    exceptions: list[dict[str, Any]] | None = None
    tickets: list[dict[str, Any]] | None = None
    batch: dict[str, Any] | None = None
    policies: list[dict[str, Any]] | None = None
    lectures: list[dict[str, Any]] | None = None
    assignments: list[dict[str, Any]] | None = None
    announcements: list[dict[str, Any]] | None = None
    handbook: list[dict[str, Any]] | None = None
    issues: dict[str, str] = field(default_factory=dict)


class SupportAPI:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        client: httpx.AsyncClient | None = None,
        timeout: float = 8.0,
        retries: int = 2,
        backoff: float = 0.25,
        session_ttl: float = 60.0,
        snapshot_ttl: float = 30.0,
        handbook_ttl: float = 3600.0,
        clock=time.monotonic,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._api_key = api_key
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(timeout),
            limits=httpx.Limits(max_connections=64, max_keepalive_connections=32),
        )
        self._retries = retries
        self._backoff = backoff
        self._session_ttl = session_ttl
        self._snapshot_ttl = snapshot_ttl
        self._handbook_ttl = handbook_ttl
        self._clock = clock
        self._sessions: dict[str, tuple[float, SessionInfo]] = {}
        self._snapshots: dict[int, tuple[float, Snapshot]] = {}
        self._handbook: tuple[float, list[dict[str, Any]]] | None = None

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    # ------------------------------------------------------------------ low level

    async def _get_json(self, path: str, token: str, params: dict[str, Any] | None = None) -> Any:
        headers = {"X-API-Key": self._api_key, "X-Student-Token": token}
        last: Exception | None = None
        for attempt in range(self._retries + 1):
            try:
                response = await self._client.get(self._base + path, headers=headers, params=params)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last = SourceUnavailable(f"{type(exc).__name__} on {path}")
            else:
                status = response.status_code
                if status == 200:
                    try:
                        return response.json()
                    except ValueError as exc:
                        raise SourceUnavailable(f"invalid JSON from {path}") from exc
                if status == 401:
                    code = _error_code(response)
                    if "student_token" in code:
                        raise InvalidStudentToken(code)
                    raise SupportAPIError(f"customer API rejected our API key ({code or 401})")
                if status in _RETRYABLE_STATUS:
                    last = SourceUnavailable(f"HTTP {status} on {path}")
                else:
                    raise SourceUnavailable(f"HTTP {status} on {path}")
            if attempt < self._retries:
                await asyncio.sleep(self._backoff * (2**attempt))
        assert last is not None
        raise last

    async def _get_list(self, path: str, token: str, per_page: int | None = None) -> list[dict[str, Any]]:
        """Fetch a list resource, following pagination (`has_more`) when the API reports it."""
        rows: list[dict[str, Any]] = []
        params: dict[str, Any] | None = {"per_page": per_page} if per_page else None
        for page in range(1, _MAX_PAGES + 1):
            body = await self._get_json(path, token, params)
            data = body.get("data") if isinstance(body, dict) else body
            if not isinstance(data, list):
                raise SourceUnavailable(f"unexpected shape from {path}")
            rows.extend(item for item in data if isinstance(item, dict))
            if not (isinstance(body, dict) and body.get("has_more")):
                return rows
            # keep the page size the server actually used so offsets stay consistent
            size = body.get("per_page") or per_page
            params = {"page": page + 1, **({"per_page": size} if size else {})}
        log.warning("pagination cap hit for %s", path)
        return rows

    # ------------------------------------------------------------------ identity

    async def session(self, token: str) -> SessionInfo:
        """Resolve a student token to the student's identity (the only trusted source of IDs)."""
        now = self._clock()
        hit = self._sessions.get(token)
        if hit and hit[0] > now:
            return hit[1]
        body = await self._get_json("/session", token)
        try:
            info = SessionInfo.from_api(body)
        except (KeyError, TypeError, ValueError) as exc:
            raise SupportAPIError("malformed /session response") from exc
        if len(self._sessions) > 2000:
            self._sessions = {k: v for k, v in self._sessions.items() if v[0] > now}
        self._sessions[token] = (now + self._session_ttl, info)
        return info

    # ------------------------------------------------------------------ snapshot

    async def _load(self, name: str, path: str, kind: Kind, token: str) -> Any:
        if kind == "object":
            body = await self._get_json(path, token)
            if not isinstance(body, dict):
                raise SourceUnavailable(f"unexpected shape from {path}")
            return body
        per_page = _ATTENDANCE_PAGE_SIZE if name == "attendance" else None
        return await self._get_list(path, token, per_page)

    async def _load_handbook(self, token: str) -> list[dict[str, Any]]:
        now = self._clock()
        if self._handbook and self._handbook[0] > now:
            return self._handbook[1]
        index = await self._get_list("/handbook", token)
        slugs = [row["slug"] for row in index if _SLUG.match(str(row.get("slug", "")))]
        results = await asyncio.gather(
            *(self._get_json(f"/handbook/{slug}", token) for slug in slugs), return_exceptions=True
        )
        articles = [r for r in results if isinstance(r, dict) and r.get("body_md")]
        if not articles:
            raise SourceUnavailable("handbook empty")
        self._handbook = (now + self._handbook_ttl, articles)
        return articles

    async def snapshot(self, token: str, session: SessionInfo) -> Snapshot:
        """Fetch all sources for this student in parallel. Partial failures are recorded, not raised."""
        now = self._clock()
        cached = self._snapshots.get(session.student_id)
        if cached and cached[0] > now:
            return cached[1]

        sid, bid = int(session.student_id), int(session.batch_id)
        names: list[str] = []
        calls = []
        for name, (template, kind) in {**_STUDENT_SOURCES, **_BATCH_SOURCES}.items():
            names.append(name)
            calls.append(self._load(name, template.format(sid=sid, bid=bid), kind, token))
        names.append("handbook")
        calls.append(self._load_handbook(token))

        results = await asyncio.gather(*calls, return_exceptions=True)
        snap = Snapshot(session=session)
        for name, result in zip(names, results, strict=True):
            if isinstance(result, InvalidStudentToken):
                raise result
            if isinstance(result, asyncio.CancelledError):
                raise result
            if isinstance(result, BaseException):
                snap.issues[name] = str(result) or type(result).__name__
                log.warning("source %s unavailable for student %s: %s", name, sid, snap.issues[name])
            else:
                setattr(snap, name, result)

        if not snap.issues:  # never cache a degraded view, so the next turn retries
            if len(self._snapshots) > 2000:
                self._snapshots = {k: v for k, v in self._snapshots.items() if v[0] > now}
            self._snapshots[session.student_id] = (now + self._snapshot_ttl, snap)
        return snap


def _error_code(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return ""
    return str(body.get("error", "")) if isinstance(body, dict) else ""
