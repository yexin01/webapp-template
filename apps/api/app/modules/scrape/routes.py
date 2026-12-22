"""Reading web pages over HTTP: a page, and the pages of a site. POST, because the address is in the body: in a query
string it would reach logs and histories."""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the
# dependency aliases defined inside the router factories at definition time.

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.kernel.http.auth import AuthDeps, requires
from app.kernel.http.own_threads import OwnThreads
from app.kernel.http.schemas import StrictInput, errors
from app.kernel.tenancy import TenantContext
from app.modules.scrape.domain import MAX_ADDRESS, SCRAPE_RUN, PageSource, ScrapedPage, SitePages
from app.modules.scrape.service import ScrapeService

# What a read can answer: an address or a page that is never read (400), the caller's limit or the shared one (429),
# reading that is off or a site or provider that cannot be reached (503). An organization route adds 404 (TEN-05).
ERRORS = errors(400, 401, 403, 429, 503)
NOT_A_MEMBER = errors(404)


class ScrapeRequest(StrictInput):
    url: str = Field(min_length=1, max_length=MAX_ADDRESS)


class PageLink(BaseModel):
    url: str
    text: str


class WebPage(BaseModel):
    url: str
    final_url: str
    title: str
    description: str
    language: str
    markdown: str
    words: int
    links: list[PageLink]
    truncated: bool
    needs_javascript: bool
    fetched_at: datetime


class SitePageList(BaseModel):
    url: str
    source: PageSource
    pages: list[str]
    truncated: bool


def _page(page: ScrapedPage) -> WebPage:
    return WebPage(
        url=page.url,
        final_url=page.final_url,
        title=page.title,
        description=page.description,
        language=page.language,
        markdown=page.markdown,
        words=page.words,
        links=[PageLink(url=link.url, text=link.text) for link in page.links],
        truncated=page.truncated,
        needs_javascript=page.needs_javascript,
        fetched_at=page.fetched_at,
    )


def _pages(found: SitePages) -> SitePageList:
    return SitePageList(url=found.url, source=found.source, pages=list(found.pages), truncated=found.truncated)


def build_router(scrape: ScrapeService, auth: AuthDeps, threads: OwnThreads) -> APIRouter:
    # A read waits for someone else's server, so it runs on a thread of its own and holds no request-scoped
    # transaction. The service counts the caller's limits, so the routes are not counted as writes (SEC-09).
    router = APIRouter(tags=["scrape"], dependencies=[Depends(auth.authenticate)])
    Personal = Annotated[TenantContext, Depends(auth.personal)]
    Organization = Annotated[TenantContext, Depends(auth.organization)]

    @router.post(
        "/scrape",
        summary="Read A Web Page",
        response_model=WebPage,
        responses=ERRORS,
        dependencies=[requires(SCRAPE_RUN)],
    )
    async def run_scrape(body: ScrapeRequest, ctx: Personal) -> WebPage:
        """The page at url as Markdown, with its title and links."""
        return _page(await threads.run(lambda: scrape.read(ctx, body.url)))

    @router.post(
        "/orgs/{org_id}/scrape",
        summary="Read A Web Page For An Organization",
        response_model=WebPage,
        responses=ERRORS | NOT_A_MEMBER,
        dependencies=[requires(SCRAPE_RUN)],
    )
    async def run_organization_scrape(body: ScrapeRequest, ctx: Organization) -> WebPage:
        """The page at url as Markdown, with its title and links."""
        return _page(await threads.run(lambda: scrape.read(ctx, body.url)))

    @router.post(
        "/scrape/pages",
        summary="List A Site's Pages",
        response_model=SitePageList,
        responses=ERRORS,
        dependencies=[requires(SCRAPE_RUN)],
    )
    async def list_site_pages(body: ScrapeRequest, ctx: Personal) -> SitePageList:
        """The pages the site at url names in its sitemaps, else those the page at url links to."""
        return _pages(await threads.run(lambda: scrape.list_pages(ctx, body.url)))

    @router.post(
        "/orgs/{org_id}/scrape/pages",
        summary="List A Site's Pages For An Organization",
        response_model=SitePageList,
        responses=ERRORS | NOT_A_MEMBER,
        dependencies=[requires(SCRAPE_RUN)],
    )
    async def list_organization_site_pages(body: ScrapeRequest, ctx: Organization) -> SitePageList:
        """The pages the site at url names in its sitemaps, else those the page at url links to."""
        return _pages(await threads.run(lambda: scrape.list_pages(ctx, body.url)))

    return router
