"""LLM's own HTTP operations: the connectivity check (for operators, rate-limited, token-free), and what a signed-in
user's calls used today."""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the
# dependency aliases defined inside the router factories at definition time.

from collections.abc import Callable
from datetime import date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.kernel.authorization import Access
from app.kernel.errors import NotFoundError
from app.kernel.http.auth import AuthDeps, requires
from app.kernel.http.schemas import errors
from app.kernel.request_context import request_id_var
from app.kernel.tenancy import TenantContext
from app.modules.llm.domain import LLM_CHECK
from app.modules.llm.service import LLMService, UsageMeter


class LLMCheck(BaseModel):
    ok: bool
    provider: str
    model: str
    latency_ms: int
    error_code: str | None


class LLMFeatureUsage(BaseModel):
    feature: str
    used: int


class LLMUsage(BaseModel):
    day: date
    used: int
    limit: int
    resets_at: datetime
    features: list[LLMFeatureUsage]


def build_router(llm: LLMService, auth: AuthDeps, may_use_operator_tools: Callable[[TenantContext], bool]) -> APIRouter:
    # Calls an external provider, so no request-scoped transaction.
    router = APIRouter(tags=["llm"])
    Personal = Annotated[TenantContext, Depends(auth.personal)]

    @router.post(
        "/llm/check",
        summary="Run LLM Check",
        response_model=LLMCheck,
        responses=errors(401, 403, 404, 429, 503),
        dependencies=[requires(LLM_CHECK)],
    )
    def run_llm_check(ctx: Personal) -> LLMCheck:
        """Check that the configured LLM provider answers, generating no tokens. Operators only: 404 for others."""
        # Every account shares the daily budget, so only operators may spend it. Anyone else gets the 404 the
        # diagnostics routes give, before a limit is touched.
        if not may_use_operator_tools(ctx):
            raise NotFoundError()
        result = llm.check_as_operator(ctx, request_id_var.get())
        return LLMCheck(
            ok=result.ok,
            provider=result.provider,
            model=result.model,
            latency_ms=result.latency_ms,
            error_code=result.error_code,
        )

    return router


def build_usage_router(usage: UsageMeter, auth: AuthDeps, request_transaction: Any) -> APIRouter:
    # Authenticate first: a bad token is rejected before it takes an admission place.
    router = APIRouter(
        tags=["llm"],
        dependencies=[Depends(auth.authenticate), Depends(request_transaction, scope="function")],
    )
    Personal = Annotated[TenantContext, Depends(auth.personal)]

    @router.get(
        "/llm/usage",
        summary="Get LLM Usage",
        response_model=LLMUsage,
        responses=errors(401, 403, 503),
        dependencies=[requires(Access.OWN_ACCOUNT)],
    )
    def get_usage(ctx: Personal) -> LLMUsage:
        """The tokens the signed-in user's calls used today (UTC), by feature, and what a day allows."""
        used = usage.today(ctx)
        return LLMUsage(
            day=used.day,
            used=used.used,
            limit=used.limit,
            resets_at=used.resets_at,
            features=[LLMFeatureUsage(feature=f.feature, used=f.used) for f in used.features],
        )

    return router
