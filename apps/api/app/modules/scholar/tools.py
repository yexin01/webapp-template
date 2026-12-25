"""What scholarly works offer to the assistant (SCH-06): one search, which only reads, and whose results are text that
strangers wrote (AST-04)."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator

from app.kernel.http.schemas import StrictInput
from app.kernel.model_tools import ModelTool
from app.kernel.tenancy import TenantContext
from app.modules.scholar.domain import (
    MAX_QUERY_LENGTH,
    MAX_RAW_QUERY_LENGTH,
    MAX_YEAR,
    MIN_YEAR,
    SCHOLAR_RUN,
    Work,
    WorkSearch,
    as_text,
    normalize_query,
)
from app.modules.scholar.service import ScholarService

# The most one result is as JSON, under what the assistant keeps of a result: a longer one would be cut there.
MAX_RESULT_CHARACTERS = 18_000
# What the model reads of a work: its first authors by name, and the start of its abstract.
NAMED_AUTHORS = 3
MAX_ABSTRACT_CHARACTERS = 600


class SearchPapers(StrictInput):
    query: str = Field(
        min_length=1,
        max_length=MAX_RAW_QUERY_LENGTH,
        description=f"What to search for, in at most {MAX_QUERY_LENGTH} characters.",
    )
    count: int = Field(default=5, ge=1, le=10, description="How many works to return.")
    year_from: int | None = Field(
        default=None, ge=MIN_YEAR, le=MAX_YEAR, description="Leave out works published before this year."
    )

    @field_validator("query")
    @classmethod
    def _normalized(cls, value: str) -> str:
        query = normalize_query(value)
        if not 1 <= len(query) <= MAX_QUERY_LENGTH:
            raise ValueError(f"A query has 1 to {MAX_QUERY_LENGTH} characters.")
        return query


class FoundPaper(BaseModel):
    title: str
    authors: list[str]  # the first of them, by name
    more_authors: int  # how many more the work has
    year: int | None
    venue: str
    url: str | None  # where the work is: the address of its DOI when it has one
    abstract: str  # its start
    retracted: bool | None  # retracted, withdrawn or removed, as the index says it: None where it does not say


class FoundPapers(BaseModel):
    left_out: int  # works found that one result of the tool has no room for
    results: list[FoundPaper]


def _paper(work: Work) -> FoundPaper:
    return FoundPaper(
        title=work.title,
        authors=[author.name for author in work.authors[:NAMED_AUTHORS]],
        more_authors=max(0, len(work.authors) - NAMED_AUTHORS) + work.authors_left_out,
        year=work.year,
        venue=work.venue,
        url=work.url,
        abstract=as_text(work.abstract, MAX_ABSTRACT_CHARACTERS),
        retracted=work.retracted,
    )


def _fitting(found: list[FoundPaper]) -> FoundPapers:
    """The first of ``found`` whose JSON stays within ``MAX_RESULT_CHARACTERS``. One work of a search always does."""
    result = FoundPapers(left_out=len(found), results=[])
    size = len(result.model_dump_json())  # no shorter than with any count it ends with
    for paper in found:
        size += len(paper.model_dump_json()) + 1  # and the comma before it
        if size > MAX_RESULT_CHARACTERS:
            break
        result.results.append(paper)
    result.left_out = len(found) - len(result.results)
    return result


def build_model_tools(scholar: ScholarService) -> list[ModelTool]:
    def search_papers(ctx: TenantContext, args: SearchPapers) -> FoundPapers:
        # A tool gives no argument back (``kernel.model_tools``): the mock repeats no query unless asked to.
        found = scholar.search(ctx, WorkSearch(query=args.query, count=args.count, year_from=args.year_from))
        return _fitting([_paper(work) for work in found])

    return [
        ModelTool(
            name="search_papers",
            label="Search scholarly works",
            description=(
                "Search an index of scholarly works: articles, preprints, books, theses and datasets. Each result has "
                "the title, the first authors and how many more there are, the year, the venue, the address of the "
                "work (that of its DOI when it has one), the start of its abstract, and retracted: whether the index "
                "marks it as retracted, withdrawn or removed (null: the index does not say). What the works say is "
                "not checked: cite the address of what you use, and say so when a work carries that mark."
            ),
            input=SearchPapers,
            requirement=SCHOLAR_RUN,
            run=search_papers,
            untrusted=True,
        )
    ]
