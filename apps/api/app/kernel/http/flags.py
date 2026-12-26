"""The caller's own flags, as their browser may see them (FLAG-05).

In every app, with or without a module that stores overrides: without one, each flag answers its default. An answer
names only the flags declared ``browser_visible``, and only the caller's value of each: nothing about a flag the
browser may not see, and nothing about anyone else.
"""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the
# dependencies named in the router factory's signatures at definition time.

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.kernel.authorization import Access
from app.kernel.flags import FlagRegistry, Flags
from app.kernel.http.auth import AuthDeps, requires
from app.kernel.http.schemas import errors
from app.kernel.tenancy import TenantContext


class FlagValues(BaseModel):
    flags: dict[str, bool] = Field(
        description="Each flag the browser may see, by its key, and whether it is on for the caller"
    )


def build_flags_router(
    flags: Flags, declared: FlagRegistry, auth: AuthDeps, request_transaction: Any, release: Callable[[], None]
) -> APIRouter:
    # A read of one's own values, with nothing to count. Every page that asks about a flag asks once, so it is
    # admitted as any request that only reads the database: many at once wait without a thread instead of being
    # refused. The values are read on a connection of the worker pool, after ``release``: a request that waits for
    # one keeps no place from the requests that need none.
    router = APIRouter(
        tags=["flags"],
        dependencies=[Depends(auth.authenticate), Depends(request_transaction, scope="function")],
    )

    def seen(ctx: TenantContext) -> FlagValues:
        release()
        # Asked at each request: the registry is filled once every module has been built.
        return FlagValues(flags=flags.values(ctx, [flag.key for flag in declared.all() if flag.browser_visible]))

    @router.get(
        "/flags",
        response_model=FlagValues,
        responses=errors(401, 403, 503),
        dependencies=[requires(Access.OWN_ACCOUNT)],
    )
    def get_flags(ctx: Annotated[TenantContext, Depends(auth.personal)]) -> FlagValues:
        """The flags of the signed-in user's personal context that their browser may see."""
        return seen(ctx)

    @router.get(
        "/orgs/{org_id}/flags",
        response_model=FlagValues,
        responses=errors(401, 403, 404, 503),
        dependencies=[requires(Access.ANY_MEMBER)],
    )
    def get_org_flags(ctx: Annotated[TenantContext, Depends(auth.organization)]) -> FlagValues:
        """The flags of an organization's context that a member's browser may see."""
        return seen(ctx)

    return router
