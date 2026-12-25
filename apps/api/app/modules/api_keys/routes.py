"""A person's keys for the app's API, in their personal context and in each organization's (KEY-04 to KEY-07,
KEY-10). A session manages them: none of these routes takes a key, so a key is refused here as an unknown token is."""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the
# dependency aliases defined inside the router factories at definition time.

from datetime import datetime
from typing import Annotated, Any, Self
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field

from app.kernel.http.auth import AuthDeps, requires
from app.kernel.http.schemas import StrictInput, errors
from app.kernel.request_context import request_id_var
from app.kernel.tenancy import TenantContext
from app.modules.api_keys import domain
from app.modules.api_keys.domain import API_KEY_CREATE, API_KEY_READ, API_KEY_REVOKE
from app.modules.api_keys.domain import ApiKey as ApiKeyRecord
from app.modules.api_keys.service import ApiKeyService

# The errors each operation can answer (besides 422, and the 413 and 500 of any operation). An organization route also
# answers 404 to a caller who is not a member (TEN-05). A write is counted (429, SEC-09); 503 is also what a new key
# answers while keys are turned off.
LIST_ERRORS = errors(401, 403, 503)
CREATE_ERRORS = errors(400, 401, 403, 409, 429, 503)
DELETE_ERRORS = errors(401, 403, 404, 429, 503)
NOT_A_MEMBER = errors(404)


class ApiKey(BaseModel):
    id: UUID
    name: str
    # The first characters of the key after its prefix, to tell one key from another.
    hint: str
    # What the key may read, while its owner's role grants it too.
    permissions: list[str]
    organization_scoped: bool
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None

    @classmethod
    def from_record(cls, record: ApiKeyRecord) -> Self:
        return cls(
            id=record.id,
            name=record.name,
            hint=record.hint,
            permissions=list(record.permissions),
            organization_scoped=record.org_id is not None,
            created_at=record.created_at,
            expires_at=record.expires_at,
            last_used_at=record.last_used_at,
        )


class ApiKeyCreated(ApiKey):
    # The key itself, in this answer only: nothing stores it, so no other answer can give it again.
    key: str


class ApiKeyCapabilities(BaseModel):
    create: bool
    revoke: bool


class ApiKeyList(BaseModel):
    # The caller's keys of this context, newest first: those that work, and those that expired in the last 30 days.
    items: list[ApiKey]
    can: ApiKeyCapabilities
    # False while keys are turned off: none is made and none is taken.
    enabled: bool
    # What a new key of the caller's may hold.
    permissions: list[str]


class ApiKeyCreate(StrictInput):
    name: str = Field(min_length=1, max_length=domain.MAX_NAME_LENGTH)
    permissions: list[Annotated[str, Field(max_length=100)]] = Field(min_length=1, max_length=domain.MAX_PERMISSIONS)
    expires_in_days: int = Field(default=domain.DEFAULT_EXPIRY_DAYS, ge=1, le=domain.MAX_EXPIRY_DAYS)


def build_router(keys: ApiKeyService, auth: AuthDeps, request_transaction: Any, write_limit: Any) -> APIRouter:
    router = APIRouter(
        tags=["api-keys"],
        dependencies=[Depends(auth.authenticate), Depends(request_transaction, scope="function"), write_limit],
    )
    Personal = Annotated[TenantContext, Depends(auth.personal)]
    Organization = Annotated[TenantContext, Depends(auth.organization)]

    def listing(ctx: TenantContext) -> ApiKeyList:
        records = keys.list(ctx)
        can = keys.capabilities(ctx)
        return ApiKeyList(
            items=[ApiKey.from_record(record) for record in records],
            can=ApiKeyCapabilities(create=can.create, revoke=can.revoke),
            enabled=keys.enabled,
            permissions=keys.grantable(ctx),
        )

    def made(ctx: TenantContext, body: ApiKeyCreate) -> ApiKeyCreated:
        record, key = keys.create(ctx, body.name, body.permissions, body.expires_in_days, request_id_var.get())
        return ApiKeyCreated(**ApiKey.from_record(record).model_dump(), key=key)

    def revoked(ctx: TenantContext, key_id: UUID) -> Response:
        keys.revoke(ctx, key_id, request_id_var.get())
        return Response(status_code=204)

    # Each handler's name is its operation ID in the OpenAPI document, and its docstring the operation's description.
    @router.get("/api-keys", response_model=ApiKeyList, responses=LIST_ERRORS, dependencies=[requires(API_KEY_READ)])
    def list_api_keys(ctx: Personal) -> ApiKeyList:
        """List the caller's API keys of their personal context, newest first. No answer holds a key."""
        return listing(ctx)

    @router.post(
        "/api-keys",
        response_model=ApiKeyCreated,
        status_code=201,
        responses=CREATE_ERRORS,
        dependencies=[requires(API_KEY_CREATE)],
    )
    def create_api_key(body: ApiKeyCreate, ctx: Personal) -> ApiKeyCreated:
        """Make an API key for the caller's personal context. The answer holds the key, once: no other answer does."""
        return made(ctx, body)

    @router.delete(
        "/api-keys/{key_id}", status_code=204, responses=DELETE_ERRORS, dependencies=[requires(API_KEY_REVOKE)]
    )
    def delete_api_key(key_id: UUID, ctx: Personal) -> Response:
        """Revoke one of the caller's API keys of their personal context: it is refused from the next request on."""
        return revoked(ctx, key_id)

    @router.get(
        "/orgs/{org_id}/api-keys",
        response_model=ApiKeyList,
        responses={**LIST_ERRORS, **NOT_A_MEMBER},
        dependencies=[requires(API_KEY_READ)],
    )
    def list_org_api_keys(ctx: Organization) -> ApiKeyList:
        """List the caller's own API keys of the organization, newest first. No answer holds a key."""
        return listing(ctx)

    @router.post(
        "/orgs/{org_id}/api-keys",
        response_model=ApiKeyCreated,
        status_code=201,
        responses={**CREATE_ERRORS, **NOT_A_MEMBER},
        dependencies=[requires(API_KEY_CREATE)],
    )
    def create_org_api_key(body: ApiKeyCreate, ctx: Organization) -> ApiKeyCreated:
        """Make an API key of the caller's for the organization. The answer holds the key, once: no other answer
        does."""
        return made(ctx, body)

    @router.delete(
        "/orgs/{org_id}/api-keys/{key_id}",
        status_code=204,
        responses=DELETE_ERRORS,
        dependencies=[requires(API_KEY_REVOKE)],
    )
    def delete_org_api_key(key_id: UUID, ctx: Organization) -> Response:
        """Revoke one of the caller's own API keys of the organization: it is refused from the next request on."""
        return revoked(ctx, key_id)

    return router
