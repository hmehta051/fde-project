"""HTTP surface: ``POST /ask`` (the delivery contract) and ``GET /healthz``."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse

from .agent import SupportAgent
from .agent.llm import OpenRouterLLM
from .agent.memory import ConversationStore
from .config import Settings
from .models import Action, AskRequest, AskResponse
from .support_api import InvalidStudentToken, SupportAPI

log = logging.getLogger("samadhan")

_UI_PAGE = Path(__file__).parent / "static" / "index.html"

_INVALID_TOKEN_REPLY = "I couldn't verify your session. Please sign in again and then ask me your question."


def build_agent(settings: Settings) -> tuple[SupportAgent, SupportAPI]:
    api = SupportAPI(
        settings.support_api_base,
        settings.support_api_key,
        timeout=settings.http_timeout_s,
        retries=settings.http_retries,
        session_ttl=settings.session_ttl_s,
        snapshot_ttl=settings.snapshot_ttl_s,
        handbook_ttl=settings.handbook_ttl_s,
    )
    llm = OpenRouterLLM(
        api_key=settings.openrouter_api_key,
        model=settings.model_id,
        base_url=settings.openrouter_base_url,
        timeout=settings.llm_timeout_s,
        max_tokens=settings.llm_max_tokens,
        temperature=settings.llm_temperature,
    )
    memory = ConversationStore(
        max_turns=settings.history_max_turns,
        ttl_seconds=settings.conversation_ttl_s,
        max_conversations=settings.max_conversations,
    )
    return SupportAgent(api, llm, memory, settings), api


def create_app(settings: Settings | None = None, agent: SupportAgent | None = None) -> FastAPI:
    """Application factory. Tests inject a ready-made ``agent``; production builds one from settings."""
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        owned: SupportAgent | None = None
        if agent is None:
            if not settings.support_api_key:
                log.warning("SUPPORT_API_KEY is not set: every request will fail to load student data")
            if not settings.llm_configured:
                log.warning("OPENROUTER_API_KEY / MODEL_ID not set: requests will fall back to staff handoff")
            owned, _ = build_agent(settings)
            app.state.agent = owned
        try:
            yield
        finally:
            if owned is not None:
                await owned.aclose()

    app = FastAPI(title="Samadhan student support", version="0.1.0", lifespan=lifespan)
    if agent is not None:
        app.state.agent = agent

    @app.post("/ask", response_model=AskResponse)
    async def ask(body: AskRequest, request: Request) -> AskResponse:
        return await request.app.state.agent.ask(body)

    @app.exception_handler(InvalidStudentToken)
    async def invalid_token(_: Request, __: InvalidStudentToken) -> JSONResponse:
        # Contract-shaped body so the integrating app can still parse it, but a 401 status.
        body = AskResponse(reply=_INVALID_TOKEN_REPLY, action=Action.CLARIFY, handoff_summary="")
        return JSONResponse(status_code=401, content=body.model_dump(mode="json"))

    @app.get("/", include_in_schema=False)
    async def ui() -> FileResponse:
        """Developer chat page for trying the bot by hand; not part of the delivery contract."""
        return FileResponse(_UI_PAGE, media_type="text/html")

    @app.get("/healthz")
    async def healthz() -> dict[str, object]:
        return {
            "status": "ok",
            "llm_configured": settings.llm_configured,
            "support_api_configured": bool(settings.support_api_key),
        }

    return app
