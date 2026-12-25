"""Outgoing-webhook endpoints, their secrets and deliveries, in personal and organization contexts."""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the
# dependency aliases defined inside the router factories at definition time.

from datetime import datetime
from typing import Annotated, Any, Self
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from pydantic import AfterValidator, BaseModel, Field

from app.kernel.http.auth import AuthDeps, requires
from app.kernel.http.idempotency import IdempotentCreate, IdempotentCreates, idempotency_responses
from app.kernel.http.schemas import StrictInput, errors
from app.kernel.pagination import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, decode_cursor, encode_cursor
from app.kernel.request_context import request_id_var
from app.kernel.tenancy import TenantContext
from app.modules.outgoing_webhooks.domain import (
    WEBHOOK_MANAGE,
    Delivery,
    DeliveryStatus,
    DisabledReason,
    Endpoint,
    Failure,
    Secret,
    Sending,
    webhook_id,
)
from app.modules.outgoing_webhooks.service import WebhookService

Limit = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]
Cursor = Annotated[str | None, Query(max_length=200)]
# The errors each operation can answer (besides 422, and the 413 and 500 of any operation). Everything here is for a
# caller with webhook:manage, so every operation can answer 403; a write is also counted (429, SEC-09). An
# organization route also answers 404 to a caller who is not a member (TEN-05). 503 is also what the secret, a rotation,
# a test and a redelivery answer while sending is turned off.
LIST_ERRORS = errors(401, 403, 503)
CREATE_ERRORS = errors(400, 401, 403, 409, 429, 503)
CHANGE_ERRORS = errors(400, 401, 403, 404, 409, 429, 503)
ENDPOINT_ERRORS = errors(401, 403, 404, 429, 503)
ROTATE_ERRORS = errors(400, 401, 403, 404, 409, 429, 503)
PAGE_ERRORS = errors(400, 401, 403, 404, 503)
NOT_A_MEMBER = errors(404)
# Far more than a server offers: an endpoint's events are a choice among them.
MAX_EVENT_CHOICES = 100


def _few_choices(events: list[str]) -> list[str]:
    if len(events) > MAX_EVENT_CHOICES:
        raise ValueError(f"Choose at most {MAX_EVENT_CHOICES} events.")
    return events


# Checked here rather than declared: a "maxItems" added to a published field is a change the contract check calls
# breaking.
EventChoices = Annotated[list[str], AfterValidator(_few_choices)]


class WebhookEndpoint(BaseModel):
    id: UUID
    url: str
    events: list[str]
    enabled: bool
    # Why it is off: its owner turned it off, it answered 410, or it kept failing.
    disabled_reason: DisabledReason | None
    disabled_at: datetime | None
    secret_version: int
    # Until when the secret before the current one signs too, after a rotation.
    previous_secret_valid_until: datetime | None
    organization_scoped: bool
    created_at: datetime
    # One more at each change of the address or the events. Give it back when saving them.
    revision: int
    # While set, only tests and redeliveries are sent to it: it did not answer in time, or takes long to answer.
    paused_until: datetime | None

    @classmethod
    def from_record(cls, record: Endpoint, previous_until: datetime | None, paused_until: datetime | None) -> Self:
        return cls(
            id=record.id,
            url=record.url,
            events=list(record.events),
            enabled=record.enabled,
            disabled_reason=record.disabled_reason,
            disabled_at=record.disabled_at,
            secret_version=record.secret_version,
            previous_secret_valid_until=previous_until,
            organization_scoped=record.org_id is not None,
            created_at=record.created_at,
            revision=record.revision,
            paused_until=paused_until,
        )


class OfferedEvent(BaseModel):
    name: str
    description: str


class WebhookCapabilities(BaseModel):
    manage: bool


class WebhookEndpointList(BaseModel):
    # Every endpoint of the context, newest first: there are at most a few, so no pages.
    items: list[WebhookEndpoint]
    can: WebhookCapabilities
    # The events an endpoint can subscribe to.
    events: list[OfferedEvent]
    # "on" sends; "mock" records deliveries and sends nothing; "off" makes none.
    sending: Sending


class WebhookDelivery(BaseModel):
    id: UUID
    # What the request carries as its webhook-id, at every attempt and every redelivery.
    webhook_id: str
    event: str
    status: DeliveryStatus
    attempts: int
    response_status: int | None
    failure: Failure | None
    duration_ms: int | None
    created_at: datetime
    last_attempt_at: datetime | None

    @classmethod
    def from_record(cls, record: Delivery) -> Self:
        return cls(
            id=record.id,
            webhook_id=webhook_id(record.id),
            event=record.event_name,
            status=record.status,
            attempts=record.attempts,
            response_status=record.response_status,
            failure=record.failure,
            duration_ms=record.duration_ms,
            created_at=record.created_at,
            last_attempt_at=record.last_attempt_at,
        )


class WebhookDeliveryPage(BaseModel):
    items: list[WebhookDelivery]
    next_cursor: str | None
    can: WebhookCapabilities


class WebhookSecret(BaseModel):
    secret: str
    version: int
    previous_secret_valid_until: datetime | None

    @classmethod
    def from_record(cls, record: Secret) -> Self:
        return cls(
            secret=record.secret, version=record.version, previous_secret_valid_until=record.previous_secret_until
        )


class WebhookEndpointCreate(StrictInput):
    url: str = Field(min_length=1, max_length=2048)
    events: EventChoices


class WebhookEndpointChange(StrictInput):
    # What is left out stays as it is, so that turning an endpoint off from a page that is out of date changes nothing
    # else.
    url: str | None = Field(default=None, min_length=1, max_length=2048)
    events: EventChoices | None = None
    enabled: bool | None = None
    # The revision the address and the events were read at: a change of either since then answers 409.
    revision: int | None = Field(default=None, ge=1, le=2**31 - 1)


class WebhookSecretRotation(StrictInput):
    # The secret_version the endpoint showed: a second rotation of the same one is refused.
    version: int = Field(ge=1, le=2**31 - 1)


def build_router(
    webhooks: WebhookService,
    auth: AuthDeps,
    request_transaction: Any,
    write_limit: Any,
    idempotent_creates: IdempotentCreates,
) -> APIRouter:
    # Database-only: a delivery is sent after the response, by the outbox. The token is verified before the request
    # takes an admission place, and a write is counted once it has one.
    router = APIRouter(
        tags=["webhook-endpoints"],
        dependencies=[Depends(auth.authenticate), Depends(request_transaction, scope="function"), write_limit],
    )
    Idempotent = Annotated[IdempotentCreate, Depends(idempotent_creates.dependency)]

    def endpoint_of(record: Endpoint) -> WebhookEndpoint:
        return WebhookEndpoint.from_record(
            record, webhooks.previous_secret_until(record), webhooks.paused_until(record)
        )

    def can(ctx: TenantContext) -> WebhookCapabilities:
        return WebhookCapabilities(manage=webhooks.capabilities(ctx).manage)

    def listed(ctx: TenantContext) -> WebhookEndpointList:
        return WebhookEndpointList(
            items=[endpoint_of(record) for record in webhooks.endpoints(ctx)],
            can=can(ctx),
            events=[OfferedEvent(name=e.name, description=e.description) for e in webhooks.offered],
            sending=webhooks.sending,
        )

    def created(ctx: TenantContext, body: WebhookEndpointCreate) -> WebhookEndpoint:
        return endpoint_of(webhooks.create(ctx, body.url, body.events, request_id_var.get()))

    def changed(ctx: TenantContext, endpoint_id: UUID, body: WebhookEndpointChange) -> WebhookEndpoint:
        record = webhooks.change(
            ctx,
            endpoint_id,
            request_id_var.get(),
            url=body.url,
            events=body.events,
            enabled=body.enabled,
            revision=body.revision,
        )
        return endpoint_of(record)

    def page(ctx: TenantContext, endpoint_id: UUID, limit: int, cursor: str | None) -> WebhookDeliveryPage:
        records = webhooks.deliveries(ctx, endpoint_id, limit, decode_cursor(cursor))
        last = records[-1] if len(records) == limit else None
        return WebhookDeliveryPage(
            items=[WebhookDelivery.from_record(r) for r in records],
            next_cursor=encode_cursor(last.created_at, last.id) if last else None,
            can=can(ctx),
        )

    Personal = Annotated[TenantContext, Depends(auth.personal)]
    Organization = Annotated[TenantContext, Depends(auth.organization)]
    _MANAGE = [requires(WEBHOOK_MANAGE)]

    # Each handler's name is its operation ID in the OpenAPI document, and its docstring the operation's description.
    @router.get("/webhook-endpoints", response_model=WebhookEndpointList, responses=LIST_ERRORS, dependencies=_MANAGE)
    def list_webhook_endpoints(ctx: Personal) -> WebhookEndpointList:
        """List your own webhook endpoints, and the events one can subscribe to."""
        return listed(ctx)

    @router.post(
        "/webhook-endpoints",
        response_model=WebhookEndpoint,
        status_code=201,
        responses={**CREATE_ERRORS, **idempotency_responses()},
        dependencies=_MANAGE,
    )
    def create_webhook_endpoint(
        body: WebhookEndpointCreate, ctx: Personal, idempotent: Idempotent
    ) -> WebhookEndpoint | Response:
        """Register an address that receives the chosen events of your own, at least one."""
        return idempotent.run(ctx, lambda: created(ctx, body))

    @router.post(
        "/webhook-endpoints/{endpoint_id}",
        response_model=WebhookEndpoint,
        responses=CHANGE_ERRORS,
        dependencies=_MANAGE,
    )
    def set_webhook_endpoint(endpoint_id: UUID, body: WebhookEndpointChange, ctx: Personal) -> WebhookEndpoint:
        """Change an endpoint's address, events or whether it is on. Turning it on again starts anew."""
        return changed(ctx, endpoint_id, body)

    @router.delete("/webhook-endpoints/{endpoint_id}", status_code=204, responses=ENDPOINT_ERRORS, dependencies=_MANAGE)
    def delete_webhook_endpoint(endpoint_id: UUID, ctx: Personal) -> Response:
        """Delete an endpoint and its deliveries. Deliveries still waiting are not sent."""
        webhooks.delete(ctx, endpoint_id, request_id_var.get())
        return Response(status_code=204)

    @router.post(
        "/webhook-endpoints/{endpoint_id}/secret",
        response_model=WebhookSecret,
        responses=ENDPOINT_ERRORS,
        dependencies=_MANAGE,
    )
    def open_webhook_secret(endpoint_id: UUID, ctx: Personal, response: Response) -> WebhookSecret:
        """Show the secret the endpoint's requests are signed with. Recorded in the audit log."""
        response.headers["Cache-Control"] = "no-store"
        return WebhookSecret.from_record(webhooks.secret(ctx, endpoint_id, request_id_var.get()))

    @router.post(
        "/webhook-endpoints/{endpoint_id}/rotate-secret",
        response_model=WebhookEndpoint,
        responses=ROTATE_ERRORS,
        dependencies=_MANAGE,
    )
    def start_webhook_secret_rotation(endpoint_id: UUID, body: WebhookSecretRotation, ctx: Personal) -> WebhookEndpoint:
        """Change the endpoint's secret. The previous one signs too for 24 hours."""
        return endpoint_of(webhooks.rotate(ctx, endpoint_id, body.version, request_id_var.get()))

    # A test is started, not created, as a redelivery is: a repeat only sends another one, so it takes no
    # Idempotency-Key (the rule for ``create_*`` operations). Both are limited to 10 a minute per user.
    @router.post(
        "/webhook-endpoints/{endpoint_id}/test",
        response_model=WebhookDelivery,
        responses=ENDPOINT_ERRORS,
        dependencies=_MANAGE,
    )
    def start_webhook_test(endpoint_id: UUID, ctx: Personal) -> WebhookDelivery:
        """Send the event endpoint.test to an endpoint, whether or not it is on."""
        return WebhookDelivery.from_record(webhooks.test(ctx, endpoint_id))

    @router.get(
        "/webhook-endpoints/{endpoint_id}/deliveries",
        response_model=WebhookDeliveryPage,
        responses=PAGE_ERRORS,
        dependencies=_MANAGE,
    )
    def list_webhook_deliveries(
        endpoint_id: UUID, ctx: Personal, limit: Limit = DEFAULT_PAGE_SIZE, cursor: Cursor = None
    ) -> WebhookDeliveryPage:
        """List an endpoint's deliveries of the last 30 days, newest first, one page at a time."""
        return page(ctx, endpoint_id, limit, cursor)

    @router.post(
        "/webhook-endpoints/{endpoint_id}/deliveries/{delivery_id}/redeliver",
        response_model=WebhookDelivery,
        responses=ENDPOINT_ERRORS,
        dependencies=_MANAGE,
    )
    def start_webhook_redelivery(endpoint_id: UUID, delivery_id: UUID, ctx: Personal) -> WebhookDelivery:
        """Send a delivery again, with the same webhook-id."""
        return WebhookDelivery.from_record(webhooks.redeliver(ctx, endpoint_id, delivery_id))

    @router.get(
        "/orgs/{org_id}/webhook-endpoints",
        response_model=WebhookEndpointList,
        responses={**LIST_ERRORS, **NOT_A_MEMBER},
        dependencies=_MANAGE,
    )
    def list_org_webhook_endpoints(ctx: Organization) -> WebhookEndpointList:
        """List the organization's webhook endpoints, and the events one can subscribe to."""
        return listed(ctx)

    @router.post(
        "/orgs/{org_id}/webhook-endpoints",
        response_model=WebhookEndpoint,
        status_code=201,
        responses={**CREATE_ERRORS, **idempotency_responses(), **NOT_A_MEMBER},
        dependencies=_MANAGE,
    )
    def create_org_webhook_endpoint(
        body: WebhookEndpointCreate, ctx: Organization, idempotent: Idempotent
    ) -> WebhookEndpoint | Response:
        """Register an address that receives the chosen events of the organization, at least one."""
        return idempotent.run(ctx, lambda: created(ctx, body))

    @router.post(
        "/orgs/{org_id}/webhook-endpoints/{endpoint_id}",
        response_model=WebhookEndpoint,
        responses={**CHANGE_ERRORS, **NOT_A_MEMBER},
        dependencies=_MANAGE,
    )
    def set_org_webhook_endpoint(endpoint_id: UUID, body: WebhookEndpointChange, ctx: Organization) -> WebhookEndpoint:
        """Change an endpoint's address, events or whether it is on. Turning it on again starts anew."""
        return changed(ctx, endpoint_id, body)

    @router.delete(
        "/orgs/{org_id}/webhook-endpoints/{endpoint_id}",
        status_code=204,
        responses={**ENDPOINT_ERRORS, **NOT_A_MEMBER},
        dependencies=_MANAGE,
    )
    def delete_org_webhook_endpoint(endpoint_id: UUID, ctx: Organization) -> Response:
        """Delete an endpoint and its deliveries. Deliveries still waiting are not sent."""
        webhooks.delete(ctx, endpoint_id, request_id_var.get())
        return Response(status_code=204)

    @router.post(
        "/orgs/{org_id}/webhook-endpoints/{endpoint_id}/secret",
        response_model=WebhookSecret,
        responses={**ENDPOINT_ERRORS, **NOT_A_MEMBER},
        dependencies=_MANAGE,
    )
    def open_org_webhook_secret(endpoint_id: UUID, ctx: Organization, response: Response) -> WebhookSecret:
        """Show the secret the endpoint's requests are signed with. Recorded in the audit log."""
        response.headers["Cache-Control"] = "no-store"
        return WebhookSecret.from_record(webhooks.secret(ctx, endpoint_id, request_id_var.get()))

    @router.post(
        "/orgs/{org_id}/webhook-endpoints/{endpoint_id}/rotate-secret",
        response_model=WebhookEndpoint,
        responses={**ROTATE_ERRORS, **NOT_A_MEMBER},
        dependencies=_MANAGE,
    )
    def start_org_webhook_secret_rotation(
        endpoint_id: UUID, body: WebhookSecretRotation, ctx: Organization
    ) -> WebhookEndpoint:
        """Change the endpoint's secret. The previous one signs too for 24 hours."""
        return endpoint_of(webhooks.rotate(ctx, endpoint_id, body.version, request_id_var.get()))

    @router.post(
        "/orgs/{org_id}/webhook-endpoints/{endpoint_id}/test",
        response_model=WebhookDelivery,
        responses={**ENDPOINT_ERRORS, **NOT_A_MEMBER},
        dependencies=_MANAGE,
    )
    def start_org_webhook_test(endpoint_id: UUID, ctx: Organization) -> WebhookDelivery:
        """Send the event endpoint.test to an endpoint, whether or not it is on."""
        return WebhookDelivery.from_record(webhooks.test(ctx, endpoint_id))

    @router.get(
        "/orgs/{org_id}/webhook-endpoints/{endpoint_id}/deliveries",
        response_model=WebhookDeliveryPage,
        responses=PAGE_ERRORS,
        dependencies=_MANAGE,
    )
    def list_org_webhook_deliveries(
        endpoint_id: UUID, ctx: Organization, limit: Limit = DEFAULT_PAGE_SIZE, cursor: Cursor = None
    ) -> WebhookDeliveryPage:
        """List an endpoint's deliveries of the last 30 days, newest first, one page at a time."""
        return page(ctx, endpoint_id, limit, cursor)

    @router.post(
        "/orgs/{org_id}/webhook-endpoints/{endpoint_id}/deliveries/{delivery_id}/redeliver",
        response_model=WebhookDelivery,
        responses={**ENDPOINT_ERRORS, **NOT_A_MEMBER},
        dependencies=_MANAGE,
    )
    def start_org_webhook_redelivery(endpoint_id: UUID, delivery_id: UUID, ctx: Organization) -> WebhookDelivery:
        """Send a delivery again, with the same webhook-id."""
        return WebhookDelivery.from_record(webhooks.redeliver(ctx, endpoint_id, delivery_id))

    return router
