"""LLM access. Runtime inference goes through OpenRouter with the designated model only."""

from __future__ import annotations

import logging
from typing import Protocol

import openai

log = logging.getLogger(__name__)

Message = dict[str, str]


class LLMError(Exception):
    """The model could not produce a completion."""


class LLM(Protocol):
    async def complete(self, messages: list[Message]) -> str:
        """Return the raw text of the model's reply."""


class OpenRouterLLM:
    """Thin async wrapper over OpenRouter's OpenAI-compatible chat completions API."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        base_url: str = "https://openrouter.ai/api/v1",
        timeout: float = 18.0,
        max_tokens: int = 900,
        temperature: float = 0.1,
        client: openai.AsyncOpenAI | None = None,
    ) -> None:
        self._model = model
        self._max_tokens = max_tokens
        self._temperature = temperature
        self._json_mode = True
        self._client = client or openai.AsyncOpenAI(
            api_key=api_key or "missing", base_url=base_url, timeout=timeout, max_retries=1
        )
        self._configured = bool(api_key and model)

    async def aclose(self) -> None:
        """Close the underlying HTTP client; call before the event loop shuts down."""
        await self._client.close()

    async def complete(self, messages: list[Message]) -> str:
        if not self._configured:
            raise LLMError("OPENROUTER_API_KEY / MODEL_ID are not configured")
        try:
            return await self._call(messages, json_mode=self._json_mode)
        except openai.BadRequestError as exc:
            # Some routes reject response_format; remember that and retry once in plain mode.
            if self._json_mode and "response_format" in str(exc).lower():
                log.warning("model rejected response_format; falling back to plain text JSON")
                self._json_mode = False
                return await self._call(messages, json_mode=False)
            raise LLMError(f"bad request: {exc}") from exc
        except openai.OpenAIError as exc:
            raise LLMError(f"{type(exc).__name__}: {exc}") from exc

    async def _call(self, messages: list[Message], *, json_mode: bool) -> str:
        kwargs: dict = {
            "model": self._model,
            "messages": messages,
            "temperature": self._temperature,
            "max_tokens": self._max_tokens,
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        try:
            response = await self._client.chat.completions.create(**kwargs)
        except openai.OpenAIError:
            raise  # handled by complete()
        except Exception as exc:  # malformed provider payloads surface as plain exceptions
            raise LLMError(f"{type(exc).__name__}: {exc}") from exc
        choices = getattr(response, "choices", None)
        if not choices:
            raise LLMError("empty response from model")
        return choices[0].message.content or ""
