"""Reranking: one call, in the personal context and in an organization (RRK-02).

A ``POST``, so that the query and the documents reach no access log. The provider is called on threads of its own
(``OwnThreads``), so a slow one holds no request thread and no request-scoped transaction.
"""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the
# dependency aliases defined inside the router factories at definition time.

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator

from app.kernel.errors import InvalidRequestError
from app.kernel.http.auth import AuthDeps, requires
from app.kernel.http.own_threads import OwnThreads
from app.kernel.http.schemas import StrictInput, errors
from app.kernel.tenancy import TenantContext
from app.modules.rerank.domain import MAX_DOCUMENTS, MAX_QUERY_LENGTH, MAX_RAW_QUERY_LENGTH, RERANK_RUN, clean_query
from app.modules.rerank.service import RerankService

# The errors a call can answer (besides 422, and the 413 and 500 of any operation): 400 is a request the provider
# refused; 429 a limit (the caller's, the places, the day's or the provider's plan); 503 a disabled or unreachable
# provider, a refused key, or an answer that is no order. An organization route also answers 404 to a caller who is
# not a member (TEN-05).
RERANK_ERRORS = errors(400, 401, 403, 429, 503)
NOT_A_MEMBER = errors(404)


class RerankRequest(StrictInput):
    query: str = Field(
        min_length=1,
        max_length=MAX_RAW_QUERY_LENGTH,
        description=f"1 to {MAX_QUERY_LENGTH} characters once control characters are removed and each run of "
        "whitespace is one space. The reranker's provider receives it.",
    )
    # Their number is checked below, before one of them is read; ``max_length`` puts the bound in the schema too.
    documents: list[str] = Field(
        max_length=MAX_DOCUMENTS,
        description=f"1 to {MAX_DOCUMENTS} texts. Each is cut to RERANK_MAX_DOCUMENT_CHARACTERS characters (4,000 "
        "unless the operator set another number). An empty one is not sent and ranks last; the same text twice is "
        "sent once. The reranker's provider receives them.",
    )
    top_n: int | None = Field(
        default=None, ge=1, le=MAX_DOCUMENTS, description="Only the best this many; without it, every document"
    )

    @field_validator("query")
    @classmethod
    def _cleaned_query(cls, value: str) -> str:
        try:
            return clean_query(value)
        except InvalidRequestError as exc:
            raise ValueError(exc.public_message) from None

    @field_validator("documents", mode="before")
    @classmethod
    def _counted(cls, value: object) -> object:
        if isinstance(value, list) and not 1 <= len(value) <= MAX_DOCUMENTS:
            raise ValueError(f"Give 1 to {MAX_DOCUMENTS} documents.")
        return value


class RerankResult(BaseModel):
    index: int = Field(description="The document's place in the list that was sent, from 0")
    score: float = Field(
        description="The provider's own measure of how well the document answers the query: a higher one is better. "
        "It orders the documents of this call and compares nothing across calls or providers. An empty document has "
        "the lowest of the call, and 0 at most."
    )


class RerankResponse(BaseModel):
    results: list[RerankResult] = Field(
        description="Every document of the call exactly once, best first; with top_n, the first top_n of that order"
    )
    provider: str = Field(description="The provider that was asked: cohere, voyage, jina, compatible, or mock")
    model: str = Field(description="The model that was asked for; empty when a server of one's own chose it")


def answer(rerank: RerankService, ctx: TenantContext, body: RerankRequest) -> RerankResponse:
    ranking = rerank.rerank(ctx, body.query, body.documents, body.top_n)
    results = [RerankResult(index=ranked.index, score=ranked.score) for ranked in ranking]
    return RerankResponse(results=results, provider=rerank.provider, model=rerank.model)


def build_router(rerank: RerankService, auth: AuthDeps, threads: OwnThreads) -> APIRouter:
    # Calls an external provider, so no request-scoped transaction.
    router = APIRouter(tags=["rerank"])
    Personal = Annotated[TenantContext, Depends(auth.personal)]
    Organization = Annotated[TenantContext, Depends(auth.organization)]

    @router.post(
        "/rerank",
        summary="Run Rerank",
        response_model=RerankResponse,
        responses=RERANK_ERRORS,
        dependencies=[requires(RERANK_RUN)],
    )
    async def run_rerank(body: RerankRequest, ctx: Personal) -> RerankResponse:
        """Order documents by how well each answers the query. The provider receives the query and the documents."""
        return await threads.run(lambda: answer(rerank, ctx, body))

    @router.post(
        "/orgs/{org_id}/rerank",
        summary="Run Org Rerank",
        response_model=RerankResponse,
        responses={**RERANK_ERRORS, **NOT_A_MEMBER},
        dependencies=[requires(RERANK_RUN)],
    )
    async def run_org_rerank(body: RerankRequest, ctx: Organization) -> RerankResponse:
        """Order documents as a member of the organization. The limits are the user's and everyone's."""
        return await threads.run(lambda: answer(rerank, ctx, body))

    return router
