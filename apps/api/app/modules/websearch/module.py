"""Wiring for web search."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from app.kernel.diagnostics import IntegrationInfo, IntegrationKey, IntegrationMode
from app.kernel.http.auth import AuthDeps
from app.kernel.http.own_threads import OwnThreads
from app.kernel.infrastructure.config import Mode, secret
from app.kernel.wiring import Contribution, Kernel, pick
from app.modules.websearch.adapters import BraveSearch, ExaSearch, HttpSearchEngine, MockSearch, TavilySearch
from app.modules.websearch.ports import SearchEngine
from app.modules.websearch.probe import WebSearchProbe
from app.modules.websearch.routes import build_router
from app.modules.websearch.service import WebSearchService
from app.modules.websearch.settings import SearchProviderName, WebSearchSettings
from app.modules.websearch.tools import build_model_tools  # pack:assistant

_ADAPTERS: Mapping[SearchProviderName, Callable[..., SearchEngine]] = {
    SearchProviderName.TAVILY: TavilySearch,
    SearchProviderName.BRAVE: BraveSearch,
    SearchProviderName.EXA: ExaSearch,
}


@dataclass
class WebSearchModule:
    service: WebSearchService
    contribution: Contribution


def build_websearch(
    settings: WebSearchSettings, kernel: Kernel, auth: AuthDeps, overrides: Mapping[str, Any]
) -> WebSearchModule:
    engine: SearchEngine | None = pick(overrides, "search_engine", lambda: _engine(settings))
    closers: list[Callable[[], None]] = []
    if isinstance(engine, HttpSearchEngine):  # the mock and a disabled search hold nothing to close
        closers.append(engine.close)
    service = WebSearchService(
        engine,
        kernel.rate_limiter,
        searches_per_user_per_minute=settings.websearch_searches_per_user_per_minute,
        searches_per_user_per_day=settings.websearch_searches_per_user_per_day,
        searches_global_per_day=settings.websearch_searches_global_per_day,
        max_concurrent_searches=settings.websearch_max_concurrent_searches,
    )
    threads = OwnThreads(settings.websearch_max_concurrent_searches)
    contribution = Contribution(
        routers=[build_router(service, auth, threads)],
        probes=[WebSearchProbe(describe(settings), service)],
        closers=closers,
        model_tools=build_model_tools(service) if engine else [],  # pack:assistant
    )
    return WebSearchModule(service, contribution)


def _engine(settings: WebSearchSettings) -> SearchEngine | None:
    if settings.websearch_mode is Mode.DISABLED:
        return None
    if settings.websearch_mode is Mode.MOCK:
        return MockSearch()
    return _ADAPTERS[settings.websearch_provider](
        api_key=secret(settings.websearch_api_key), timeout_seconds=settings.websearch_timeout_seconds
    )


def describe(settings: WebSearchSettings) -> IntegrationInfo:
    mode = IntegrationMode(settings.websearch_mode.value)
    if mode is IntegrationMode.DISABLED:
        return IntegrationInfo(IntegrationKey.WEB_SEARCH, "Web search", mode, ("Disabled: no provider is called",))
    target = "Mock provider" if mode is IntegrationMode.MOCK else f"Provider: {settings.websearch_provider.value}"
    limits = (
        f"Limits: {settings.websearch_searches_per_user_per_minute}/min and "
        f"{settings.websearch_searches_per_user_per_day}/day per user, "
        f"{settings.websearch_searches_global_per_day}/day overall"
    )
    return IntegrationInfo(IntegrationKey.WEB_SEARCH, "Web search", mode, (target, limits))
