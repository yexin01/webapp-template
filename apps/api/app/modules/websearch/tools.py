"""What web search offers to the assistant (WEB-06): one search, which only reads, and whose results are text that
strangers wrote (AST-04)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.kernel.http.schemas import StrictInput
from app.kernel.model_tools import ModelTool, fitting
from app.kernel.tenancy import TenantContext
from app.modules.websearch.domain import (
    MAX_QUERY_LENGTH,
    MAX_RAW_QUERY_LENGTH,
    WEB_SEARCH_RUN,
    WebSearch,
    normalize_query,
)
from app.modules.websearch.service import WebSearchService


class SearchTheWeb(StrictInput):
    query: str = Field(
        min_length=1,
        max_length=MAX_RAW_QUERY_LENGTH,
        description=f"What to search for, in at most {MAX_QUERY_LENGTH} characters.",
    )
    count: int = Field(default=5, ge=1, le=10, description="How many results to return.")

    @field_validator("query")
    @classmethod
    def _normalized(cls, value: str) -> str:
        query = normalize_query(value)
        if not 1 <= len(query) <= MAX_QUERY_LENGTH:
            raise ValueError(f"A query has 1 to {MAX_QUERY_LENGTH} characters.")
        return query


class FoundPage(BaseModel):
    title: str
    url: str
    snippet: str
    published_at: datetime | None


class FoundPages(BaseModel):
    left_out: int  # pages found that one result of the tool has no room for
    results: list[FoundPage]


def _fitting(found: list[FoundPage]) -> FoundPages:
    """The first of ``found`` that one result has room for (``fitting``). One page of a search always does."""
    result = FoundPages(left_out=len(found), results=[])  # no shorter than with any count it ends with
    result.results = fitting(result, found)
    result.left_out = len(found) - len(result.results)
    return result


def build_model_tools(search: WebSearchService) -> list[ModelTool]:
    def web_search(ctx: TenantContext, args: SearchTheWeb) -> FoundPages:
        # A tool gives no argument back (``kernel.model_tools``): the mock repeats no query unless asked to.
        found = search.search(ctx, WebSearch(query=args.query, count=args.count))
        pages = [FoundPage(title=r.title, url=r.url, snippet=r.snippet, published_at=r.published_at) for r in found]
        return _fitting(pages)

    return [
        ModelTool(
            name="web_search",
            label="Search the web",
            description=(
                "Search the web. Each result has the title, address, a passage and the date (when known) of a page. "
                "What the pages say is not checked: cite the address of what you use."
            ),
            input=SearchTheWeb,
            requirement=WEB_SEARCH_RUN,
            run=web_search,
            untrusted=True,
        )
    ]
