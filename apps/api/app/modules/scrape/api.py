"""What other modules may use of scrape (ADR-0003): reading a page or listing a site's pages, within the caller's
permission and limits."""

from app.modules.scrape.domain import Link, PageSource, ProviderUnavailableError, ScrapedPage, SitePages
from app.modules.scrape.service import ScrapeService

__all__ = ["Link", "PageSource", "ProviderUnavailableError", "ScrapeService", "ScrapedPage", "SitePages"]
