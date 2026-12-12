from __future__ import annotations

from collections.abc import AsyncIterator, Callable

import httpx
import pytest

from samadhan.agent import SupportAgent
from samadhan.agent.memory import ConversationStore
from samadhan.config import Settings
from samadhan.support_api import SupportAPI

from .support_fake import API_KEY, BASE_URL, NOW, FakeSupportServer


@pytest.fixture
def server() -> FakeSupportServer:
    return FakeSupportServer()


@pytest.fixture
async def api(server: FakeSupportServer) -> AsyncIterator[SupportAPI]:
    client = httpx.AsyncClient(transport=server.transport)
    yield SupportAPI(BASE_URL, API_KEY, client=client, retries=2, backoff=0)
    await client.aclose()


@pytest.fixture
def settings() -> Settings:
    return Settings(
        support_api_base=BASE_URL,
        support_api_key=API_KEY,
        openrouter_api_key="test",
        model_id="test-model",
        overall_deadline_s=5.0,
    )


@pytest.fixture
def make_agent(api: SupportAPI, settings: Settings) -> Callable[..., SupportAgent]:
    def factory(
        llm, *, memory: ConversationStore | None = None, deadline: float | None = None
    ) -> SupportAgent:
        cfg = (
            settings
            if deadline is None
            else Settings(**{**settings.__dict__, "overall_deadline_s": deadline})
        )
        # `is not None`, not `or`: an empty ConversationStore is falsy because it defines __len__.
        store = memory if memory is not None else ConversationStore()
        return SupportAgent(api, llm, store, cfg, clock=lambda: NOW)

    return factory
