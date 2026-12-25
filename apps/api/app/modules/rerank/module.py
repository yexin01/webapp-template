"""Wiring for reranking."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from app.kernel.diagnostics import IntegrationInfo, IntegrationKey, IntegrationMode
from app.kernel.http.auth import AuthDeps
from app.kernel.http.own_threads import OwnThreads
from app.kernel.infrastructure.config import Mode, secret
from app.kernel.wiring import Contribution, Kernel, pick
from app.modules.rerank.adapters import (
    CohereReranker,
    CompatibleReranker,
    HttpReranker,
    JinaReranker,
    MockReranker,
    VoyageReranker,
)
from app.modules.rerank.ports import Reranker
from app.modules.rerank.probe import RerankProbe
from app.modules.rerank.routes import build_router
from app.modules.rerank.service import RerankService
from app.modules.rerank.settings import RerankProviderName, RerankSettings, model_of

_ADAPTERS: Mapping[RerankProviderName, Callable[..., Reranker]] = {
    RerankProviderName.COHERE: CohereReranker,
    RerankProviderName.VOYAGE: VoyageReranker,
    RerankProviderName.JINA: JinaReranker,
    RerankProviderName.COMPATIBLE: CompatibleReranker,
}


@dataclass
class RerankModule:
    service: RerankService
    contribution: Contribution


def build_rerank(
    settings: RerankSettings, kernel: Kernel, auth: AuthDeps, overrides: Mapping[str, Any]
) -> RerankModule:
    reranker: Reranker | None = pick(overrides, "reranker", lambda: _reranker(settings))
    closers: list[Callable[[], None]] = []
    if isinstance(reranker, HttpReranker):  # the mock and a disabled reranker hold nothing to close
        closers.append(reranker.close)
    service = RerankService(
        reranker,
        kernel.rate_limiter,
        max_document_characters=settings.rerank_max_document_characters,
        calls_per_user_per_minute=settings.rerank_calls_per_user_per_minute,
        calls_per_user_per_day=settings.rerank_calls_per_user_per_day,
        calls_global_per_day=settings.rerank_calls_global_per_day,
        max_concurrent_calls=settings.rerank_max_concurrent_calls,
    )
    threads = OwnThreads(settings.rerank_max_concurrent_calls)
    contribution = Contribution(
        routers=[build_router(service, auth, threads)],
        probes=[RerankProbe(describe(settings), service)],
        closers=closers,
    )
    return RerankModule(service, contribution)


def _reranker(settings: RerankSettings) -> Reranker | None:
    if settings.rerank_mode is Mode.DISABLED:
        return None
    if settings.rerank_mode is Mode.MOCK:
        return MockReranker()
    options: dict[str, Any] = {
        "api_key": secret(settings.rerank_api_key) or None,
        "model": model_of(settings),
        "timeout_seconds": settings.rerank_timeout_seconds,
    }
    if settings.rerank_base_url:  # else the provider's own, which its adapter knows
        options["base_url"] = settings.rerank_base_url
    return _ADAPTERS[settings.rerank_provider](**options)


def describe(settings: RerankSettings) -> IntegrationInfo:
    """What the integrations page shows: the provider, the model and the limits. Never the key or the address, which
    can hold one."""
    mode = IntegrationMode(settings.rerank_mode.value)
    if mode is IntegrationMode.DISABLED:
        return IntegrationInfo(IntegrationKey.RERANK, "Reranking", mode, ("Disabled: no provider is called",))
    target: tuple[str, ...] = ("Mock provider",)
    if mode is not IntegrationMode.MOCK:
        model = model_of(settings) or "the server's own"
        target = (f"Provider: {settings.rerank_provider.value}", f"Model: {model}")
    limits = (
        f"Limits: {settings.rerank_calls_per_user_per_minute}/min and "
        f"{settings.rerank_calls_per_user_per_day}/day per user, "
        f"{settings.rerank_calls_global_per_day}/day overall"
    )
    return IntegrationInfo(IntegrationKey.RERANK, "Reranking", mode, (*target, limits))
