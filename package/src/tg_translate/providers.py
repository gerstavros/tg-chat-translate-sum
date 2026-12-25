"""LLM provider registry.

All supported providers expose an OpenAI-compatible chat completions API, so
the rest of the app only needs a base URL, an API key and a model name.
"""

from __future__ import annotations

import json
import os
import urllib.request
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
    models_url: str
    headers: dict[str, str] = field(default_factory=dict)


PROVIDERS: dict[str, Provider] = {
    "openai": Provider(
        id="openai",
        name="OpenAI",
        base_url="https://api.openai.com/v1",
        api_key_env="OPENAI_API_KEY",
        default_model="gpt-4.1-mini",
        models=("gpt-4.1-mini", "gpt-4.1-nano", "gpt-4o-mini", "gpt-5.4-mini"),
        models_url="https://api.openai.com/v1/models",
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
        models_url="https://openrouter.ai/api/v1/models",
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
        models_url="https://opencode.ai/inference/v1/models",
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
        models_url="https://opencode.ai/inference/go/v1/models",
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


_OPENAI_EXCLUDE_PARTS = (
    "embedding",
    "tts",
    "whisper",
    "transcribe",
    "audio",
    "realtime",
    "image",
    "moderation",
    "search",
    "codex",
    "live",
)


def _is_openai_chat_model(model_id: str) -> bool:
    low = model_id.lower()
    if not (low.startswith("gpt-") or low == "chat-latest"
            or low.startswith(("o1", "o3", "o4"))):
        return False
    return not any(part in low for part in _OPENAI_EXCLUDE_PARTS)


def _extract_model_ids(provider: Provider, payload) -> list[str]:
    if isinstance(payload, dict):
        items = payload.get("data")
        if not isinstance(items, list):
            items = payload.get("models")
    else:
        items = payload
    if not isinstance(items, list):
        return []

    found: dict[str, str] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        model_id = item.get("id") or item.get("slug")
        if not model_id:
            continue
        model_id = str(model_id)
        if provider.id == "openai":
            if not _is_openai_chat_model(model_id):
                continue
        elif provider.id == "openrouter":
            architecture = item.get("architecture") or {}
            outputs = architecture.get("output_modalities")
            if isinstance(outputs, list) and outputs and "text" not in outputs:
                continue
        else:
            model_type = item.get("type")
            if model_type and model_type != "chat":
                continue
        found.setdefault(model_id.casefold(), model_id)
    return sorted(found.values(), key=str.casefold)


def fetch_models(
    provider: Provider,
    api_key: str | None = None,
    timeout: float = 15.0,
) -> list[str]:
    """Fetch the provider's current chat-model catalog."""
    headers = {
        "Accept": "application/json",
        "User-Agent": "chat-translate-sum",
        **provider.headers,
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(provider.models_url, headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    return _extract_model_ids(provider, payload)
