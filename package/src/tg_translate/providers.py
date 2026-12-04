"""LLM provider registry.

All supported providers expose an OpenAI-compatible chat completions API, so
the rest of the app only needs a base URL, an API key and a model name.
"""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass, field

DEFAULT_PROVIDER = "openai"

_OPENCODE_SESSION = str(uuid.uuid4())


@dataclass(frozen=True)
class Provider:
    """One OpenAI-compatible API endpoint."""

    id: str
    name: str
    base_url: str
    api_key_env: str
    default_model: str
    models: tuple[str, ...]
    headers: dict[str, str] = field(default_factory=dict)


PROVIDERS: dict[str, Provider] = {
    "openai": Provider(
        id="openai",
        name="OpenAI",
        base_url="https://api.openai.com/v1",
        api_key_env="OPENAI_API_KEY",
        default_model="gpt-4.1-mini",
        models=("gpt-4.1-mini", "gpt-4.1-nano", "gpt-4o-mini", "gpt-5.4-mini"),
    ),
    "openrouter": Provider(
        id="openrouter",
        name="OpenRouter",
        base_url="https://openrouter.ai/api/v1",
        api_key_env="OPENROUTER_API_KEY",
        default_model="openai/gpt-4.1-mini",
        models=(
            "openai/gpt-4.1-mini",
            "openai/gpt-4o-mini",
            "anthropic/claude-sonnet-4.5",
            "google/gemini-2.5-flash",
            "deepseek/deepseek-chat",
        ),
        headers={
            "HTTP-Referer": "https://github.com/gerstavros/tg-chat-translate-sum",
            "X-Title": "Chat Translate & Sum",
        },
    ),
    "opencode": Provider(
        id="opencode",
        name="OpenCode",
        base_url="https://opencode.ai/inference/openai/v1",
        api_key_env="OPENCODE_API_KEY",
        default_model="deepseek-v4.1-flash",
        models=(
            "deepseek-v4.1-flash",
            "deepseek-v4-pro",
            "glm-5.3",
            "kimi-k3",
            "minimax-m3",
            "qwen3.8-max",
            "mistral-large-4",
        ),
        headers={"User-Agent": "chat-translate-sum"},
    ),
    "opencode_go": Provider(
        id="opencode_go",
        name="OpenCode Go",
        base_url="https://opencode.ai/inference/go/openai/v1",
        api_key_env="OPENCODE_API_KEY",
        default_model="deepseek-v4.1-flash",
        models=(
            "deepseek-v4.1-flash",
            "deepseek-v4-pro",
            "glm-5.3",
            "kimi-k3",
            "minimax-m3",
            "step-5-preview",
            "qwen3.8-max",
            "muse-spark-1.3-contributor",
        ),
        headers={
            "User-Agent": "chat-translate-sum",
            "x-opencode-session": _OPENCODE_SESSION,
        },
    ),
}


def get_provider_id() -> str:
    """Return the configured provider id, falling back to OpenAI."""
    provider_id = os.environ.get("LLM_PROVIDER", DEFAULT_PROVIDER).strip().lower()
    provider_id = provider_id.replace("-", "_")
    return provider_id if provider_id in PROVIDERS else DEFAULT_PROVIDER


def get_provider(provider_id: str | None = None) -> Provider:
    """Return a provider by id (or the configured one)."""
    key = (provider_id or get_provider_id()).strip().lower().replace("-", "_")
    return PROVIDERS.get(key, PROVIDERS[DEFAULT_PROVIDER])


def get_api_key(provider: Provider | None = None) -> str:
    """Return the configured API key for a provider."""
    selected = provider or get_provider()
    return os.environ.get(selected.api_key_env, "").strip()


def get_model(provider: Provider | None = None) -> str:
    """Return the configured model for a provider.

    OpenAI keeps reading TRANSLATE_MODEL for backwards compatibility with
    existing .env files. Every other provider has its own <PROVIDER>_MODEL key.
    """
    selected = provider or get_provider()
    model = os.environ.get(f"{selected.id.upper()}_MODEL", "").strip()
    if not model and selected.id == "openai":
        model = os.environ.get("TRANSLATE_MODEL", "").strip()
    return model or selected.default_model


def get_llm_config() -> tuple[Provider, str, str]:
    """Return (provider, api_key, model) for the active configuration."""
    provider = get_provider()
    return provider, get_api_key(provider), get_model(provider)
