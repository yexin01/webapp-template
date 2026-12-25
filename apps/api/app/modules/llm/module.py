"""Wiring for the LLM module."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import cache
from typing import Any

from app.kernel.diagnostics import IntegrationInfo, IntegrationKey, IntegrationMode
from app.kernel.http.auth import AuthDeps
from app.kernel.infrastructure.config import Mode
from app.kernel.jobs import TIME_BUDGET_SECONDS, Job
from app.kernel.tenancy import TenantContext
from app.kernel.wiring import Contribution, Kernel, pick
from app.modules.llm.adapters import (
    AnthropicProvider,
    CompatibleEmbeddings,
    GeminiEmbeddings,
    GeminiProvider,
    HttpChatModel,
    HttpEmbeddings,
    HttpModelCheck,
    MistralEmbeddings,
    MistralProvider,
    MockChatModel,
    MockEmbeddingModel,
    MockLLMProvider,
    OpenAICompatibleProvider,
    OpenAIEmbeddings,
    OpenAIProvider,
    PgUsageRepository,
)
from app.modules.llm.domain import Effort
from app.modules.llm.ports import ChatModel, EmbeddingModel, LLMProvider
from app.modules.llm.probe import LLMProbe
from app.modules.llm.routes import build_router, build_usage_router
from app.modules.llm.service import EmbeddingService, LanguageModelService, LLMService, Places, UsageMeter
from app.modules.llm.settings import LLMProviderName, LLMSettings, embedding_settings

_ADAPTERS: dict[LLMProviderName, type[HttpChatModel]] = {
    LLMProviderName.ANTHROPIC: AnthropicProvider,
    LLMProviderName.OPENAI: OpenAIProvider,
    LLMProviderName.GEMINI: GeminiProvider,
    LLMProviderName.MISTRAL: MistralProvider,
    LLMProviderName.OPENAI_COMPATIBLE: OpenAICompatibleProvider,
}
_EMBEDDING_ADAPTERS: dict[LLMProviderName, type[HttpEmbeddings]] = {
    LLMProviderName.OPENAI: OpenAIEmbeddings,
    LLMProviderName.GEMINI: GeminiEmbeddings,
    LLMProviderName.MISTRAL: MistralEmbeddings,
    LLMProviderName.OPENAI_COMPATIBLE: CompatibleEmbeddings,
}


@dataclass
class LLMModule:
    service: LLMService
    language_model: LanguageModelService
    embeddings: EmbeddingService
    usage: UsageMeter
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
    embedding_model: EmbeddingModel | None = pick(overrides, "embedding_model", lambda: _embedding_model(settings))
    # The mock and a disabled provider hold nothing to close; an adapter that serves two ports is closed once.
    held = {id(it): it for it in (provider, chat_model, embedding_model) if isinstance(it, HttpModelCheck)}
    closers: list[Callable[[], None]] = [it.close for it in held.values()]
    meter = UsageMeter(
        kernel.transactions(PgUsageRepository),
        kernel.clock,
        tokens_per_user_per_day=settings.llm_tokens_per_user_per_day,
        tokens_global_per_day=settings.llm_tokens_global_per_day,
    )
    service = LLMService(
        provider,
        kernel.rate_limiter,
        kernel.analytics,
        transactions=kernel.store,
        checks_per_user_per_minute=settings.llm_checks_per_user_per_minute,
        checks_global_per_day=settings.llm_checks_global_per_day,
        max_concurrent_checks=settings.llm_max_concurrent_checks,
    )
    places = Places(settings.llm_max_concurrent_calls)  # generations and embeddings together
    language_model = LanguageModelService(
        chat_model,
        rate_limiter=kernel.rate_limiter,
        calls_per_user_per_minute=settings.llm_calls_per_user_per_minute,
        places=places,
        max_input_characters=settings.llm_max_input_characters,
        max_output_tokens=settings.llm_max_output_tokens,
        effort=Effort(settings.llm_effort) if settings.llm_effort else None,
        usage=meter,
    )
    embeddings = EmbeddingService(
        embedding_model, usage=meter, max_input_characters=settings.llm_max_input_characters, places=places
    )
    contribution = Contribution(
        routers=[
            build_router(service, auth, may_use_operator_tools),
            build_usage_router(meter, auth, kernel.request_transaction),
        ],
        probes=[LLMProbe(describe(settings), service)],
        closers=closers,
        jobs=[
            Job(
                "prune-llm-usage",
                "Delete the counts of the tokens used on days older than 400 days.",
                "45 4 * * *",
                lambda: {"llm_usage_rows": meter.prune(TIME_BUDGET_SECONDS)},
            )
        ],
    )
    return LLMModule(service, language_model, embeddings, meter, contribution)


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
    """The model that makes vectors: its adapter in sandbox and live, and in mock mode the mock, whatever provider is
    named, so that search works locally without a key."""
    if settings.llm_mode is Mode.MOCK:
        return MockEmbeddingModel()
    chosen = embedding_settings(settings)
    if settings.llm_mode is Mode.DISABLED or chosen is None or not chosen.model:
        return None
    return _EMBEDDING_ADAPTERS[chosen.provider](
        api_key=chosen.api_key.get_secret_value() if chosen.api_key else None,
        model=chosen.model,
        base_url=chosen.base_url,
        timeout_seconds=settings.llm_timeout_seconds,
        answer_timeout_seconds=settings.llm_answer_timeout_seconds,
    )


def describe(settings: LLMSettings) -> IntegrationInfo:
    mode = IntegrationMode(settings.llm_mode.value)
    if mode is IntegrationMode.DISABLED:
        return IntegrationInfo(IntegrationKey.LLM, "LLM provider", mode, ("Disabled: no provider is called",))
    chosen = embedding_settings(settings)
    vectors = f"{chosen.provider.value} {chosen.model}" if chosen else "none"
    effort = (f"Effort: {settings.llm_effort}",) if settings.llm_effort else ()
    target = (
        ("Mock provider",)
        if mode is IntegrationMode.MOCK
        else (
            f"Provider: {settings.llm_provider.value}",
            f"Model: {settings.llm_model}",
            *effort,
            f"Embeddings: {vectors}",
        )
    )
    limits = (
        f"Limits: {settings.llm_checks_per_user_per_minute}/min per user, "
        f"{settings.llm_checks_global_per_day}/day overall"
    )
    budgets = (
        f"Tokens a day: {settings.llm_tokens_per_user_per_day} per user, {settings.llm_tokens_global_per_day} overall"
    )
    return IntegrationInfo(IntegrationKey.LLM, "LLM provider", mode, (*target, limits, budgets))
