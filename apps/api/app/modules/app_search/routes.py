"""Search over the application's rows: one search, in the personal context and in an organization (FIND-03).

A ``POST``, so that a query reaches no access log. The routes use the database only, and still have no
request-scoped transaction: each source reads in a transaction of its own, so that one that fails or is cancelled
leaves what the others read alone (FIND-05). They are admitted by a gate of their own for that reason (``Admission``).
"""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the
# dependency aliases defined inside the router factories at definition time.

import logging
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated

import anyio
from anyio.lowlevel import RunVar
from fastapi import APIRouter, Depends
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field, field_validator
from pydantic_core import PydanticCustomError

from app.kernel.errors import DependencyUnavailableError
from app.kernel.http.auth import AuthDeps, requires
from app.kernel.http.schemas import StrictInput, errors
from app.kernel.search_sources import MAX_SNIPPET_LENGTH, MAX_TITLE_LENGTH
from app.kernel.tenancy import TenantContext
from app.modules.app_search.domain import (
    DEFAULT_LIMIT,
    MAX_KINDS,
    MAX_LIMIT,
    MAX_QUERY_LENGTH,
    MAX_RAW_QUERY_LENGTH,
    MIN_QUERY_LENGTH,
    SEARCH_RUN,
    Group,
    Search,
    kinds_problem,
    normalize_query,
    query_problem,
)
from app.modules.app_search.service import AppSearchService

logger = logging.getLogger(__name__)

# The errors a search can answer (besides 422, and the 413 and 500 of any operation): 400 is a body that cannot be
# read (bytes that are not UTF-8); 429 the user's searches per minute; 503 the database, or no place among the
# searches under way. A source that fails is no error: its group says so (FIND-05). An organization route also
# answers 404 to a caller who is not a member (TEN-05).
SEARCH_ERRORS = errors(400, 401, 403, 429, 503)
NOT_A_MEMBER = errors(404)


class AppSearchRequest(StrictInput):
    query: str = Field(
        min_length=1,
        max_length=MAX_RAW_QUERY_LENGTH,
        description=f"{MIN_QUERY_LENGTH} to {MAX_QUERY_LENGTH} characters once control characters are removed and "
        "each run of whitespace is one space. Every word must be in a title, in any letter case.",
    )
    # Their number is checked before one of them is read, in the words of the rule; ``max_length`` puts the bound
    # in the schema too.
    kinds: list[str] = Field(
        default_factory=list,
        max_length=MAX_KINDS,
        description=f"Only these kinds, at most {MAX_KINDS}; without any, every kind the caller may read. A kind "
        "that does not exist, or that the caller may not read, has no group in the answer.",
    )
    limit: int = Field(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT, description="The most hits of each kind")

    @field_validator("kinds", mode="before")
    @classmethod
    def _few_enough(cls, value: object) -> object:
        # Raised as the rule alone, without the validation library's prefix (FIND-06).
        if isinstance(value, list) and len(value) > MAX_KINDS:
            raise PydanticCustomError("app_search_kinds", "{rule}", {"rule": kinds_problem(value)})
        return value

    def to_search(self) -> Search:
        """The search this body asks for, with its query as it is searched.

        A body that breaks a rule of the domain is refused as any invalid body is (422), field by field. The
        message is the rule as the search box shows it: never what was typed, and without the prefix that the
        validation library puts before a validator's own words.
        """
        query = normalize_query(self.query)
        refused = [
            {"type": f"app_search_{name}", "loc": ("body", name), "msg": problem}
            for name, problem in (("query", query_problem(query)), ("kinds", kinds_problem(self.kinds)))
            if problem is not None
        ]
        if refused:
            raise RequestValidationError(refused)
        return Search(query=query, kinds=tuple(self.kinds), limit=self.limit)


class AppSearchHit(BaseModel):
    id: str = Field(description="The row's ID")
    title: str = Field(
        description=f"Plain text on one line, at most {MAX_TITLE_LENGTH} characters, written by whoever named the row; "
        "Untitled when that shows nothing"
    )
    snippet: str = Field(
        description=f"More about the row, plain text of at most {MAX_SNIPPET_LENGTH} characters; often empty"
    )
    path: str = Field(description="A path of this application: the page that shows the row")
    updated_at: datetime = Field(description="When the row last changed")


class AppSearchGroup(BaseModel):
    kind: str = Field(description="What the rows are, such as projects")
    label: str = Field(description="The kind, as a person reads it")
    hits: list[AppSearchHit] = Field(description="Titles that begin with the query first, then the newest")
    more: bool = Field(description="Whether there are more hits of this kind than were asked for")
    failed: bool = Field(description="Whether this kind could not be searched; the other kinds still answer")

    @classmethod
    def from_group(cls, group: Group) -> "AppSearchGroup":
        hits = [
            AppSearchHit(id=h.id, title=h.title, snippet=h.snippet, path=h.path, updated_at=h.updated_at)
            for h in group.hits
        ]
        return cls(kind=group.kind, label=group.label, hits=hits, more=group.more, failed=group.failed)


class AppSearchResponse(BaseModel):
    groups: list[AppSearchGroup] = Field(description="One for each kind the caller may read, in a fixed order")


def answer(search: AppSearchService, ctx: TenantContext, body: AppSearchRequest) -> AppSearchResponse:
    asked = body.to_search()  # refused here, before the service counts it: a search that breaks a rule costs none
    return AppSearchResponse(groups=[AppSearchGroup.from_group(g) for g in search.search(ctx, asked)])


class Admission:
    """At most ``places`` searches at once, per event loop (an ASGI server runs one per process).

    The routes have no request-scoped transaction, so that transaction's gate does not admit them; this is their
    own, of the same size and wait (``module.py``). A search past the places waits here, holding no thread and no
    connection, before its count takes a worker connection. If no place frees within the wait, it gets a 503, so a
    backlog cannot grow without bound. Without it, a burst of searches would wait on request threads for
    connections, and the database would refuse the excess at once, other users' requests among them (ADR-0004,
    which rejected counting before admission for the same reason).
    """

    def __init__(self, places: int, wait_seconds: float) -> None:
        if places < 1:
            raise ValueError(f"The admission of searches needs at least one place, not {places}")
        self._places = places
        self._wait_seconds = wait_seconds
        self._gates: RunVar[anyio.Semaphore] = RunVar(f"app_search_admission_{id(self)}")

    def _gate(self) -> anyio.Semaphore:
        try:
            return self._gates.get()
        except LookupError:
            gate = anyio.Semaphore(self._places)
            self._gates.set(gate)
            return gate

    async def place(self) -> AsyncIterator[None]:
        """Dependency: a place for one search, held until its answer is made."""
        gate = self._gate()
        admitted = False
        with anyio.move_on_after(self._wait_seconds):
            await gate.acquire()
            admitted = True
        if not admitted:
            logger.warning("app_search_admission_timeout", extra={"limit": self._places})
            raise DependencyUnavailableError("The server is busy with other searches. Try again shortly.")
        try:
            yield
        finally:
            gate.release()


def build_router(search: AppSearchService, auth: AuthDeps, admission: Admission) -> APIRouter:
    # The token is verified before the request takes a place, and the place is given back before the response is
    # sent. The service counts the search once it has its place, so a burst waits at the gate, not on threads.
    router = APIRouter(
        tags=["search"], dependencies=[Depends(auth.authenticate), Depends(admission.place, scope="function")]
    )
    Personal = Annotated[TenantContext, Depends(auth.personal)]
    Organization = Annotated[TenantContext, Depends(auth.organization)]

    @router.post(
        "/search",
        summary="Run App Search",
        response_model=AppSearchResponse,
        responses=SEARCH_ERRORS,
        dependencies=[requires(SEARCH_RUN)],
    )
    def run_app_search(body: AppSearchRequest, ctx: Personal) -> AppSearchResponse:
        """Find the caller's personal rows by the words of their titles, grouped by kind."""
        return answer(search, ctx, body)

    @router.post(
        "/orgs/{org_id}/search",
        summary="Run Org App Search",
        response_model=AppSearchResponse,
        responses={**SEARCH_ERRORS, **NOT_A_MEMBER},
        dependencies=[requires(SEARCH_RUN)],
    )
    def run_org_app_search(body: AppSearchRequest, ctx: Organization) -> AppSearchResponse:
        """Find the organization's rows that the caller may read by the words of their titles, grouped by kind."""
        return answer(search, ctx, body)

    return router
