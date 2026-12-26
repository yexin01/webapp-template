"""Wiring for the search over the application's rows."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.kernel.http.auth import AuthDeps
from app.kernel.infrastructure.db import read_only_transactions, statement_timeout
from app.kernel.search_sources import SearchSources
from app.kernel.wiring import Contribution, Kernel, pick
from app.modules.app_search.routes import Admission, build_router
from app.modules.app_search.service import SOURCE_TIMEOUT_MS, AppSearchService
from app.modules.app_search.settings import AppSearchSettings
from app.modules.app_search.tools import build_model_tools  # pack:assistant


@dataclass
class AppSearchModule:
    service: AppSearchService
    # What the modules declared (``Contribution.search_sources``): the composition registers them once every
    # module is built, and the service reads them at each search.
    sources: SearchSources
    contribution: Contribution


def build_app_search(
    settings: AppSearchSettings, kernel: Kernel, auth: AuthDeps, overrides: Mapping[str, Any]
) -> AppSearchModule:
    sources = SearchSources()
    service = AppSearchService(
        sources,
        kernel.rate_limiter,
        searches_per_user_per_minute=settings.app_search_searches_per_user_per_minute,
        # Each source is asked with its transactions read-only, so one whose use case writes fails, and with the
        # statement timeout of a source, so one that is slow is cancelled alone (FIND-05).
        read_only=read_only_transactions,
        statement_timeout=statement_timeout,
        source_timeout_ms=pick(overrides, "app_search_source_timeout_ms", lambda: SOURCE_TIMEOUT_MS),
    )
    # As many at once as the request transactions admit, waiting as long for a place (request_scope.py).
    admission: Admission = pick(
        overrides,
        "app_search_admission",
        lambda: Admission(kernel.database.api_pool_size, kernel.database.connect_timeout),
    )
    contribution = Contribution(
        routers=[build_router(service, auth, admission)],
        model_tools=build_model_tools(service),  # pack:assistant
    )
    return AppSearchModule(service, sources, contribution)
