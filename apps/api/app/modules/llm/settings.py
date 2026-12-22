"""LLM configuration (DEC-006: the provider is chosen by the adopter)."""

from __future__ import annotations

import ipaddress
from enum import StrEnum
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


class LLMSettings(BaseModel):
    llm_mode: Mode = Mode.MOCK
    llm_provider: LLMProviderName = LLMProviderName.ANTHROPIC
    llm_api_key: SecretStr | None = None
    llm_model: str | None = None
    # In place of the provider's own address: a gateway, a regional endpoint, or the server itself.
    llm_base_url: str | None = None
    llm_timeout_seconds: float = Field(default=30.0, gt=0, le=120)  # a connectivity check, its retries included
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


def llm_problems(s: LLMSettings, core: CoreSettings) -> list[str]:
    # disabled is valid everywhere: the integration is only a connectivity check, so an
    # application that never calls a provider needs neither a key nor a model.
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
    # A key with other characters cannot be written into a header: every call would fail.
    if s.llm_api_key is not None and not all("!" <= char <= "~" for char in secret(s.llm_api_key)):
        problems.append("LLM_API_KEY must be printable ASCII without spaces")
    if s.llm_base_url and not _is_provider_address(s.llm_base_url, core.app_env):
        problems.append(
            "LLM_BASE_URL must be an https URL without credentials, query or fragment; http is accepted only to a "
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
