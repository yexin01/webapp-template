"""Outgoing webhooks: what an owner may do with its endpoints, and the two outbox handlers that send events (HOOK-01 to
HOOK-08).

One domain event that a module offers (``app.kernel.public_events``) becomes one delivery for each endpoint of its
owner that subscribes, each with an event of its own that sends it. So each endpoint has its own retries, with the
outbox's backoff. Sending is slow work (``module.py`` subscribes it with ``slow=True``): it runs on places of its own,
so no event that is not slow waits for a customer's server. All owners share those places, so an endpoint that does not
answer, or takes long to, is set aside for a while (``rest_after``): what waits for it is put off, and spends no
attempt.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from app.kernel.application.outbox import prune_in_batches
from app.kernel.application.rate_limit import RateLimiter
from app.kernel.application.tenant_writes import require_member
from app.kernel.authorization import authorize, is_allowed
from app.kernel.errors import ConflictError, DomainError, ForbiddenError, NotConfiguredError, NotFoundError
from app.kernel.events import Delivered, DomainEvent, PutOffError, RetryLaterError
from app.kernel.pagination import PageCursor, bounded_limit
from app.kernel.ports import AuditEntry, Clock, Transactions, Tx
from app.kernel.public_events import TEST_EVENT_NAME, PublicEvent
from app.kernel.tenancy import TenantContext
from app.modules.identity.api import UserDeleted
from app.modules.outgoing_webhooks.domain import (
    BY_HAND_PER_MINUTE,
    DELIVERY_RETENTION,
    GIVE_UP_AFTER,
    LONGEST_REST,
    MAX_ENDPOINTS,
    ROTATION_OVERLAP,
    WEBHOOK_MANAGE,
    Capabilities,
    Delivery,
    DeliveryDue,
    DeliveryStatus,
    DisabledReason,
    DueDelivery,
    Endpoint,
    Failure,
    Secret,
    Sending,
    chosen_events,
    endpoint_secret,
    endpoint_url,
    failure_of,
    message_body,
    rest_after,
    secret_key,
    sent_by_hand,
    signed_headers,
    signing_versions,
    turns_off,
    webhook_id,
)
from app.modules.outgoing_webhooks.ports import AddressCheck, Sender, WebhookRepository

logger = logging.getLogger(__name__)

_PRUNE_BATCH = 1_000
_OFF = "Outgoing webhooks are turned off in this environment."
_TARGET = "webhook_endpoint"


class WebhookService:
    def __init__(
        self,
        tx: Transactions[WebhookRepository],
        clock: Clock,
        sender: Sender,
        check_address: AddressCheck,
        limiter: RateLimiter,
        *,
        events: Sequence[PublicEvent[Any]],
        signing_key: bytes,
        sending: Sending,
        max_attempts: int,
    ) -> None:
        self._tx = tx
        self._clock = clock
        self._sender = sender
        self._check_address = check_address
        self._limiter = limiter
        self._key = signing_key
        self._max_attempts = max_attempts
        self.sending = sending
        self.offered = tuple(events)
        self._names = frozenset(event.name for event in self.offered)
        self._by_class: dict[type[DomainEvent], list[PublicEvent[Any]]] = {}
        for offer in self.offered:
            self._by_class.setdefault(offer.event, []).append(offer)

    # ------------------------------------------------------------------------------------------- what owners do

    def capabilities(self, ctx: TenantContext) -> Capabilities:
        return Capabilities(manage=is_allowed(ctx, WEBHOOK_MANAGE))

    def endpoints(self, ctx: TenantContext) -> list[Endpoint]:
        authorize(ctx, WEBHOOK_MANAGE)
        with self._tx.as_tenant(ctx) as t:
            return t.repo.endpoints(ctx)

    def create(self, ctx: TenantContext, url: str, events: Sequence[str], request_id: str | None) -> Endpoint:
        def add(t: Tx[WebhookRepository]) -> tuple[UUID, Endpoint]:
            address, chosen = self._address(url), chosen_events(events, self._names)
            if t.repo.count_for_new_endpoint(ctx) >= MAX_ENDPOINTS:
                raise ConflictError(f"There can be at most {MAX_ENDPOINTS} webhook endpoints. Delete one first.")
            endpoint = t.repo.create(ctx, address, chosen, self._clock.now())
            return endpoint.id, endpoint

        return self._audited(ctx, "create", None, request_id, add)

    def change(
        self,
        ctx: TenantContext,
        endpoint_id: UUID,
        request_id: str | None,
        *,
        url: str | None = None,
        events: Sequence[str] | None = None,
        enabled: bool | None = None,
        revision: int | None = None,
    ) -> Endpoint:
        """Change what is given and nothing else, so that a switch on a page that is out of date leaves the address and
        the events as they are. ``revision`` is the one the caller's form was filled from: a change of either since then
        is refused."""

        def apply(t: Tx[WebhookRepository]) -> tuple[UUID, Endpoint]:
            given = None if url is None else self._address(url)
            endpoint = self._found(t.repo.endpoint(ctx, endpoint_id, for_update=True))
            if revision is not None and revision != endpoint.revision:
                raise ConflictError("This endpoint was changed meanwhile. Load it again before saving.")
            address = endpoint.url if given is None else given
            # An event it already has may stay, though this server no longer offers it: a module that left the
            # application must not keep its endpoints from being changed.
            names = self._names.union(endpoint.events)
            chosen = endpoint.events if events is None else chosen_events(events, names)
            reason, since = endpoint.disabled_reason, endpoint.disabled_at
            if enabled is True:
                reason, since = None, None
            elif enabled is False and reason is None:
                reason, since = DisabledReason.OWNER, self._clock.now()
            # Another address, or one turned on again, starts with no failures and no wait behind it (HOOK-06).
            start_anew = address != endpoint.url or (enabled is True and not endpoint.enabled)
            changed = t.repo.change(
                endpoint_id,
                url=address,
                events=chosen,
                disabled_reason=reason,
                disabled_at=since,
                forget_failures=start_anew,
            )
            return endpoint_id, changed

        return self._audited(ctx, "change", endpoint_id, request_id, apply)

    def delete(self, ctx: TenantContext, endpoint_id: UUID, request_id: str | None) -> None:
        def remove(t: Tx[WebhookRepository]) -> tuple[UUID, None]:
            if not t.repo.delete(ctx, endpoint_id):
                raise NotFoundError()
            return endpoint_id, None

        self._audited(ctx, "delete", endpoint_id, request_id, remove)

    def secret(self, ctx: TenantContext, endpoint_id: UUID, request_id: str | None) -> Secret:
        def show(t: Tx[WebhookRepository]) -> tuple[UUID, Secret]:
            self._require_sending()
            endpoint = self._found(t.repo.endpoint(ctx, endpoint_id))
            secret = endpoint_secret(self._key, endpoint.id, endpoint.secret_version)
            return endpoint_id, Secret(secret, endpoint.secret_version, self.previous_secret_until(endpoint))

        return self._audited(ctx, "show_secret", endpoint_id, request_id, show)

    def rotate(self, ctx: TenantContext, endpoint_id: UUID, version: int, request_id: str | None) -> Endpoint:
        """The next secret; ``version`` is the current one as the caller saw it, so that of two who rotate at once the
        second is told, instead of ending a secret the first has not yet given to the receiver (HOOK-03)."""

        def turn(t: Tx[WebhookRepository]) -> tuple[UUID, Endpoint]:
            self._require_sending()
            self._found(t.repo.endpoint(ctx, endpoint_id, for_update=True))
            rotated = t.repo.rotate(ctx, endpoint_id, version, self._clock.now() + ROTATION_OVERLAP)
            if rotated is None:
                raise ConflictError("The secret was rotated meanwhile. Look at the endpoint again before rotating it.")
            return endpoint_id, rotated

        return self._audited(ctx, "rotate_secret", endpoint_id, request_id, turn)

    def test(self, ctx: TenantContext, endpoint_id: UUID) -> Delivery:
        """A delivery of the test event, sent after the response, whether or not the endpoint is on (HOOK-07)."""
        self._allow_by_hand(ctx)
        now = self._clock.now()
        with self._tx.as_tenant(ctx) as t:
            require_member(t, ctx, WEBHOOK_MANAGE)
            endpoint = self._found(t.repo.endpoint(ctx, endpoint_id))
            body = message_body(TEST_EVENT_NAME, now, {"endpoint_id": str(endpoint.id)})
            delivery = self._found(t.repo.add_delivery(endpoint.id, TEST_EVENT_NAME, uuid4(), body, now))
            t.record(DeliveryDue(delivery_id=delivery.id))
        return delivery

    def deliveries(self, ctx: TenantContext, endpoint_id: UUID, limit: int, after: PageCursor | None) -> list[Delivery]:
        authorize(ctx, WEBHOOK_MANAGE)
        with self._tx.as_tenant(ctx) as t:
            self._found(t.repo.endpoint(ctx, endpoint_id))
            return t.repo.deliveries(ctx, endpoint_id, bounded_limit(limit), after, self._oldest_kept())

    def redeliver(self, ctx: TenantContext, endpoint_id: UUID, delivery_id: UUID) -> Delivery:
        """The same message, with the same ``webhook-id``, sent again, whether or not the endpoint is on (HOOK-07)."""
        self._allow_by_hand(ctx)
        with self._tx.as_tenant(ctx) as t:
            require_member(t, ctx, WEBHOOK_MANAGE)
            self._found(t.repo.endpoint(ctx, endpoint_id))
            delivery = self._found(t.repo.redeliver(ctx, endpoint_id, delivery_id, self._oldest_kept()))
            t.record(DeliveryDue(delivery_id=delivery.id, redelivery=delivery.redeliveries))
        return delivery

    def previous_secret_until(self, endpoint: Endpoint) -> datetime | None:
        """Until when the secret before the current one signs too; None once it has stopped."""
        until = endpoint.previous_secret_until
        return until if until is not None and self._clock.now() < until else None

    def paused_until(self, endpoint: Endpoint) -> datetime | None:
        """Until when the server sends the endpoint nothing of its own accord, as the page says it: None when it is
        not set aside, and for a rest of some seconds (``LONGEST_REST`` at most), which is nobody's concern."""
        now = self._clock.now()
        until = endpoint.left_alone_until(now)
        return until if until is not None and until - now > LONGEST_REST else None

    # ------------------------------------------------------------------------------------------- outbox handlers

    def fan_out(self, delivered: Delivered[Any]) -> None:
        """Outbox handler of every offered event: one delivery, and one event that sends it, for each endpoint of the
        owner that subscribes to it. An event that is handled twice makes nothing more (HOOK-04)."""
        if self.sending is Sending.OFF:
            return
        event = delivered.event
        for offer in self._by_class.get(type(event), []):
            if (owner := offer.owner_of(event)) is None:
                continue
            body = message_body(offer.name, delivered.occurred_at, offer.data_of(event))
            now = self._clock.now()
            with self._tx.as_system() as t:
                for endpoint_id in t.repo.subscribed(owner, offer.name):
                    delivery = t.repo.add_delivery(endpoint_id, offer.name, delivered.id, body, now)
                    if delivery is not None:
                        t.record(DeliveryDue(delivery_id=delivery.id))

    def deliver(self, delivered: Delivered[DeliveryDue]) -> None:
        """Outbox handler: one attempt to send one delivery (HOOK-04, HOOK-05)."""
        wanted = delivered.event
        with self._tx.as_system() as t:
            due = t.repo.due(wanted.delivery_id)
        if due is None:
            return  # deleted, with its endpoint or by the job that prunes
        delivery = due.delivery
        if delivery.status is not DeliveryStatus.PENDING or delivery.redeliveries != wanted.redelivery:
            return  # done, or asked for again since: that redelivery has an event of its own
        if self.sending is Sending.OFF:
            self._close(delivery, DeliveryStatus.FAILED, None, Failure.SENDING_OFF)
        elif due.owner_deleted or (
            not due.endpoint.enabled and not sent_by_hand(delivery.event_name, delivery.redeliveries)
        ):
            # An organization or a user marked deleted has nobody to act for it: nothing leaves in its name, also
            # what was asked for by hand. Like an endpoint that is off, it ends with no attempt, and nothing is
            # counted (HOOK-02).
            self._close(delivery, DeliveryStatus.FAILED, None, Failure.ENDPOINT_OFF)
        elif self.sending is Sending.MOCK:
            self._close(delivery, DeliveryStatus.MOCKED, self._clock.now(), None)
        else:
            now = self._clock.now()
            # The event was recorded when the delivery was made, or when a person last asked for it again.
            too_old = now - delivered.occurred_at >= GIVE_UP_AFTER
            until = due.endpoint.left_alone_until(now)
            # What a person just asked for goes out once all the same. Its retries are the server's, and wait.
            asked_now = delivered.attempts == 1 and sent_by_hand(delivery.event_name, delivery.redeliveries)
            if until is None or asked_now:
                self._attempt(due, last=too_old or delivered.attempts >= self._max_attempts)
            elif too_old:
                self._give_up(due)
            else:
                # Nothing is written: the row keeps what the last attempt met, and no attempt is counted (HOOK-04).
                raise PutOffError("the endpoint is left alone", until=until)

    def forget_user(self, delivered: Delivered[UserDeleted]) -> None:
        """Outbox handler: a deleted user's own endpoints go, with their deliveries. An organization's stay."""
        with self._tx.as_system() as t:
            t.repo.forget_user(delivered.event.user_id)

    def prune(self, time_budget_seconds: float) -> int:
        """Delete deliveries older than they are kept (HOOK-07), in batches, each its own short transaction."""
        before = self._oldest_kept()

        def batch() -> int:
            with self._tx.as_system() as t:
                return t.repo.prune(before, _PRUNE_BATCH)

        return prune_in_batches(batch, _PRUNE_BATCH, time_budget_seconds)

    # ------------------------------------------------------------------------------------------------- inside

    def _attempt(self, due: DueDelivery, *, last: bool) -> None:
        delivery, endpoint, now = due.delivery, due.endpoint, self._clock.now()
        keys = [
            secret_key(endpoint_secret(self._key, endpoint.id, version))
            for version in signing_versions(endpoint.secret_version, endpoint.previous_secret_until, now)
        ]
        headers = {"Content-Type": "application/json", **signed_headers(keys, webhook_id(delivery.id), now, due.body)}
        started = time.monotonic()
        sent = self._sender.send(endpoint.url, body=due.body.encode(), headers=headers)
        took = time.monotonic() - started
        duration_ms = int(took * 1000)
        ended = self._clock.now()
        failure = sent.failure if sent.status is None else failure_of(sent.status)
        if failure is None:
            status = DeliveryStatus.DELIVERED
        elif failure is Failure.GONE or last:
            status = DeliveryStatus.FAILED
        else:
            status = DeliveryStatus.PENDING
        with self._tx.as_system() as t:
            t.repo.lock(endpoint.id)
            if (rest := rest_after(sent.status, took)) is None:
                t.repo.heard(endpoint.id, endpoint.url)
            else:
                t.repo.put_aside(endpoint.id, endpoint.url, ended + rest)
            recorded = t.repo.finish(
                delivery.id,
                delivery.redeliveries,
                status=status,
                attempted_at=now,
                response_status=sent.status,
                failure=failure,
                duration_ms=duration_ms,
            )
            if recorded:
                self._judge(t.repo, due, failure, last, now)
        self._log(delivery, sent.status if sent.status is not None else failure, duration_ms)
        if recorded and status is DeliveryStatus.PENDING:
            raise RetryLaterError("the endpoint did not take the delivery")

    def _give_up(self, due: DueDelivery) -> None:
        """End a delivery too old to wait any longer (``GIVE_UP_AFTER``) without sending it: it fails with what its
        last attempt met, or as never sent. One that was sent counts against the endpoint like a last attempt
        (HOOK-06). One that never was says nothing about the endpoint, and a working one that is only slow has many."""
        delivery, now = due.delivery, self._clock.now()
        failure = delivery.failure or Failure.PAUSED
        with self._tx.as_system() as t:
            t.repo.lock(due.endpoint.id)
            recorded = t.repo.finish(
                delivery.id,
                delivery.redeliveries,
                status=DeliveryStatus.FAILED,
                attempted_at=None,
                response_status=delivery.response_status,
                failure=failure,
                duration_ms=delivery.duration_ms,
            )
            if recorded and delivery.attempts:  # attempts counts what was really sent: a round put off adds none
                self._judge(t.repo, due, failure, True, now)
        if recorded:
            self._log(delivery, failure, 0)

    def _judge(
        self, repo: WebhookRepository, due: DueDelivery, failure: Failure | None, last: bool, now: datetime
    ) -> None:
        """What a delivery that was sent says about the endpoint (HOOK-06): ``failure`` is what its last attempt met,
        and ``last`` that it will not be tried again. It applies only while the endpoint has the address that was sent
        to."""
        delivery, endpoint = due.delivery, due.endpoint
        if failure is None:
            repo.arrived(endpoint.id, endpoint.url)
        elif failure is Failure.GONE:
            repo.turn_off(endpoint.id, endpoint.url, DisabledReason.GONE, now)
        elif last and not sent_by_hand(delivery.event_name, delivery.redeliveries):
            run = repo.failed(endpoint.id, endpoint.url, now)
            if run is not None and turns_off(*run, now):
                repo.turn_off(endpoint.id, endpoint.url, DisabledReason.FAILING, now)

    def _close(
        self, delivery: Delivery, status: DeliveryStatus, attempted_at: datetime | None, failure: Failure | None
    ) -> None:
        """End a delivery that is sent nowhere."""
        with self._tx.as_system() as t:
            recorded = t.repo.finish(
                delivery.id, delivery.redeliveries, status=status, attempted_at=attempted_at, failure=failure
            )
        if recorded:
            self._log(delivery, failure or status, 0)

    @staticmethod
    def _log(delivery: Delivery, outcome: int | Failure | DeliveryStatus | None, duration_ms: int) -> None:
        # HOOK-08: no address and no body, only the delivery's ID, the event's name, the outcome and the time.
        logger.info(
            "outgoing_webhook_delivery",
            extra={
                "delivery_id": str(delivery.id),
                "event_name": delivery.event_name,
                "status": outcome if isinstance(outcome, int) else str(outcome),
                "duration_ms": duration_ms,
            },
        )

    def _audited[T](
        self,
        ctx: TenantContext,
        action: str,
        endpoint_id: UUID | None,
        request_id: str | None,
        write: Callable[[Tx[WebhookRepository]], tuple[UUID, T]],
    ) -> T:
        """Run ``write`` in the caller's transaction if the caller may, and audit which action of which endpoint it
        was, refused or done (ADM-01), for a personal workspace too: a secret shown is worth knowing anywhere."""
        refusal: DomainError | None = None
        with self._tx.as_tenant(ctx) as t:
            try:
                require_member(t, ctx, WEBHOOK_MANAGE)
            except (ForbiddenError, NotFoundError) as error:
                refusal = error
                t.audit(self._entry(ctx, action, endpoint_id, "denied", request_id))
            else:
                target, result = write(t)
                t.audit(self._entry(ctx, action, target, "succeeded", request_id))
        if refusal is not None:
            raise refusal  # once the block has ended, so that the denial's entry is committed
        return result

    @staticmethod
    def _entry(
        ctx: TenantContext, action: str, endpoint_id: UUID | None, outcome: str, request_id: str | None
    ) -> AuditEntry:
        target = None if endpoint_id is None else str(endpoint_id)
        return AuditEntry(ctx.user_id, ctx.org_id, f"{_TARGET}:{action}", _TARGET, target, outcome, request_id)

    def _address(self, url: str) -> str:
        # ``PublicHttp`` refuses what it would never request (a private address, another port, a user name), and the
        # domain what an endpoint may not be.
        return endpoint_url(self._check_address(url))

    def _allow_by_hand(self, ctx: TenantContext) -> None:
        """For what a person sends: a test or a redelivery, counted together over all their endpoints."""
        authorize(ctx, WEBHOOK_MANAGE)
        self._require_sending()
        self._limiter.hit(f"webhook-by-hand:{ctx.user_id}", BY_HAND_PER_MINUTE, 60)

    def _require_sending(self) -> None:
        if self.sending is Sending.OFF:
            raise NotConfiguredError(_OFF)

    def _oldest_kept(self) -> datetime:
        return self._clock.now() - DELIVERY_RETENTION

    @staticmethod
    def _found[T](row: T | None) -> T:
        if row is None:
            raise NotFoundError()
        return row
