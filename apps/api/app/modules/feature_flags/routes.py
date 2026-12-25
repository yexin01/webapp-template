"""The caller's values of the public feature flags (FLAG-05), for a person and for an organization."""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the
# dependency aliases defined inside the router factories at definition time.

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.kernel.http.auth import AuthDeps, requires
from app.kernel.http.schemas import errors
from app.kernel.tenancy import TenantContext
from app.modules.feature_flags.domain import FLAGS_READ
from app.modules.feature_flags.service import FlagService


class FlagValues(BaseModel):
    flags: dict[str, bool] = Field(
        description="The key of each flag declared public, and whether it is on for the caller, in the order of the "
        "keys. No other flag, no rule and nothing about anyone else."
    )


def build_router(flags: FlagService, auth: AuthDeps, request_transaction: Any) -> APIRouter:
    router = APIRouter(
        tags=["feature-flags"],
        dependencies=[Depends(auth.authenticate), Depends(request_transaction, scope="function")],
    )
    Personal = Annotated[TenantContext, Depends(auth.personal)]
    Organization = Annotated[TenantContext, Depends(auth.organization)]

    @router.get("/feature-flags", responses=errors(401, 403, 503), dependencies=[requires(FLAGS_READ)])
    def get_feature_flags(ctx: Personal) -> FlagValues:
        """Whether each public feature flag is on for the caller."""
        return FlagValues(flags=flags.values(ctx))

    @router.get(
        "/orgs/{org_id}/feature-flags", responses=errors(401, 403, 404, 503), dependencies=[requires(FLAGS_READ)]
    )
    def get_org_feature_flags(ctx: Organization) -> FlagValues:
        """Whether each public feature flag is on for the caller in the organization."""
        return FlagValues(flags=flags.values(ctx))

    return router
