"""Managing flags (FLAG-04): for operators only, and each route answers 404 to everyone else.

The policy runs before the path's key or the body's fields are validated, so that someone who is no operator learns
nothing from a bad input. (A body that is not JSON at all never gets that far: the framework refuses it first, as on
every route that takes one.) A change is counted against the operator's write limit after it, not by the router's
``limit_writes``: a 429 would tell anyone else that the route is there.
"""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the
# dependency aliases defined inside the router factory at definition time.

from collections.abc import Callable
from datetime import datetime
from typing import Annotated, ClassVar, Self
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import BaseModel, Field

from app.kernel.authorization import Access
from app.kernel.http.auth import AuthDeps, requires
from app.kernel.http.schemas import StrictInput, errors
from app.kernel.request_context import request_id_var
from app.kernel.tenancy import TenantContext
from app.modules.flags.domain import MAX_TARGETS, Rule
from app.modules.flags.service import DELETE_ACTION, UPDATE_ACTION, FlagService, FlagState

# The kernel's form of a key, and the longest it takes.
Key = Annotated[
    str,
    Path(max_length=81, pattern=r"^[a-z][a-z0-9_]{0,39}\.[a-z][a-z0-9_]{0,39}$", description="`<module>.<name>`"),
]


Replaces = Annotated[
    UUID,
    Query(description="The `revision` of the rule to delete. A rule that changed since then is answered 409 and kept"),
]


class FlagRule(StrictInput):
    """What an operator says about a flag, all of it: nothing is left over from the rule before."""

    # Both lists full, and the five members.
    max_items: ClassVar[int] = 2 * MAX_TARGETS + 5

    everyone: bool | None = Field(description="On or off for everyone, or null to leave it to what follows")
    percentage: int | None = Field(
        ge=0,
        le=100,
        description=(
            "The share that gets it, of organizations in an organization's context and of users in the personal one, "
            "or null"
        ),
    )
    users: list[UUID] = Field(max_length=MAX_TARGETS, description="Users who get it, by their internal IDs")
    organizations: list[UUID] = Field(
        max_length=MAX_TARGETS, description="Organizations that get it, by their internal IDs"
    )
    replaces: UUID | None = Field(
        description=(
            "The `revision` of the rule this one replaces, or null when the flag has none. A rule that changed since "
            "then is answered 409 and kept"
        )
    )

    def rule(self) -> Rule:
        return Rule(self.everyone, self.percentage, tuple(self.users), tuple(self.organizations))


class StoredFlagRule(BaseModel):
    everyone: bool | None
    percentage: int | None
    users: list[UUID]
    organizations: list[UUID]
    changed_at: datetime
    revision: UUID = Field(description="What a change sends as `replaces`")


class OperatedFlag(BaseModel):
    key: str
    declared: bool = Field(description="False for a rule whose flag no module declares any more")
    description: str | None
    default: bool | None
    browser_visible: bool | None
    override: StoredFlagRule | None

    @classmethod
    def from_state(cls, state: FlagState) -> Self:
        flag, override = state.flag, state.override
        return cls(
            key=state.key,
            declared=flag is not None,
            description=flag.description if flag else None,
            default=flag.default if flag else None,
            browser_visible=flag.browser_visible if flag else None,
            override=None
            if override is None
            else StoredFlagRule(
                everyone=override.rule.everyone,
                percentage=override.rule.percentage,
                users=list(override.rule.users),
                organizations=list(override.rule.organizations),
                changed_at=override.changed_at,
                revision=override.revision,
            ),
        )


class FlagReport(BaseModel):
    # Not paged: the flags are declared in code, so there are as many as the code has, as with the integrations.
    flags: list[OperatedFlag]


def build_router(service: FlagService, auth: AuthDeps) -> APIRouter:
    router = APIRouter(tags=["flags"], dependencies=[Depends(auth.authenticate)])
    Personal = Annotated[TenantContext, Depends(auth.personal)]

    def reader(ctx: Personal) -> TenantContext:
        service.admit_reader(ctx)
        return ctx

    def changing(action: str) -> Callable[..., TenantContext]:
        def admit(request: Request, ctx: Personal) -> TenantContext:
            service.admit_change(ctx, action, request.path_params.get("key"), request_id_var.get())
            return ctx

        return admit

    Reader = Annotated[TenantContext, Depends(reader)]
    Setter = Annotated[TenantContext, Depends(changing(UPDATE_ACTION))]
    Deleter = Annotated[TenantContext, Depends(changing(DELETE_ACTION))]

    @router.get(
        "/flags/overrides",
        response_model=FlagReport,
        responses=errors(401, 403, 404, 503),
        dependencies=[requires(Access.OPERATOR)],
    )
    def list_flag_overrides(ctx: Reader) -> FlagReport:
        """Every declared flag with what operators override of it. Operators only: 404 for others."""
        return FlagReport(flags=[OperatedFlag.from_state(state) for state in service.report(ctx)])

    @router.put(
        "/flags/overrides/{key}",
        response_model=OperatedFlag,
        responses=errors(400, 401, 403, 404, 409, 429, 503),
        dependencies=[requires(Access.OPERATOR)],
    )
    def set_flag_override(key: Key, body: FlagRule, ctx: Setter) -> OperatedFlag:
        """Set the whole rule of a flag. Operators only: 404 for others, and for a flag no module declares."""
        state = service.set_rule(ctx, key, body.rule(), body.replaces, request_id_var.get())
        return OperatedFlag.from_state(state)

    @router.delete(
        "/flags/overrides/{key}",
        status_code=204,
        responses=errors(401, 403, 404, 409, 429, 503),
        dependencies=[requires(Access.OPERATOR)],
    )
    def delete_flag_override(key: Key, replaces: Replaces, ctx: Deleter) -> None:
        """Delete the rule of a flag, which then answers its default. Operators only: 404 for others."""
        service.clear(ctx, key, replaces, request_id_var.get())

    return router
