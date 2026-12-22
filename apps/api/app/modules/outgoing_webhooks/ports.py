"""Outgoing webhooks: what the use cases need from the database and the network."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.kernel.pagination import PageCursor
from app.kernel.public_events import EventOwner
from app.kernel.tenancy import TenantContext
from app.modules.outgoing_webhooks.domain import (
    Delivery,
    DeliveryStatus,
    DisabledReason,
    DueDelivery,
    Endpoint,
    Failure,
    Sent,
)


class Sender(Protocol):
    """One ``POST`` to a public address (``PublicHttp.send``): no redirect followed, one deadline, no body read."""

    def send(self, url: str, *, body: bytes, headers: Mapping[str, str]) -> Sent: ...


class AddressCheck(Protocol):
    def __call__(self, url: str) -> str:
        """The form in which ``url`` is requested; ``InvalidRequestError`` for one that never is."""
        ...


class WebhookRepository(Protocol):
    """Endpoints and deliveries. The methods with a context are requests', and reach one tenant (row-level security
    holds them to it too); those without are system work's."""

    def endpoints(self, ctx: TenantContext) -> list[Endpoint]: ...
    def endpoint(self, ctx: TenantContext, endpoint_id: UUID, *, for_update: bool = False) -> Endpoint | None: ...
    def count_for_new_endpoint(self, ctx: TenantContext) -> int:
        """How many endpoints the context's owner has, holding off another creation until this one commits."""
        ...

    def create(self, ctx: TenantContext, url: str, events: tuple[str, ...], now: datetime) -> Endpoint: ...
    def change(
        self,
        endpoint_id: UUID,
        *,
        url: str,
        events: tuple[str, ...],
        disabled_reason: DisabledReason | None,
        disabled_at: datetime | None,
        forget_failures: bool,
    ) -> Endpoint: ...
    def delete(self, ctx: TenantContext, endpoint_id: UUID) -> bool: ...
    def rotate(self, ctx: TenantContext, endpoint_id: UUID, version: int, previous_until: datetime) -> Endpoint | None:
        """The next secret version, when the current one is still ``version``; None otherwise."""
        ...

    def deliveries(
        self, ctx: TenantContext, endpoint_id: UUID, limit: int, after: PageCursor | None, since: datetime
    ) -> list[Delivery]: ...
    def redeliver(self, ctx: TenantContext, endpoint_id: UUID, delivery_id: UUID, since: datetime) -> Delivery | None:
        """The delivery pending again, one round of attempts later; None when there is none this young."""
        ...

    def add_delivery(
        self, endpoint_id: UUID, event_name: str, source_event_id: UUID, body: str, now: datetime
    ) -> Delivery | None:
        """A pending delivery, or None when this event already made one for the endpoint. For a request's test too."""
        ...

    def subscribed(self, owner: EventOwner, event_name: str) -> list[UUID]:
        """The endpoints of ``owner`` that are on and subscribe to ``event_name``, and none for an organization marked
        as deleted."""
        ...

    def due(self, delivery_id: UUID) -> DueDelivery | None: ...
    def finish(
        self,
        delivery_id: UUID,
        redeliveries: int,
        *,
        status: DeliveryStatus,
        attempted_at: datetime | None,
        response_status: int | None = None,
        failure: Failure | None = None,
        duration_ms: int | None = None,
    ) -> bool:
        """Record what came of a pending delivery's round ``redeliveries``; False when it is gone, or the round over.
        ``attempted_at`` counts one more attempt."""
        ...

    def lock(self, endpoint_id: UUID) -> None:
        """Hold the endpoint until the transaction ends. Taken before any of its deliveries is written, which is the
        order a deletion locks them in."""
        ...

    def put_aside(self, endpoint_id: UUID, url: str, until: datetime) -> None:
        """The address did not answer in time, or took long to: leave the endpoint alone until ``until``."""
        ...

    def heard(self, endpoint_id: UUID, url: str) -> None:
        """The address answered promptly: nothing waits for it any more."""
        ...

    def arrived(self, endpoint_id: UUID, url: str) -> None:
        """A delivery arrived: the run of failures is over."""
        ...

    def failed(self, endpoint_id: UUID, url: str, now: datetime) -> tuple[int, datetime] | None:
        """One more delivery in a row has failed: how many now, and since when; None when the endpoint has another
        address by now, or is off."""
        ...

    def turn_off(self, endpoint_id: UUID, url: str, reason: DisabledReason, now: datetime) -> None: ...
    def forget_user(self, user_id: UUID) -> int: ...
    def prune(self, before: datetime, limit: int) -> int: ...
