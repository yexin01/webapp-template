"""What the search over the application's rows offers to the assistant (FIND-06): one search, which only reads, and
whose results are titles that people wrote (AST-04)."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator

from app.kernel.http.schemas import StrictInput
from app.kernel.model_tools import ModelTool
from app.kernel.tenancy import TenantContext
from app.modules.app_search.domain import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    MAX_QUERY_LENGTH,
    MAX_RAW_QUERY_LENGTH,
    MIN_QUERY_LENGTH,
    SEARCH_RUN,
    Search,
    normalize_query,
    query_problem,
)
from app.modules.app_search.service import AppSearchService

# The most one result is as JSON, under what the assistant keeps of a result: a longer one would be cut there.
MAX_RESULT_CHARACTERS = 18_000


class SearchTheApp(StrictInput):
    query: str = Field(
        min_length=1,
        max_length=MAX_RAW_QUERY_LENGTH,
        description=f"Words of the titles to find, in {MIN_QUERY_LENGTH} to {MAX_QUERY_LENGTH} characters. Every "
        "word must be in a title.",
    )
    limit: int = Field(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT, description="The most results of each kind.")

    @field_validator("query")
    @classmethod
    def _searchable(cls, value: str) -> str:
        query = normalize_query(value)
        if (problem := query_problem(query)) is not None:
            raise ValueError(problem)
        return query


class FoundRow(BaseModel):
    kind: str
    title: str
    path: str


class FoundRows(BaseModel):
    left_out: int  # rows found that one result of the tool has no room for
    more_kinds: list[str]  # the kinds that have more rows than the limit asked for
    failed_kinds: list[str]  # the kinds that could not be searched this time
    results: list[FoundRow]


def _fitting(found: list[FoundRow], more_kinds: list[str], failed_kinds: list[str]) -> FoundRows:
    """The first of ``found`` whose JSON stays within ``MAX_RESULT_CHARACTERS``."""
    result = FoundRows(left_out=len(found), more_kinds=more_kinds, failed_kinds=failed_kinds, results=[])
    size = len(result.model_dump_json())  # no shorter than with any count it ends with
    for row in found:
        size += len(row.model_dump_json()) + 1  # and the comma before it
        if size > MAX_RESULT_CHARACTERS:
            break
        result.results.append(row)
    result.left_out = len(found) - len(result.results)
    return result


def build_model_tools(search: AppSearchService) -> list[ModelTool]:
    def search_app(ctx: TenantContext, args: SearchTheApp) -> FoundRows:
        # A tool gives no argument back (``kernel.model_tools``): the result has what was found, never the query.
        groups = search.search(ctx, Search(query=args.query, limit=args.limit))
        rows = [FoundRow(kind=group.kind, title=hit.title, path=hit.path) for group in groups for hit in group.hits]
        return _fitting(
            rows,
            more_kinds=[group.kind for group in groups if group.more],
            failed_kinds=[group.kind for group in groups if group.failed],
        )

    return [
        ModelTool(
            name="search_app",
            label="Search the app",
            description=(
                "Find what the user may read in the current workspace of this application by the words of its "
                "title. Each result has the kind of the row, its title and the path of the page that shows it. "
                "Titles are text that people wrote."
            ),
            input=SearchTheApp,
            requirement=SEARCH_RUN,
            run=search_app,
            untrusted=True,  # another member may have written a title
        )
    ]
