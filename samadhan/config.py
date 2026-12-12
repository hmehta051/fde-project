"""Runtime configuration, read from environment variables (and an optional .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def load_dotenv(path: Path) -> None:
    """Minimal .env loader. Real environment variables always win."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        if value:
            os.environ.setdefault(key.strip(), value)


def _float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    support_api_base: str = "https://fde.iasam.dev/v1"
    support_api_key: str = ""

    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    model_id: str = ""

    # Time budget. The contract allows 30 s end to end; keep a safety margin. The OpenAI SDK retries
    # a failed call once, so two attempts at llm_timeout_s plus data loading must fit in the deadline.
    overall_deadline_s: float = 26.0
    llm_timeout_s: float = 11.0
    http_timeout_s: float = 8.0
    http_retries: int = 2

    # LLM generation.
    llm_max_tokens: int = 1500
    llm_temperature: float = 0.1

    # Caches and conversation memory.
    session_ttl_s: float = 60.0
    snapshot_ttl_s: float = 30.0
    handbook_ttl_s: float = 3600.0
    history_max_turns: int = 12
    conversation_ttl_s: float = 7200.0
    max_conversations: int = 5000

    @property
    def llm_configured(self) -> bool:
        return bool(self.openrouter_api_key and self.model_id)

    @classmethod
    def from_env(cls, dotenv: Path | None = Path(".env")) -> Settings:
        if dotenv is not None:
            load_dotenv(dotenv)
        env = os.environ
        return cls(
            support_api_base=env.get("SUPPORT_API_BASE", cls.support_api_base).rstrip("/"),
            support_api_key=env.get("SUPPORT_API_KEY", ""),
            openrouter_api_key=env.get("OPENROUTER_API_KEY", ""),
            openrouter_base_url=env.get("OPENROUTER_BASE_URL", cls.openrouter_base_url).rstrip("/"),
            model_id=env.get("MODEL_ID", ""),
            overall_deadline_s=_float("OVERALL_DEADLINE_S", cls.overall_deadline_s),
            llm_timeout_s=_float("LLM_TIMEOUT_S", cls.llm_timeout_s),
            http_timeout_s=_float("HTTP_TIMEOUT_S", cls.http_timeout_s),
        )
