"""Web search: one search, in the personal context and in an organization (WEB-02).

A ``POST``, so that a query reaches no access log. The provider is called on threads of its own (``OwnThreads``), so
a slow one holds no request thread and no request-scoped transaction.
"""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the
# dependency aliases defined inside the router factories at definition time.

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator

from app.kernel.errors import InvalidRequestError
from app.kernel.http.auth import AuthDeps, requires
from app.kernel.http.own_threads import OwnThreads
from app.kernel.http.schemas import StrictInput, errors
from app.kernel.tenancy import TenantContext
from app.modules.websearch.domain import (
    DEFAULT_RESULTS,
    MAX_DOMAINS,
    MAX_QUERY_LENGTH,
    MAX_RAW_QUERY_LENGTH,
    MAX_RESULTS,
    WEB_SEARCH_RUN,
    Freshness,
    WebSearch,
    normalize_domain,
    normalize_query,
)
from app.modules.websearch.service import WebSearchService

# The errors a search can answer (besides 422, and the 413 and 500 of any operation): 400 is a query the provider
# refused; 429 a limit (the caller's, the places, the day's or the provider's plan); 503 a disabled or unreachable
# provider or a refused key. An organization route also answers 404 to a caller who is not a member (TEN-05).
SEARCH_ERRORS = errors(400, 401, 403, 429, 503)
NOT_A_MEMBER = errors(404)


class WebSearchRequest(StrictInput):
    query: str = Field(
        min_length=1,
        max_length=MAX_RAW_QUERY_LENGTH,
        description=f"1 to {MAX_QUERY_LENGTH} characters once control characters are removed and each run of "
        "whitespace is one space. The search provider receives it. Brave refuses more than 75 words, after the search "
        "has counted against the limits.",
    )
    count: int = Field(default=DEFAULT_RESULTS, ge=1, le=MAX_RESULTS, description="The most results to return")
    freshness: Freshness | None = Field(
        default=None,
        description="Asks the provider for pages published in the last day, week, month or year; a result can still "
        "come without a date.",
    )
    # Their number is checked below: a bound in the schema ("maxItems") is one the contract check cannot compare.
    include_domains: list[str] = Field(
        default_factory=list,
        description=f"Only results from these host names and their subdomains, such as example.com. At most "
        f"{MAX_DOMAINS}; a leading www. is ignored.",
    )
    exclude_domains: list[str] = Field(
        default_factory=list,
        description=f"No results from these host names or their subdomains. At most {MAX_DOMAINS}; a leading www. is "
        "ignored.",
    )

    @field_validator("query")
    @classmethod
    def _normalized_query(cls, value: str) -> str:
        query = normalize_query(value)
        if not 1 <= len(query) <= MAX_QUERY_LENGTH:
            raise ValueError(f"A query has 1 to {MAX_QUERY_LENGTH} characters.")
        return query

    @field_validator("include_domains", "exclude_domains")
    @classmethod
    def _host_names(cls, value: list[str]) -> list[str]:
        if len(value) > MAX_DOMAINS:
            raise ValueError(f"Give at most {MAX_DOMAINS} domains.")
        try:
            return [normalize_domain(domain) for domain in value]
        except InvalidRequestError as exc:
            raise ValueError(exc.public_message) from None

    def to_search(self) -> WebSearch:
        return WebSearch(
            query=self.query,
            count=self.count,
            freshness=self.freshness,
            include_domains=tuple(self.include_domains),
            exclude_domains=tuple(self.exclude_domains),
            echo_query=True,  # a person reads the results, so the mock may name what they searched for
        )


class WebSearchResult(BaseModel):
    title: str = Field(description="Plain text, written by the page's author")
    url: str = Field(description="An http(s) address without credentials")
    snippet: str = Field(description="Plain text, written by the page's author")
    site: str = Field(description="The host of url, without www.")
    published_at: datetime | None = Field(description="When the page was published, if the provider said")


class WebSearchResponse(BaseModel):
    results: list[WebSearchResult]
    provider: str = Field(description="The provider that was searched: tavily, brave, exa, or mock")


def answer(search: WebSearchService, ctx: TenantContext, body: WebSearchRequest) -> WebSearchResponse:
    found = search.search(ctx, body.to_search())
    results = [
        WebSearchResult(title=r.title, url=r.url, snippet=r.snippet, site=r.site, published_at=r.published_at)
        for r in found
    ]
    return WebSearchResponse(results=results, provider=search.provider)


def build_router(search: WebSearchService, auth: AuthDeps, threads: OwnThreads) -> APIRouter:
    # Calls an external provider, so no request-scoped transaction.
    router = APIRouter(tags=["websearch"])
    Personal = Annotated[TenantContext, Depends(auth.personal)]
    Organization = Annotated[TenantContext, Depends(auth.organization)]

    @router.post(
        "/websearch",
        summary="Run Web Search",
        response_model=WebSearchResponse,
        responses=SEARCH_ERRORS,
        dependencies=[requires(WEB_SEARCH_RUN)],
    )
    async def run_web_search(body: WebSearchRequest, ctx: Personal) -> WebSearchResponse:
        """Search the web. The query goes to the search provider, which sees every one."""
        return await threads.run(lambda: answer(search, ctx, body))

    @router.post(
        "/orgs/{org_id}/websearch",
        summary="Run Org Web Search",
        response_model=WebSearchResponse,
        responses={**SEARCH_ERRORS, **NOT_A_MEMBER},
        dependencies=[requires(WEB_SEARCH_RUN)],
    )
    async def run_org_web_search(body: WebSearchRequest, ctx: Organization) -> WebSearchResponse:
        """Search the web as a member of the organization. The limits are the user's and everyone's."""
        return await threads.run(lambda: answer(search, ctx, body))

    return router
