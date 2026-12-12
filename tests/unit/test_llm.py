"""OpenRouter wrapper: shutdown behaviour."""

import openai

from samadhan.agent.llm import OpenRouterLLM


async def test_aclose_closes_the_http_client():
    client = openai.AsyncOpenAI(api_key="k", base_url="http://localhost:1")
    llm = OpenRouterLLM(api_key="k", model="m", client=client)
    assert not client.is_closed()
    await llm.aclose()
    assert client.is_closed()
