"""Wiring for the scrape module."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from app.kernel.diagnostics import IntegrationInfo, IntegrationKey, IntegrationMode
from app.kernel.http.auth import AuthDeps
from app.kernel.http.own_threads import OwnThreads
from app.kernel.infrastructure.config import Mode, secret
from app.kernel.infrastructure.public_http import PublicHttp
from app.kernel.wiring import Contribution, Kernel, pick
from app.modules.scrape.adapters.direct import DirectReader
from app.modules.scrape.adapters.firecrawl import FirecrawlReader
from app.modules.scrape.adapters.mock import MockReader
from app.modules.scrape.adapters.robots import Robots
from app.modules.scrape.adapters.sitemaps import SiteReader
from app.modules.scrape.ports import PageReader, SiteLister
from app.modules.scrape.probe import ScrapeProbe
from app.modules.scrape.routes import build_router
from app.modules.scrape.service import ScrapeService
from app.modules.scrape.settings import ScrapeProviderName, ScrapeSettings
from app.modules.scrape.tools import build_model_tools  # pack:assistant


@dataclass
class ScrapeModule:
    service: ScrapeService
    contribution: Contribution


def build_scrape(
    settings: ScrapeSettings, kernel: Kernel, auth: AuthDeps, overrides: Mapping[str, Any]
) -> ScrapeModule:
    """``public_http`` (an override) is for tests, which serve from the loopback address; the product passes only the
    user agent."""
    http: PublicHttp = pick(overrides, "public_http", lambda: PublicHttp(settings.scrape_user_agent))
    reader, lister = _providers(settings, http)
    closers: list[Callable[[], None]] = [] if reader is None else [reader.close]
    service = ScrapeService(
        reader,
        lister,
        kernel.rate_limiter,
        kernel.clock,
        pages_per_user_per_minute=settings.scrape_pages_per_user_per_minute,
        pages_per_user_per_day=settings.scrape_pages_per_user_per_day,
        pages_global_per_day=settings.scrape_pages_global_per_day,
        max_concurrent_pages=settings.scrape_max_concurrent_pages,
    )
    contribution = Contribution(
        routers=[build_router(service, auth, OwnThreads(settings.scrape_max_concurrent_pages))],
        probes=[
            ScrapeProbe(describe(settings), reader.remaining_credits if isinstance(reader, FirecrawlReader) else None)
        ],
        closers=closers,
        model_tools=build_model_tools(service) if reader else [],  # pack:assistant
    )
    return ScrapeModule(service, contribution)


def _providers(settings: ScrapeSettings, http: PublicHttp) -> tuple[PageReader | None, SiteLister | None]:
    """What reads a page and what lists a site's pages. A list is always the API's own reading: Firecrawl reads
    pages."""
    if settings.scrape_mode is Mode.DISABLED:
        return None, None
    if settings.scrape_mode is Mode.MOCK:
        mock = MockReader(http)
        return mock, mock
    robots = Robots(http, settings.scrape_product_token)
    direct = DirectReader(
        http, robots, max_bytes=settings.scrape_max_bytes, timeout_seconds=settings.scrape_timeout_seconds
    )
    if settings.scrape_provider is ScrapeProviderName.DIRECT:
        return direct, SiteReader(direct)
    firecrawl = FirecrawlReader(
        api_key=secret(settings.scrape_api_key),
        http=http,
        robots=robots,
        timeout_seconds=settings.scrape_timeout_seconds,
    )
    return firecrawl, SiteReader(direct)


def describe(settings: ScrapeSettings) -> IntegrationInfo:
    mode = IntegrationMode(settings.scrape_mode.value)
    firecrawl = settings.scrape_provider is ScrapeProviderName.FIRECRAWL
    name = "Firecrawl" if firecrawl else "The API's own fetcher"
    if mode is IntegrationMode.DISABLED:
        return IntegrationInfo(IntegrationKey.SCRAPE, name, mode, ("Disabled: no web page is read",))
    if mode is IntegrationMode.MOCK:
        return IntegrationInfo(IntegrationKey.SCRAPE, name, mode, ("Mock pages: nothing leaves the process",))
    details = (f"Sites see: {settings.scrape_user_agent}", "Provider: " + settings.scrape_provider.value)
    return IntegrationInfo(IntegrationKey.SCRAPE, name, mode, details)
