"""Scholarly works over HTTP: a search, a lookup by DOI and citations, in the personal context and in an organization
(SCH-02).

Each is a ``POST``, so that a query or a DOI reaches no access log. A search and a lookup call the index on threads of
their own (``OwnThreads``), so a slow index holds no request thread and no request-scoped transaction. Citations call
nothing: theirs is the shape of a route that only reads the database (the caller's context), counted as a write.
"""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the
# dependency aliases defined inside the router factories at definition time.

import logging
from collections.abc import Sequence
from typing import Annotated, Any, ClassVar, Self

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator, model_validator

from app.kernel.errors import InvalidRequestError, NotFoundError
from app.kernel.http.auth import AuthDeps, requires
from app.kernel.http.own_threads import OwnThreads
from app.kernel.http.schemas import StrictInput, errors
from app.kernel.tenancy import TenantContext
from app.kernel.web_address import MAX_ADDRESS_LENGTH
from app.modules.scholar.domain import (
    DEFAULT_RESULTS,
    MAX_ABSTRACT_LENGTH,
    MAX_AUTHORS,
    MAX_CITED_WORKS,
    MAX_COUNT,
    MAX_DETAIL_LENGTH,
    MAX_DOI_LENGTH,
    MAX_ID_LENGTH,
    MAX_NAME_LENGTH,
    MAX_PUBLISHER_LENGTH,
    MAX_QUERY_LENGTH,
    MAX_RAW_DOI_LENGTH,
    MAX_RAW_QUERY_LENGTH,
    MAX_RESULTS,
    MAX_SUFFIX_LENGTH,
    MAX_TITLE_LENGTH,
    MAX_VENUE_LENGTH,
    MAX_YEAR,
    MEDIA_TYPES,
    MIN_YEAR,
    SCHOLAR_RUN,
    Author,
    CitationStyle,
    Work,
    WorkPartError,
    WorkSearch,
    WorkSort,
    WorkType,
    normalize_doi,
    normalize_query,
)
from app.modules.scholar.service import ScholarService

logger = logging.getLogger(__name__)

# The errors a search or a lookup can answer (besides 422, and the 413 and 500 of any operation): 400 is a query or a
# DOI the index refused; 429 a limit (the caller's, the places, a day's or the index's allowance); 503 a pack that is
# switched off, an index that cannot be reached or a key it refused.
CALL_ERRORS = errors(400, 401, 403, 429, 503)
# What citations can answer: 400 is works that cannot be cited (one that is no work, or too long together); 429 the
# caller's writes of a minute; 503 a pack that is switched off.
CITATION_ERRORS = errors(400, 401, 403, 429, 503)
# A lookup answers 404 for a DOI the index does not know, and an organization route for a caller who is not a member
# (TEN-05).
NOT_FOUND = errors(404)
# The longest date and ORCID iD that are read: YYYY-MM-DD, and an iD written as its address.
_MAX_DATE_LENGTH = 10
_MAX_ORCID_LENGTH = 64


class ScholarSearchRequest(StrictInput):
    query: str = Field(
        min_length=1,
        max_length=MAX_RAW_QUERY_LENGTH,
        description=f"1 to {MAX_QUERY_LENGTH} characters once control characters are removed and each run of "
        "whitespace is one space. The scholarly index receives it.",
    )
    count: int = Field(default=DEFAULT_RESULTS, ge=1, le=MAX_RESULTS, description="The most works to return")
    year_from: int | None = Field(
        default=None, ge=MIN_YEAR, le=MAX_YEAR, description="Only works published in this year or later"
    )
    year_to: int | None = Field(
        default=None, ge=MIN_YEAR, le=MAX_YEAR, description="Only works published in this year or earlier"
    )
    open_access: bool = Field(
        default=False, description="Only works that can be read for free, at an address the index names"
    )
    sort: WorkSort = Field(
        default=WorkSort.RELEVANCE, description="relevance (the index's own order), newest or most_cited"
    )

    @field_validator("query")
    @classmethod
    def _normalized_query(cls, value: str) -> str:
        query = normalize_query(value)
        if not 1 <= len(query) <= MAX_QUERY_LENGTH:
            raise ValueError(f"A query has 1 to {MAX_QUERY_LENGTH} characters.")
        return query

    @model_validator(mode="after")
    def _years_in_order(self) -> Self:
        if self.year_from is not None and self.year_to is not None and self.year_from > self.year_to:
            raise ValueError("The first year of a search is not after its last year.")
        return self

    def to_search(self) -> WorkSearch:
        return WorkSearch(
            query=self.query,
            count=self.count,
            year_from=self.year_from,
            year_to=self.year_to,
            open_access=self.open_access,
            sort=self.sort,
            echo_query=True,  # a person reads the results, so the mock may name what they searched for
        )


class ScholarLookupRequest(StrictInput):
    doi: str = Field(
        min_length=1,
        max_length=MAX_RAW_DOI_LENGTH,
        description="A DOI as people paste it: 10.1234/abc, doi:10.1234/abc or https://doi.org/10.1234/abc. The "
        "scholarly index receives it.",
    )

    @field_validator("doi")
    @classmethod
    def _a_doi(cls, value: str) -> str:
        """The value as sent, once it is known to be a DOI. The service brings it to its one form: its escapes are
        read once, and reading the one form again would read them twice."""
        try:
            normalize_doi(value)
        except InvalidRequestError as exc:
            raise ValueError(exc.public_message) from None
        return value


class ScholarAuthor(BaseModel):
    name: str = Field(description="The whole name, as plain text")
    family: str = Field(description='The family name, or "" where the index gives the name in one piece')
    given: str = Field(description='The given names, or ""')
    suffix: str = Field(description='What follows the name, such as Jr., or ""')
    orcid: str | None = Field(description="The ORCID iD, as 0000-0000-0000-0000, if the index names one")

    @classmethod
    def of(cls, author: Author) -> Self:
        return cls(name=author.name, family=author.family, given=author.given, suffix=author.suffix, orcid=author.orcid)


class ScholarWork(BaseModel):
    """One scholarly work. Its texts were written by strangers: show them as text, and link only its addresses."""

    id: str = Field(description="The index's own name for the work")
    doi: str | None = Field(description="The DOI in its one form: lower case, with no address before it")
    title: str = Field(description='Plain text; "" when the index has none')
    authors: list[ScholarAuthor] = Field(description=f"The first {MAX_AUTHORS} at most, in the work's order")
    authors_left_out: int = Field(description="How many more authors the work has")
    last_author: ScholarAuthor | None = Field(
        description="The last author of the work, when authors were left out and the index names every one"
    )
    year: int | None = Field(description="The year it was published, when the index dates it")
    published: str | None = Field(description="YYYY, YYYY-MM or YYYY-MM-DD: as exact as the index is")
    venue: str = Field(description='The journal, the book or the repository, as plain text, or ""')
    type: WorkType
    abstract: str = Field(description=f'Plain text of at most {MAX_ABSTRACT_LENGTH} characters, or ""')
    url: str | None = Field(description="Where the work is: the address of its DOI when it has one")
    open_access_url: str | None = Field(description="Where the work can be read for free, if the index names a place")
    cited_by: int | None = Field(description="How many works cite it, by the index's count")
    retracted: bool | None = Field(
        description="Whether the index marks it as retracted, withdrawn or removed; null where it does not say"
    )
    volume: str
    issue: str
    pages: str
    publisher: str

    @classmethod
    def of(cls, work: Work) -> Self:
        return cls(
            id=work.id,
            doi=work.doi,
            title=work.title,
            authors=[ScholarAuthor.of(author) for author in work.authors],
            authors_left_out=work.authors_left_out,
            last_author=ScholarAuthor.of(work.last_author) if work.last_author else None,
            year=work.year,
            published=work.published,
            venue=work.venue,
            type=work.type,
            abstract=work.abstract,
            url=work.url,
            open_access_url=work.open_access_url,
            cited_by=work.cited_by,
            retracted=work.retracted,
            volume=work.volume,
            issue=work.issue,
            pages=work.pages,
            publisher=work.publisher,
        )


class ScholarSearchResponse(BaseModel):
    results: list[ScholarWork]
    provider: str = Field(description="The index that was searched: openalex, crossref, semantic_scholar, or mock")


class ScholarLookupResponse(BaseModel):
    work: ScholarWork
    provider: str = Field(description="The index that was asked: openalex, crossref, semantic_scholar, or mock")


class ScholarCitedAuthor(StrictInput):
    name: str = Field(default="", max_length=MAX_NAME_LENGTH)
    family: str = Field(default="", max_length=MAX_NAME_LENGTH)
    given: str = Field(default="", max_length=MAX_NAME_LENGTH)
    suffix: str = Field(default="", max_length=MAX_SUFFIX_LENGTH)
    orcid: str | None = Field(default=None, max_length=_MAX_ORCID_LENGTH)

    def to_author(self) -> Author | None:
        return Author.from_caller(
            name=self.name, family=self.family, given=self.given, suffix=self.suffix, orcid=self.orcid
        )


class ScholarCitedWork(StrictInput):
    """A work as a search or a lookup returned it. Every field of one is taken, so that it can be sent back as it
    came; a citation uses the title, the authors, the date, the venue, the kind, the volume, the issue, the pages, the
    publisher, the DOI and the address."""

    id: str = Field(min_length=1, max_length=MAX_ID_LENGTH)
    doi: str | None = Field(default=None, max_length=MAX_DOI_LENGTH)
    title: str = Field(default="", max_length=MAX_TITLE_LENGTH)
    # Their number is checked below, before one of them is read; ``max_length`` puts the bound in the schema too.
    authors: list[ScholarCitedAuthor] = Field(
        default_factory=list, max_length=MAX_AUTHORS, description=f"At most {MAX_AUTHORS}"
    )
    authors_left_out: int = Field(default=0, ge=0, le=MAX_COUNT)
    last_author: ScholarCitedAuthor | None = None
    year: int | None = Field(default=None, ge=MIN_YEAR, le=MAX_YEAR)
    published: str | None = Field(default=None, max_length=_MAX_DATE_LENGTH)
    venue: str = Field(default="", max_length=MAX_VENUE_LENGTH)
    type: WorkType = WorkType.OTHER
    abstract: str = Field(default="", max_length=MAX_ABSTRACT_LENGTH)
    url: str | None = Field(default=None, max_length=MAX_ADDRESS_LENGTH)
    open_access_url: str | None = Field(default=None, max_length=MAX_ADDRESS_LENGTH)
    cited_by: int | None = Field(default=None, ge=0, le=MAX_COUNT)
    retracted: bool | None = None
    volume: str = Field(default="", max_length=MAX_DETAIL_LENGTH)
    issue: str = Field(default="", max_length=MAX_DETAIL_LENGTH)
    pages: str = Field(default="", max_length=MAX_DETAIL_LENGTH)
    publisher: str = Field(default="", max_length=MAX_PUBLISHER_LENGTH)

    @field_validator("authors", mode="before")
    @classmethod
    def _few_authors(cls, value: Any) -> Any:
        if isinstance(value, list) and len(value) > MAX_AUTHORS:
            raise ValueError(f"A work names at most {MAX_AUTHORS} authors.")
        return value

    def to_work(self) -> Work | None:
        return Work.from_caller(
            id=self.id,
            doi=self.doi,
            title=self.title,
            authors=[author.to_author() for author in self.authors],
            authors_left_out=self.authors_left_out,
            last_author=self.last_author.to_author() if self.last_author else None,
            year=self.year,
            published=self.published,
            venue=self.venue,
            type=self.type,
            abstract=self.abstract,
            url=self.url,
            open_access_url=self.open_access_url,
            cited_by=self.cited_by,
            retracted=self.retracted,
            volume=self.volume,
            issue=self.issue,
            pages=self.pages,
            publisher=self.publisher,
        )


class ScholarCitationsRequest(StrictInput):
    # What 50 works with 50 authors each hold, every member sent, rounded up (16,252 at those bounds).
    max_items: ClassVar[int] = 17_000

    # Their number is checked below, before one of them is read (see ScholarCitedWork.authors).
    works: list[ScholarCitedWork] = Field(
        max_length=MAX_CITED_WORKS,
        description=f"1 to {MAX_CITED_WORKS} works, as a search or a lookup returned them, in the order to cite them",
    )
    style: CitationStyle = Field(description="bibtex, ris, csl-json or apa (APA, 7th edition)")

    @field_validator("works", mode="before")
    @classmethod
    def _some_works(cls, value: Any) -> Any:
        if isinstance(value, list) and not 1 <= len(value) <= MAX_CITED_WORKS:
            raise ValueError(f"Give 1 to {MAX_CITED_WORKS} works to cite.")
        return value


class ScholarCitationsResponse(BaseModel):
    text: str = Field(description="The citations, in the order of the works: ready to paste, or to save as a file")
    media_type: str = Field(description="What a file of text is: application/x-bibtex, for one")


def to_works(sent: Sequence[ScholarCitedWork]) -> list[Work]:
    """The works a caller repeats, made again under the rules of every work (``Work.from_caller``).

    One that cannot be made is the caller's mistake (400), whatever the reason, and never a failure of the server:
    the rule that checks a work and the cleaning before it are two pieces of code, and may one day disagree.
    """
    works: list[Work] = []
    for number, item in enumerate(sent, start=1):
        unfit = ""
        try:
            work = item.to_work()
        except ValueError as exc:
            work, unfit = None, exc.part if isinstance(exc, WorkPartError) else "unknown"
        if unfit:  # by its part, never by its text
            logger.warning("scholar_cited_work_refused", extra={"part": unfit})
        if work is None:
            raise InvalidRequestError(f"Work {number} of those sent cannot be cited: send it as a search returned it.")
        works.append(work)
    return works


def found(scholar: ScholarService, ctx: TenantContext, body: ScholarSearchRequest) -> ScholarSearchResponse:
    works = scholar.search(ctx, body.to_search())
    return ScholarSearchResponse(results=[ScholarWork.of(work) for work in works], provider=scholar.provider)


def looked_up(scholar: ScholarService, ctx: TenantContext, body: ScholarLookupRequest) -> ScholarLookupResponse:
    work = scholar.lookup(ctx, body.doi)
    if work is None:
        raise NotFoundError("The scholarly index has no work with this DOI.")
    return ScholarLookupResponse(work=ScholarWork.of(work), provider=scholar.provider)


def cited(scholar: ScholarService, ctx: TenantContext, body: ScholarCitationsRequest) -> ScholarCitationsResponse:
    scholar.allowed(ctx)  # before the works are looked at: the service asks again, in its own order
    text = scholar.citations(ctx, to_works(body.works), body.style)
    return ScholarCitationsResponse(text=text, media_type=MEDIA_TYPES[body.style])


def build_router(scholar: ScholarService, auth: AuthDeps, threads: OwnThreads) -> APIRouter:
    # Calls an external index, so no request-scoped transaction.
    router = APIRouter(tags=["scholar"])
    Personal = Annotated[TenantContext, Depends(auth.personal)]
    Organization = Annotated[TenantContext, Depends(auth.organization)]

    @router.post(
        "/scholar/search",
        response_model=ScholarSearchResponse,
        responses=CALL_ERRORS,
        dependencies=[requires(SCHOLAR_RUN)],
    )
    async def run_scholar_search(body: ScholarSearchRequest, ctx: Personal) -> ScholarSearchResponse:
        """Search for scholarly works. The query goes to the scholarly index, which sees every one."""
        return await threads.run(lambda: found(scholar, ctx, body))

    @router.post(
        "/orgs/{org_id}/scholar/search",
        response_model=ScholarSearchResponse,
        responses={**CALL_ERRORS, **NOT_FOUND},
        dependencies=[requires(SCHOLAR_RUN)],
    )
    async def run_org_scholar_search(body: ScholarSearchRequest, ctx: Organization) -> ScholarSearchResponse:
        """Search for scholarly works as a member of the organization. The limits are the user's and everyone's."""
        return await threads.run(lambda: found(scholar, ctx, body))

    @router.post(
        "/scholar/lookup",
        response_model=ScholarLookupResponse,
        responses={**CALL_ERRORS, **NOT_FOUND},
        dependencies=[requires(SCHOLAR_RUN)],
    )
    async def run_scholar_lookup(body: ScholarLookupRequest, ctx: Personal) -> ScholarLookupResponse:
        """Look a work up by its DOI, which goes to the scholarly index. A lookup counts as a search. A DOI the
        index does not know is answered with 404."""
        return await threads.run(lambda: looked_up(scholar, ctx, body))

    @router.post(
        "/orgs/{org_id}/scholar/lookup",
        response_model=ScholarLookupResponse,
        responses={**CALL_ERRORS, **NOT_FOUND},
        dependencies=[requires(SCHOLAR_RUN)],
    )
    async def run_org_scholar_lookup(body: ScholarLookupRequest, ctx: Organization) -> ScholarLookupResponse:
        """Look a work up by its DOI as a member of the organization. The limits are the user's and everyone's."""
        return await threads.run(lambda: looked_up(scholar, ctx, body))

    return router


def build_citations_router(
    scholar: ScholarService, auth: AuthDeps, request_transaction: Any, write_limit: Any
) -> APIRouter:
    # Calls nothing. The token is verified before the request takes an admission place, and the write is counted once
    # it has one, as on every route that only reads or writes the database.
    router = APIRouter(
        tags=["scholar"],
        dependencies=[Depends(auth.authenticate), Depends(request_transaction, scope="function"), write_limit],
    )
    Personal = Annotated[TenantContext, Depends(auth.personal)]
    Organization = Annotated[TenantContext, Depends(auth.organization)]

    @router.post(
        "/scholar/citations",
        response_model=ScholarCitationsResponse,
        responses=CITATION_ERRORS,
        dependencies=[requires(SCHOLAR_RUN)],
    )
    def run_scholar_citations(body: ScholarCitationsRequest, ctx: Personal) -> ScholarCitationsResponse:
        """Write citations of works that a search or a lookup returned, in one style. No index is called, and it
        counts as no search."""
        return cited(scholar, ctx, body)

    @router.post(
        "/orgs/{org_id}/scholar/citations",
        response_model=ScholarCitationsResponse,
        responses={**CITATION_ERRORS, **NOT_FOUND},
        dependencies=[requires(SCHOLAR_RUN)],
    )
    def run_org_scholar_citations(body: ScholarCitationsRequest, ctx: Organization) -> ScholarCitationsResponse:
        """Write citations as a member of the organization. No index is called, and it counts as no search."""
        return cited(scholar, ctx, body)

    return router
