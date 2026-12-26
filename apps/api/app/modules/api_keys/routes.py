"""The endpoints of API keys: a user's own, in the personal context and in an organization's, and the one that tells a
key what it is (KEY-05, KEY-06).

The routes that manage keys declare an access kind, so no key reaches them (``admit_key``): only a session does.
"""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the
# dependency aliases defined inside the router factories at definition time.

from datetime import datetime
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field

from app.kernel.authorization import Access
from app.kernel.http.auth import AuthDeps, requires
from app.kernel.http.schemas import StrictInput, errors
from app.kernel.pagination import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, decode_cursor, encode_cursor
from app.kernel.ports import Clock
from app.kernel.request_context import request_id_var
from app.kernel.tenancy import TenantContext, VerifiedIdentity
from app.modules.api_keys.domain import MAX_LIFETIME_DAYS, MAX_NAME_LENGTH, MAX_SCOPE_LENGTH, MAX_SCOPES, ApiKey
from app.modules.api_keys.service import ApiKeyService

Limit = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]
Cursor = Annotated[str | None, Query(max_length=200)]
# What each operation can answer (besides 422, and the 413 and 500 of any operation). A key is refused by every route
# that manages keys (403); only the route a key asks about itself also answers 429 for a key that asked too often.
LIST_ERRORS = errors(400, 401, 403, 503)
CREATE_ERRORS = errors(400, 401, 403, 409, 429, 503)
REVOKE_ERRORS = errors(401, 403, 404, 429, 503)
CURRENT_ERRORS = errors(401, 403, 404, 429, 503)
NOT_A_MEMBER = errors(404)


class ApiKeyView(BaseModel):
    """One key as it is listed. The key itself is told once, when it is made."""

    id: UUID
    name: str
    scopes: list[str]
    organization_scoped: bool
    start: str = Field(description="The first characters of the key")
    last_four: str = Field(description="The last four characters of the key")
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None = Field(description="Written at most once in five minutes")
    expired: bool
    mine: bool = Field(description="Whether the caller made it")

    @classmethod
    def from_record(cls, record: ApiKey, ctx: TenantContext, now: datetime) -> Self:
        return cls(
            id=record.id,
            name=record.name,
            scopes=list(record.scopes),
            organization_scoped=record.org_id is not None,
            start=record.start,
            last_four=record.last_four,
            created_at=record.created_at,
            expires_at=record.expires_at,
            last_used_at=record.last_used_at,
            expired=record.expires_at <= now,
            mine=record.user_id == ctx.user_id,
        )


class ApiKeyAbilities(BaseModel):
    create: bool
    manage_all: bool


class ApiKeyPage(BaseModel):
    items: list[ApiKeyView]
    next_cursor: str | None
    # What the caller may do in this context. The UI shows actions from it, not from a role (ARCH-03).
    can: ApiKeyAbilities
    scopes: list[str] = Field(description="The permissions a key made now, here, may name")
    enabled: bool = Field(description="False while this server refuses every key (API_KEYS_ENABLED)")


class ApiKeyCreate(StrictInput):
    name: str = Field(min_length=1, max_length=MAX_NAME_LENGTH)
    scopes: list[Annotated[str, Field(min_length=1, max_length=MAX_SCOPE_LENGTH)]] = Field(
        min_length=1, max_length=MAX_SCOPES, description="Permissions the caller holds, such as project:read"
    )
    expires_in_days: int = Field(ge=1, le=MAX_LIFETIME_DAYS)


class CreatedApiKey(BaseModel):
    key: str = Field(description="The key itself, told only in this response")
    api_key: ApiKeyView


class CurrentApiKey(BaseModel):
    """What a key is told about itself."""

    id: UUID
    name: str
    context: Literal["personal", "organization"]
    organization_id: str | None = Field(description="Clerk organization ID; null for a personal key")
    scopes: list[str]
    created_at: datetime
    expires_at: datetime


def build_router(
    keys: ApiKeyService, auth: AuthDeps, clock: Clock, request_transaction: Any, write_limit: Any
) -> APIRouter:
    router = APIRouter(
        tags=["api-keys"],
        dependencies=[Depends(auth.authenticate), Depends(request_transaction, scope="function"), write_limit],
    )
    Identity = Annotated[VerifiedIdentity, Depends(auth.authenticate)]
    Personal = Annotated[TenantContext, Depends(auth.personal)]
    Organization = Annotated[TenantContext, Depends(auth.organization)]
    OfKey = Annotated[TenantContext, Depends(auth.key_context)]

    def page(ctx: TenantContext, limit: int, cursor: str | None) -> ApiKeyPage:
        records = keys.listing(ctx, limit, decode_cursor(cursor))
        last = records[-1] if len(records) == limit else None
        can, now = keys.abilities(ctx), clock.now()
        return ApiKeyPage(
            items=[ApiKeyView.from_record(r, ctx, now) for r in records],
            next_cursor=encode_cursor(last.created_at, last.id) if last else None,
            can=ApiKeyAbilities(create=can.create, manage_all=can.manage_all),
            scopes=list(keys.scopes_offered(ctx)),
            enabled=keys.enabled,
        )

    def made(ctx: TenantContext, body: ApiKeyCreate) -> CreatedApiKey:
        token, key = keys.create(ctx, body.name, body.scopes, body.expires_in_days, request_id_var.get())
        return CreatedApiKey(key=token, api_key=ApiKeyView.from_record(key, ctx, clock.now()))

    # Declared before the route with a key's ID, which would otherwise read "current" as one.
    @router.get(
        "/api-keys/current",
        response_model=CurrentApiKey,
        responses=CURRENT_ERRORS,
        dependencies=[requires(Access.OWN_ACCOUNT, answers_keys=True)],
    )
    def get_current_api_key(identity: Identity, ctx: OfKey) -> CurrentApiKey:
        """What the key this request is made with is: its name, context, scopes and expiry."""
        if identity.key is None:  # key_context refuses a session already
            raise RuntimeError("a route that answers keys ran without one")
        key = keys.current(ctx, identity.key.key_id)
        return CurrentApiKey(
            id=key.id,
            name=key.name,
            context="personal" if key.org_id is None else "organization",
            organization_id=ctx.external_org_id,
            scopes=list(key.scopes),
            created_at=key.created_at,
            expires_at=key.expires_at,
        )

    # Each handler's name is its operation ID in the OpenAPI document, and its docstring the operation's description.
    @router.get(
        "/api-keys", response_model=ApiKeyPage, responses=LIST_ERRORS, dependencies=[requires(Access.OWN_ACCOUNT)]
    )
    def list_api_keys(ctx: Personal, limit: Limit = DEFAULT_PAGE_SIZE, cursor: Cursor = None) -> ApiKeyPage:
        """List the caller's personal API keys, newest first, one page at a time."""
        return page(ctx, limit, cursor)

    @router.post(
        "/api-keys",
        response_model=CreatedApiKey,
        status_code=201,
        responses=CREATE_ERRORS,
        dependencies=[requires(Access.OWN_ACCOUNT)],
    )
    def create_api_key(body: ApiKeyCreate, ctx: Personal) -> CreatedApiKey:
        """Make a key for the caller's personal context. The response is the only place the key is told."""
        return made(ctx, body)

    @router.delete(
        "/api-keys/{key_id}",
        status_code=204,
        responses=REVOKE_ERRORS,
        dependencies=[requires(Access.OWN_ACCOUNT)],
    )
    def delete_api_key(key_id: UUID, ctx: Personal) -> Response:
        """Revoke one of the caller's personal keys: it is refused from then on."""
        keys.revoke(ctx, key_id, request_id_var.get())
        return Response(status_code=204)

    @router.get(
        "/orgs/{org_id}/api-keys",
        response_model=ApiKeyPage,
        responses={**LIST_ERRORS, **NOT_A_MEMBER},
        dependencies=[requires(Access.ANY_MEMBER)],
    )
    def list_org_api_keys(ctx: Organization, limit: Limit = DEFAULT_PAGE_SIZE, cursor: Cursor = None) -> ApiKeyPage:
        """List the caller's API keys of the organization, or every member's for an administrator."""
        return page(ctx, limit, cursor)

    @router.post(
        "/orgs/{org_id}/api-keys",
        response_model=CreatedApiKey,
        status_code=201,
        responses={**CREATE_ERRORS, **NOT_A_MEMBER},
        dependencies=[requires(Access.ANY_MEMBER)],
    )
    def create_org_api_key(body: ApiKeyCreate, ctx: Organization) -> CreatedApiKey:
        """Make a key for the organization. The response is the only place the key is told."""
        return made(ctx, body)

    @router.delete(
        "/orgs/{org_id}/api-keys/{key_id}",
        status_code=204,
        responses=REVOKE_ERRORS,
        dependencies=[requires(Access.ANY_MEMBER)],
    )
    def delete_org_api_key(key_id: UUID, ctx: Organization) -> Response:
        """Revoke a key of the organization: the caller's own, or anyone's for an administrator."""
        keys.revoke(ctx, key_id, request_id_var.get())
        return Response(status_code=204)

    return router
