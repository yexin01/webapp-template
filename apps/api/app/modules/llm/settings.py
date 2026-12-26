"""LLM configuration (DEC-006: the provider is chosen by the adopter)."""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, SecretStr

from app.kernel.infrastructure.config import AppEnv, CoreSettings, Mode, mode_problems, secret
from app.kernel.infrastructure.reservations import Reservation


class LLMProviderName(StrEnum):
    ANTHROPIC = "anthropic"
    OPENAI = "openai"
    GEMINI = "gemini"
    MISTRAL = "mistral"
    OPENAI_COMPATIBLE = "openai_compatible"  # any server of that format, at LLM_BASE_URL


# The providers that offer embeddings, and the model each gets where none is named. A server of one's own has no model
# to guess.
_EMBEDDING_MODELS: dict[LLMProviderName, str | None] = {
    LLMProviderName.OPENAI: "text-embedding-3-small",
    LLMProviderName.GEMINI: "gemini-embedding-2",
    LLMProviderName.MISTRAL: "mistral-embed",
    LLMProviderName.OPENAI_COMPATIBLE: None,
}


class LLMSettings(BaseModel):
    llm_mode: Mode = Mode.MOCK
    llm_provider: LLMProviderName = LLMProviderName.ANTHROPIC
    llm_api_key: SecretStr | None = None
    llm_model: str | None = None
    # In place of the provider's own address: a gateway, a regional endpoint, or the server itself.
    llm_base_url: str | None = None
    # How much the model thinks where a request does not say (the domain's ``Effort``); None is the model's own level.
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None
    # A connectivity check, its retries included; and one attempt of an embedding call.
    llm_timeout_seconds: float = Field(default=30.0, gt=0, le=120)
    llm_answer_timeout_seconds: float = Field(default=120.0, gt=0, le=600)  # a call, its retries included
    # What a request that names no limit gets, and the most one may ask for. A reasoning model's thinking counts, so
    # it must leave room for an answer.
    llm_max_output_tokens: int = Field(default=8192, ge=16, le=200_000)
    llm_max_input_characters: int = Field(default=400_000, ge=1, le=10_000_000)
    llm_calls_per_user_per_minute: int = Field(default=60, ge=1, le=600)  # one tool loop is several calls
    llm_max_concurrent_calls: int = Field(default=8, ge=1, le=64)
    llm_checks_per_user_per_minute: int = Field(default=5, ge=1, le=600)
    llm_checks_global_per_day: int = Field(default=200, ge=1, le=100_000)
    # Each check in flight holds a server thread (40 by default, shared by every synchronous route).
    llm_max_concurrent_checks: int = Field(default=4, ge=1, le=16)
    # Where vectors come from (LLM-14): read through ``embedding_settings``, which fills in what is not set.
    llm_embedding_provider: LLMProviderName | None = None
    llm_embedding_model: str | None = None
    llm_embedding_api_key: SecretStr | None = None
    llm_embedding_base_url: str | None = None
    # The tokens of a day, in UTC, that a user and everyone together may use before calls are refused (LLM-15).
    llm_tokens_per_user_per_day: int = Field(default=500_000, ge=1, le=1_000_000_000_000)
    llm_tokens_global_per_day: int = Field(default=5_000_000, ge=1, le=1_000_000_000_000)


@dataclass(frozen=True)
class EmbeddingSettings:
    """The model that makes vectors, and how it is reached."""

    provider: LLMProviderName
    model: str | None
    api_key: SecretStr | None
    base_url: str | None


def embedding_settings(s: LLMSettings) -> EmbeddingSettings | None:
    """Which model makes vectors; None when none does. It is ``LLM_EMBEDDING_PROVIDER``'s, else the chat
    provider's where that offers embeddings. The chat provider's address is taken only for itself, and its key only for
    that address: never for another provider, nor for another address that ``LLM_EMBEDDING_BASE_URL`` names. An
    embedding key without an address of its own goes to the chat's address of the same provider."""
    provider = s.llm_embedding_provider
    if provider is None:
        unnamed = s.llm_provider is LLMProviderName.OPENAI_COMPATIBLE and not s.llm_embedding_model
        if s.llm_provider not in _EMBEDDING_MODELS or unnamed:
            return None
        provider = s.llm_provider
    same = provider is s.llm_provider
    return EmbeddingSettings(
        provider,
        s.llm_embedding_model or _EMBEDDING_MODELS.get(provider),
        s.llm_embedding_api_key or (s.llm_api_key if same and not _names_another_address(s) else None),
        s.llm_embedding_base_url or (s.llm_base_url if same else None),
    )


def _names_another_address(s: LLMSettings) -> bool:
    """Whether vectors are asked for at an address that is not the chat's."""
    own, chats = s.llm_embedding_base_url, s.llm_base_url
    return own is not None and own.rstrip("/") != (chats or "").rstrip("/")


def llm_problems(s: LLMSettings, core: CoreSettings) -> list[str]:
    # disabled is valid everywhere: an application that never calls a provider needs neither a key nor a model.
    problems = mode_problems("LLM_MODE", s.llm_mode, core.app_env)
    if s.llm_mode is Mode.DISABLED:
        return problems
    compatible = s.llm_provider is LLMProviderName.OPENAI_COMPATIBLE
    if s.llm_mode in (Mode.SANDBOX, Mode.LIVE):
        if s.llm_api_key is None and not compatible:  # a server of one's own may ask for none
            problems.append("LLM_API_KEY is required when LLM_MODE is sandbox or live")
        if not s.llm_model:
            problems.append("LLM_MODEL is required when LLM_MODE is sandbox or live")
        if not s.llm_base_url and compatible:
            problems.append("LLM_BASE_URL is required when LLM_PROVIDER is openai_compatible")
    if s.llm_effort is not None and s.llm_provider is not LLMProviderName.ANTHROPIC:
        problems.append("LLM_EFFORT must be empty unless LLM_PROVIDER is anthropic: it is sent to no other provider")
    problems += _reach_problems("LLM_API_KEY", s.llm_api_key, "LLM_BASE_URL", s.llm_base_url, core.app_env)
    return problems + _embedding_problems(s, core)


def _embedding_problems(s: LLMSettings, core: CoreSettings) -> list[str]:
    if s.llm_embedding_provider is LLMProviderName.ANTHROPIC:
        return ["LLM_EMBEDDING_PROVIDER must not be anthropic, which offers no embeddings"]
    chosen = embedding_settings(s)
    if chosen is None:
        own = [
            name
            for name, value in (
                ("LLM_EMBEDDING_MODEL", s.llm_embedding_model),
                ("LLM_EMBEDDING_API_KEY", s.llm_embedding_api_key),
                ("LLM_EMBEDDING_BASE_URL", s.llm_embedding_base_url),
            )
            if value
        ]
        if not own:
            return []
        if s.llm_provider is LLMProviderName.OPENAI_COMPATIBLE:
            return [f"LLM_EMBEDDING_MODEL is required when {own[0]} is set and LLM_PROVIDER is openai_compatible"]
        return [f"LLM_EMBEDDING_PROVIDER is required when {own[0]} is set: LLM_PROVIDER offers no embeddings"]
    problems = []
    compatible = chosen.provider is LLMProviderName.OPENAI_COMPATIBLE
    if s.llm_mode in (Mode.SANDBOX, Mode.LIVE):
        # What the chat provider lacks has been said of the LLM_ setting already.
        own_provider = chosen.provider is not s.llm_provider
        if chosen.api_key is None and own_provider and not compatible:
            problems.append("LLM_EMBEDDING_API_KEY is required when LLM_EMBEDDING_PROVIDER is not LLM_PROVIDER")
        elif chosen.api_key is None and _names_another_address(s) and not compatible:
            problems.append(
                "LLM_EMBEDDING_API_KEY is required when LLM_EMBEDDING_BASE_URL is not LLM_BASE_URL: LLM_API_KEY is "
                "sent to the chat's address only"
            )
        if chosen.base_url is None and own_provider and compatible:
            problems.append("LLM_EMBEDDING_BASE_URL is required when LLM_EMBEDDING_PROVIDER is openai_compatible")
        if not chosen.model:
            problems.append("LLM_EMBEDDING_MODEL is required when LLM_EMBEDDING_PROVIDER is openai_compatible")
    return problems + _reach_problems(
        "LLM_EMBEDDING_API_KEY",
        s.llm_embedding_api_key,
        "LLM_EMBEDDING_BASE_URL",
        s.llm_embedding_base_url,
        core.app_env,
    )


def _reach_problems(key_name: str, key: SecretStr | None, url_name: str, url: str | None, app_env: AppEnv) -> list[str]:
    """What is wrong with a key and an address a call would use; neither value is repeated."""
    problems = []
    # A key with other characters cannot be written into a header: every call would fail.
    if key is not None and not all("!" <= char <= "~" for char in secret(key)):
        problems.append(f"{key_name} must be printable ASCII without spaces")
    if url and not _is_provider_address(url, app_env):
        problems.append(
            f"{url_name} must be an https URL without credentials, query or fragment; http is accepted only to a "
            "loopback host, and only when APP_ENV is local or test"
        )
    return problems


def _is_provider_address(url: str, app_env: AppEnv) -> bool:
    """Whether the key and the user's words may be sent to ``url``: never in the clear over a network."""
    if any(char.isspace() or not char.isprintable() or char in "?#" for char in url):
        return False
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018 - reading it refuses a port out of range
    except ValueError:
        return False
    host = parts.hostname
    if not host or "@" in parts.netloc:
        return False
    if parts.scheme == "https":
        return True
    return parts.scheme == "http" and app_env in (AppEnv.LOCAL, AppEnv.TEST) and _is_loopback(host)


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:  # a name: what it resolves to is not asked
        return False


def llm_reservations(s: LLMSettings) -> list[Reservation]:
    """The request threads LLM checks and calls may hold until the provider answers."""
    return [
        Reservation("LLM_MAX_CONCURRENT_CHECKS", s.llm_max_concurrent_checks, "LLM checks"),
        Reservation(
            "LLM_MAX_CONCURRENT_CALLS",
            0,
            "calls to the language model, which a route runs on threads of its own (app.kernel.http.own_threads)",
        ),
    ]
