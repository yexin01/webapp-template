"""Wiring for the LLM module."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import cache
from typing import Any

from app.kernel.diagnostics import IntegrationInfo, IntegrationKey, IntegrationMode
from app.kernel.http.auth import AuthDeps
from app.kernel.infrastructure.config import Mode
from app.kernel.tenancy import TenantContext
from app.kernel.wiring import Contribution, Kernel, pick
from app.modules.llm.adapters import (
    AnthropicProvider,
    GeminiProvider,
    HttpChatModel,
    HttpModelCheck,
    MistralProvider,
    MockChatModel,
    MockEmbeddingModel,
    MockLLMProvider,
    OpenAICompatibleProvider,
    OpenAIProvider,
)
from app.modules.llm.ports import ChatModel, EmbeddingModel, LLMProvider
from app.modules.llm.probe import LLMProbe
from app.modules.llm.routes import build_router
from app.modules.llm.service import EmbeddingService, LanguageModelService, LLMService
from app.modules.llm.settings import LLMProviderName, LLMSettings

_ADAPTERS: dict[LLMProviderName, type[HttpChatModel]] = {
    LLMProviderName.ANTHROPIC: AnthropicProvider,
    LLMProviderName.OPENAI: OpenAIProvider,
    LLMProviderName.GEMINI: GeminiProvider,
    LLMProviderName.MISTRAL: MistralProvider,
    LLMProviderName.OPENAI_COMPATIBLE: OpenAICompatibleProvider,
}


@dataclass
class LLMModule:
    service: LLMService
    language_model: LanguageModelService
    embeddings: EmbeddingService
    contribution: Contribution


def build_llm(
    settings: LLMSettings,
    kernel: Kernel,
    auth: AuthDeps,
    overrides: Mapping[str, Any],
    may_use_operator_tools: Callable[[TenantContext], bool],
) -> LLMModule:
    """``may_use_operator_tools`` is the diagnostics policy, passed in by the composition root: the route is
    refused (404) to every caller it says no to."""
    configured = cache(lambda: _provider(settings))  # one adapter, one client: the check's and the calls'
    provider: LLMProvider | None = pick(overrides, "llm_provider", configured)
    chat_model: ChatModel | None = pick(overrides, "chat_model", lambda: _chat_model(settings, provider))
    # The mock and a disabled provider hold nothing to close; an adapter that serves both ports is closed once.
    held = {id(it): it for it in (provider, chat_model) if isinstance(it, HttpModelCheck)}
    closers: list[Callable[[], None]] = [it.close for it in held.values()]
    service = LLMService(
        provider,
        kernel.rate_limiter,
        kernel.analytics,
        transactions=kernel.store,
        checks_per_user_per_minute=settings.llm_checks_per_user_per_minute,
        checks_global_per_day=settings.llm_checks_global_per_day,
        max_concurrent_checks=settings.llm_max_concurrent_checks,
    )
    language_model = LanguageModelService(
        chat_model,
        rate_limiter=kernel.rate_limiter,
        calls_per_user_per_minute=settings.llm_calls_per_user_per_minute,
        max_concurrent_calls=settings.llm_max_concurrent_calls,
        max_input_characters=settings.llm_max_input_characters,
        max_output_tokens=settings.llm_max_output_tokens,
    )
    embedding_model: EmbeddingModel | None = pick(overrides, "embedding_model", lambda: _embedding_model(settings))
    contribution = Contribution(
        routers=[build_router(service, auth, may_use_operator_tools)],
        probes=[LLMProbe(describe(settings), service)],
        closers=closers,
    )
    return LLMModule(service, language_model, EmbeddingService(embedding_model), contribution)


def _provider(settings: LLMSettings) -> LLMProvider | None:
    """The configured provider: its adapter in sandbox and live, the mock in mock mode."""
    if settings.llm_mode is Mode.DISABLED:
        return None
    compatible = settings.llm_provider is LLMProviderName.OPENAI_COMPATIBLE
    incomplete = not settings.llm_model or (settings.llm_api_key is None and not compatible)
    if settings.llm_mode is Mode.MOCK or incomplete:
        return MockLLMProvider()
    return _ADAPTERS[settings.llm_provider](
        api_key=settings.llm_api_key.get_secret_value() if settings.llm_api_key else None,
        model=settings.llm_model or "",
        base_url=settings.llm_base_url,
        timeout_seconds=settings.llm_timeout_seconds,
        answer_timeout_seconds=settings.llm_answer_timeout_seconds,
    )


def _chat_model(settings: LLMSettings, provider: LLMProvider | None) -> ChatModel | None:
    """The model that writes: the provider's adapter, or the mock in mock mode."""
    if isinstance(provider, HttpChatModel):
        return provider
    return MockChatModel() if settings.llm_mode is Mode.MOCK else None


def _embedding_model(settings: LLMSettings) -> EmbeddingModel | None:
    return MockEmbeddingModel() if settings.llm_mode is Mode.MOCK else None


def describe(settings: LLMSettings) -> IntegrationInfo:
    mode = IntegrationMode(settings.llm_mode.value)
    if mode is IntegrationMode.DISABLED:
        return IntegrationInfo(IntegrationKey.LLM, "LLM provider", mode, ("Disabled: no provider is called",))
    target = (
        ("Mock provider",)
        if mode is IntegrationMode.MOCK
        else (f"Provider: {settings.llm_provider.value}", f"Model: {settings.llm_model}")
    )
    limits = (
        f"Limits: {settings.llm_checks_per_user_per_minute}/min per user, "
        f"{settings.llm_checks_global_per_day}/day overall"
    )
    return IntegrationInfo(IntegrationKey.LLM, "LLM provider", mode, (*target, limits))
