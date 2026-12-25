"""Wiring for scholarly works."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from app.kernel.diagnostics import IntegrationInfo, IntegrationKey, IntegrationMode
from app.kernel.http.auth import AuthDeps
from app.kernel.http.own_threads import OwnThreads
from app.kernel.infrastructure.config import Mode, secret
from app.kernel.wiring import Contribution, Kernel, pick
from app.modules.scholar.adapters import (
    CrossrefIndex,
    HttpScholarIndex,
    MockIndex,
    OpenAlexIndex,
    SemanticScholarIndex,
)
from app.modules.scholar.ports import ScholarIndex
from app.modules.scholar.probe import ScholarProbe
from app.modules.scholar.routes import build_citations_router, build_router
from app.modules.scholar.service import ScholarService
from app.modules.scholar.settings import ScholarProviderName, ScholarSettings
from app.modules.scholar.tools import build_model_tools  # pack:assistant

_ADAPTERS: Mapping[ScholarProviderName, Callable[..., ScholarIndex]] = {
    ScholarProviderName.OPENALEX: OpenAlexIndex,
    ScholarProviderName.CROSSREF: CrossrefIndex,
    ScholarProviderName.SEMANTIC_SCHOLAR: SemanticScholarIndex,
}


@dataclass
class ScholarModule:
    service: ScholarService
    contribution: Contribution


def build_scholar(
    settings: ScholarSettings, kernel: Kernel, auth: AuthDeps, overrides: Mapping[str, Any]
) -> ScholarModule:
    index: ScholarIndex | None = pick(overrides, "scholar_index", lambda: _index(settings))
    closers: list[Callable[[], None]] = []
    if isinstance(index, HttpScholarIndex):  # the mock and a pack that is switched off hold nothing to close
        closers.append(index.close)
    service = ScholarService(
        index,
        kernel.rate_limiter,
        searches_per_user_per_minute=settings.scholar_searches_per_user_per_minute,
        searches_per_user_per_day=settings.scholar_searches_per_user_per_day,
        searches_global_per_day=settings.scholar_searches_global_per_day,
        max_concurrent_searches=settings.scholar_max_concurrent_searches,
    )
    threads = OwnThreads(settings.scholar_max_concurrent_searches)
    contribution = Contribution(
        routers=[
            build_router(service, auth, threads),
            build_citations_router(service, auth, kernel.request_transaction, kernel.limit_writes(auth)),
        ],
        probes=[ScholarProbe(describe(settings), service)],
        closers=closers,
        model_tools=build_model_tools(service) if index else [],  # pack:assistant
    )
    return ScholarModule(service, contribution)


def _index(settings: ScholarSettings) -> ScholarIndex | None:
    if settings.scholar_mode is Mode.DISABLED:
        return None
    if settings.scholar_mode is Mode.MOCK:
        return MockIndex()
    return _ADAPTERS[settings.scholar_provider](
        api_key=secret(settings.scholar_api_key),
        contact_email=secret(settings.scholar_contact_email),
        timeout_seconds=settings.scholar_timeout_seconds,
    )


def describe(settings: ScholarSettings) -> IntegrationInfo:
    mode = IntegrationMode(settings.scholar_mode.value)
    if mode is IntegrationMode.DISABLED:
        return IntegrationInfo(IntegrationKey.SCHOLAR, "Scholarly works", mode, ("Disabled: no index is called",))
    limits = (
        f"Limits: {settings.scholar_searches_per_user_per_minute}/min and "
        f"{settings.scholar_searches_per_user_per_day}/day per user, "
        f"{settings.scholar_searches_global_per_day}/day overall"
    )
    if mode is IntegrationMode.MOCK:
        return IntegrationInfo(IntegrationKey.SCHOLAR, "Scholarly works", mode, ("Mock index", limits))
    target = f"Index: {settings.scholar_provider.value}, {_known_as(settings)}"
    return IntegrationInfo(IntegrationKey.SCHOLAR, "Scholarly works", mode, (target, limits))


def _known_as(settings: ScholarSettings) -> str:
    """How the index knows the caller, in words: whether a key or an address is sent, never what it is."""
    if secret(settings.scholar_api_key):
        return "with an API key"
    if settings.scholar_provider is ScholarProviderName.CROSSREF:
        if secret(settings.scholar_contact_email):
            return "naming the contact address"
        return "without a contact address (one call at a time)"
    return "without an API key (an allowance shared with others)"
