"""Wiring for the LLM module."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from app.kernel.diagnostics import IntegrationInfo, IntegrationKey, IntegrationMode
from app.kernel.http.auth import AuthDeps
from app.kernel.infrastructure.config import Mode
from app.kernel.tenancy import TenantContext
from app.kernel.wiring import Contribution, Kernel, pick
from app.modules.llm.adapters import (
    AnthropicProvider,
    HttpModelCheck,
    MockChatModel,
    MockEmbeddingModel,
    MockLLMProvider,
    OpenAIProvider,
)
from app.modules.llm.ports import ChatModel, EmbeddingModel, LLMProvider
from app.modules.llm.probe import LLMProbe
from app.modules.llm.routes import build_router
from app.modules.llm.service import EmbeddingService, LanguageModelService, LLMService
from app.modules.llm.settings import LLMProviderName, LLMSettings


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
    provider: LLMProvider | None = pick(overrides, "llm_provider", lambda: _provider(settings))
    closers: list[Callable[[], None]] = []
    if isinstance(provider, HttpModelCheck):  # the mock and a disabled provider hold nothing to close
        closers.append(provider.close)
    service = LLMService(
        provider,
        kernel.rate_limiter,
        kernel.analytics,
        transactions=kernel.store,
        checks_per_user_per_minute=settings.llm_checks_per_user_per_minute,
        checks_global_per_day=settings.llm_checks_global_per_day,
        max_concurrent_checks=settings.llm_max_concurrent_checks,
    )
    chat_model: ChatModel | None = pick(overrides, "chat_model", lambda: _chat_model(settings))
    embedding_model: EmbeddingModel | None = pick(overrides, "embedding_model", lambda: _embedding_model(settings))
    contribution = Contribution(
        routers=[build_router(service, auth, may_use_operator_tools)],
        probes=[LLMProbe(describe(settings), service)],
        closers=closers,
    )
    return LLMModule(service, LanguageModelService(chat_model), EmbeddingService(embedding_model), contribution)


def _provider(settings: LLMSettings) -> LLMProvider | None:
    if settings.llm_mode is Mode.DISABLED:
        return None
    if settings.llm_mode is Mode.MOCK or settings.llm_api_key is None or not settings.llm_model:
        return MockLLMProvider()
    cls = AnthropicProvider if settings.llm_provider is LLMProviderName.ANTHROPIC else OpenAIProvider
    return cls(
        api_key=settings.llm_api_key.get_secret_value(),
        model=settings.llm_model,
        timeout_seconds=settings.llm_timeout_seconds,
    )


def _chat_model(settings: LLMSettings) -> ChatModel | None:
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
