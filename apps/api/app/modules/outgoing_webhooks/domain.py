"""Outgoing webhooks: the rules (HOOK-01 to HOOK-08, T-34). Standard library and kernel core only.

A delivery is signed as the Standard Webhooks specification describes, version 1.0.0
(https://github.com/standard-webhooks/standard-webhooks/blob/main/spec/standard-webhooks.md, read 2026-12-22): the
headers ``webhook-id``, ``webhook-timestamp`` (seconds since 1970) and ``webhook-signature`` (``v1,`` and a base64
HMAC-SHA256 of ``<id>.<timestamp>.<body>``, several separated by spaces), with a secret of the ``whsec_`` form, whose
base64 part is the key. So a receiver may use any library of that specification.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import ClassVar
from uuid import UUID

from app.kernel.authorization import ADMIN_ONLY, Permission
from app.kernel.errors import InvalidRequestError
from app.kernel.events import DomainEvent, JsonValue
from app.kernel.public_events import TEST_EVENT_NAME
from app.kernel.web_address import web_address

# Seeing, changing and testing an endpoint: one permission, an administrator's in an organization (HOOK-01).
WEBHOOK_MANAGE = Permission("webhook:manage", personal=True, org_roles=ADMIN_ONLY)

# Endpoints one user, or one organization, may register. Each event is sent to each that subscribes to it.
MAX_ENDPOINTS = 10
# How long a delivery is listed and can be sent again (HOOK-07).
DELIVERY_RETENTION = timedelta(days=30)
# The whole of one attempt: looking the name up, connecting, TLS, sending, and waiting for the status.
DELIVERY_TIMEOUT_SECONDS = 10.0
# An endpoint that did not answer is sent nothing of the server's own accord for PAUSE. One that answered, but took
# longer than SLOW_ANSWER_SECONDS to, rests REST_PER_SECOND times as long as it took, whatever it said: it holds at
# most a quarter of the time of the places it takes. One that answered that it wants less (THROTTLE_STATUSES) rests
# LONGEST_REST: without that, every delivery waiting for it is sent against its limit and spends an attempt there. A
# quicker answer of any other kind ends each wait, and so does another address.
PAUSE = timedelta(minutes=5)
SLOW_ANSWER_SECONDS = 1.0
REST_PER_SECOND = 3
# No rest after an answer is longer than this: no attempt takes longer than the time limit.
LONGEST_REST = timedelta(seconds=REST_PER_SECOND * DELIVERY_TIMEOUT_SECONDS)
# The statuses with which the Standard Webhooks specification asks a sender to throttle: a limit of the receiver's was
# met, or a server in front of it is under load.
THROTTLE_STATUSES = frozenset({429, 502, 504})
# A delivery that has not arrived this long after it was made, or last asked for again, is given up at its next round,
# so that one that waits for its turn behind an endpoint left alone does not wait for ever.
GIVE_UP_AFTER = timedelta(hours=72)
# Tests and redeliveries of one user in one minute: they are sent while an endpoint is left alone, and to one that
# hangs, so a person cannot keep the server's workers on it.
BY_HAND_PER_MINUTE = 10
# After a rotation the previous secret signs too, so that a receiver can be updated without losing anything.
ROTATION_OVERLAP = timedelta(hours=24)
# An endpoint is turned off once this many deliveries in a row have failed, over at least this long (HOOK-06).
TURN_OFF_AFTER_FAILURES = 20
TURN_OFF_AFTER = timedelta(days=1)
_KEY_FORM_PREFIX = "whsec_"
# What mock mode derives secrets from when no key is set. It is written here, so it is nobody's secret: mock mode
# sends nothing, and no deployment of production runs in it.
MOCK_SIGNING_KEY = b"outgoing webhooks in mock mode: this key is public and signs nothing that is sent"
# Separates these derivations from any other use an application could make of the same key.
_DERIVATION = b"outgoing webhook secret v1"


class Sending(StrEnum):
    """What this server does with a delivery, from OUTGOING_WEBHOOKS_MODE."""

    ON = "on"  # sandbox and live
    MOCK = "mock"  # record it, and send nothing
    OFF = "off"  # disabled: make none, and refuse a test, a redelivery and the secret


class DeliveryStatus(StrEnum):
    PENDING = "pending"  # waiting for its first attempt, or for the next one
    DELIVERED = "delivered"  # the endpoint answered with a 2xx status
    FAILED = "failed"  # given up
    MOCKED = "mocked"  # recorded in mock mode, and sent nowhere


class Failure(StrEnum):
    """Why an attempt failed, in words that say nothing of what the address holds (HOOK-05)."""

    TIMEOUT = "timeout"
    # One word for a name that does not resolve, one that leads to a private address, and a server that does not take
    # the connection: telling them apart would tell an owner what names exist inside the network of this server.
    UNREACHABLE = "unreachable"
    CERTIFICATE = "certificate"
    REDIRECT = "redirect"  # a 3xx status: redirects are not followed
    STATUS = "status"  # another status that is not 2xx
    GONE = "gone"  # 410: the endpoint asks to be sent nothing more
    PAUSED = "paused"  # given up without ever being sent: the endpoint was left alone until it was too old
    # The endpoint was turned off, or its organization marked deleted, before the delivery was sent.
    ENDPOINT_OFF = "endpoint_off"
    SENDING_OFF = "sending_off"  # OUTGOING_WEBHOOKS_MODE=disabled


class DisabledReason(StrEnum):
    OWNER = "owner"  # its owner turned it off
    GONE = "gone"  # it answered 410
    FAILING = "failing"  # it kept failing


@dataclass(frozen=True, slots=True)
class Capabilities:
    """What the caller may do, one field per permission verb the write routes declare."""

    manage: bool


@dataclass(frozen=True, slots=True)
class Endpoint:
    id: UUID
    org_id: UUID | None
    url: str
    events: tuple[str, ...]
    disabled_reason: DisabledReason | None
    disabled_at: datetime | None
    secret_version: int
    previous_secret_until: datetime | None
    created_at: datetime
    # One more at each change of the address or the events, so that a form filled before it cannot save over it.
    revision: int
    # Until then nothing is sent to it but what a person asks for: it did not answer in time, or it rests after an
    # answer that took long.
    paused_until: datetime | None

    @property
    def enabled(self) -> bool:
        return self.disabled_reason is None

    def left_alone_until(self, now: datetime) -> datetime | None:
        """When the wait ends, if the endpoint is left alone now."""
        until = self.paused_until
        return until if until is not None and now < until else None


@dataclass(frozen=True, slots=True)
class Delivery:
    id: UUID
    endpoint_id: UUID
    event_name: str
    status: DeliveryStatus
    attempts: int
    response_status: int | None
    failure: Failure | None
    duration_ms: int | None
    created_at: datetime
    last_attempt_at: datetime | None
    redeliveries: int


@dataclass(frozen=True, slots=True)
class DueDelivery:
    """A delivery with what it takes to send it: its body, its endpoint as it is now, and whether the organization the
    endpoint belongs to is marked deleted."""

    delivery: Delivery
    body: str
    endpoint: Endpoint
    organization_deleted: bool


@dataclass(frozen=True, slots=True)
class Sent:
    """What came of one attempt: the status the endpoint answered with, or why there was none."""

    status: int | None
    failure: Failure | None = None


@dataclass(frozen=True, slots=True)
class Secret:
    secret: str
    version: int
    previous_secret_until: datetime | None


@dataclass(frozen=True, slots=True, kw_only=True)
class DeliveryDue(DomainEvent):
    """One delivery is to be sent. A redelivery records another with its count, and the earlier one does nothing."""

    event_type: ClassVar[str] = "outgoing_webhooks.delivery_due"
    delivery_id: UUID
    redelivery: int = 0


def webhook_id(delivery_id: UUID) -> str:
    """The ``webhook-id`` of a delivery, the same at every attempt and every redelivery, for the receiver to tell them
    apart. The specification allows no dot, which separates the parts of what is signed."""
    return f"msg_{delivery_id.hex}"


def endpoint_secret(signing_key: bytes, endpoint_id: UUID, version: int) -> str:
    """The secret of an endpoint, derived from the deployment's key and never stored (HOOK-03).

    Whoever reads the database cannot sign a request; whoever changes the key changes every secret.
    """
    message = _DERIVATION + endpoint_id.bytes + version.to_bytes(8, "big")
    digest = hmac.new(signing_key, message, hashlib.sha256).digest()
    return _KEY_FORM_PREFIX + base64.b64encode(digest).decode("ascii")


def secret_key(secret: str) -> bytes:
    """The bytes that sign, which is what a receiver's library takes the ``whsec_`` form for."""
    return base64.b64decode(secret.removeprefix(_KEY_FORM_PREFIX), validate=True)


def signing_versions(version: int, previous_until: datetime | None, now: datetime) -> tuple[int, ...]:
    """The versions of the secret that sign at ``now``: the current one, and the one before it while it still may."""
    if previous_until is not None and now < previous_until and version > 1:
        return (version, version - 1)
    return (version,)


def signature(key: bytes, msg_id: str, timestamp: int, body: str) -> str:
    signed = f"{msg_id}.{timestamp}.{body}".encode()
    return "v1," + base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()).decode("ascii")


def signed_headers(keys: Sequence[bytes], msg_id: str, now: datetime, body: str) -> dict[str, str]:
    """The three headers of the specification, signed with each key: the receiver accepts any one of them."""
    timestamp = int(now.timestamp())
    return {
        "webhook-id": msg_id,
        "webhook-timestamp": str(timestamp),
        "webhook-signature": " ".join(signature(key, msg_id, timestamp, body) for key in keys),
    }


def message_body(event_name: str, occurred_at: datetime, data: Mapping[str, JsonValue]) -> str:
    """What is sent, in the form the specification recommends: compact, and kept as it is, so that every attempt
    sends the same bytes."""
    happened = occurred_at.astimezone(UTC).isoformat().replace("+00:00", "Z")
    message = {"type": event_name, "timestamp": happened, "data": dict(data)}
    return json.dumps(message, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def endpoint_url(url: str) -> str:
    """The one form of an address to keep (``app.kernel.web_address``), which must be ``https``. Its fragment is
    left out, since it is never sent. Whether it may be requested is for ``PublicHttp`` to say."""
    address = web_address(url)
    if address is None or not address.startswith("https://"):
        raise InvalidRequestError("Give the address of a web server, starting with https://.")
    return address.partition("#")[0]


def chosen_events(names: Sequence[str], offered: Collection[str]) -> tuple[str, ...]:
    """The events an endpoint subscribes to: at least one, each once, and only of ``offered`` (HOOK-02)."""
    chosen = tuple(sorted(set(names)))
    if not chosen:
        raise InvalidRequestError("Choose at least one event.")
    if not set(chosen) <= set(offered):
        raise InvalidRequestError("Choose events from the list this server offers.")
    return chosen


def failure_of(status: int) -> Failure | None:
    """What an answer's status means: any 2xx is success, and nothing else is."""
    if 200 <= status < 300:
        return None
    if status == 410:
        return Failure.GONE
    if 300 <= status < 400:
        return Failure.REDIRECT
    return Failure.STATUS


def rest_after(status: int | None, took: float) -> timedelta | None:
    """How long an endpoint is left alone after an attempt that took ``took`` seconds and got ``status`` (None when it
    got no answer); None when it is not."""
    if status is None:
        return PAUSE
    if status in THROTTLE_STATUSES:
        return LONGEST_REST
    if took > SLOW_ANSWER_SECONDS:
        return min(timedelta(seconds=REST_PER_SECOND * took), LONGEST_REST)
    return None


def turns_off(failures: int, failing_since: datetime, now: datetime) -> bool:
    return failures >= TURN_OFF_AFTER_FAILURES and now - failing_since >= TURN_OFF_AFTER


def sent_by_hand(event_name: str, redeliveries: int) -> bool:
    """A test, or a redelivery: a person asked for it. It is sent though the endpoint is off, and a failure of it is not
    held against the endpoint."""
    return event_name == TEST_EVENT_NAME or redeliveries > 0
