"""Wiring for outgoing webhooks: built from the events that the other modules offer, after them."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.kernel.http.auth import AuthDeps
from app.kernel.infrastructure.config import CoreSettings, Mode
from app.kernel.infrastructure.public_http import PublicHttp
from app.kernel.jobs import TIME_BUDGET_SECONDS, Job
from app.kernel.public_events import PublicEvent, validate_public_events
from app.kernel.wiring import Contribution, Kernel, Subscription, pick
from app.modules.identity.api import UserDeleted
from app.modules.outgoing_webhooks.adapters import PgWebhookRepository, PublicHttpSender
from app.modules.outgoing_webhooks.domain import DELIVERY_TIMEOUT_SECONDS, MOCK_SIGNING_KEY, DeliveryDue, Sending
from app.modules.outgoing_webhooks.routes import build_router
from app.modules.outgoing_webhooks.service import WebhookService
from app.modules.outgoing_webhooks.settings import OutgoingWebhooksSettings
from app.modules.outgoing_webhooks.tools import build_model_tools  # pack:assistant

# What an endpoint sees as the caller; PublicHttp sends it with every request.
USER_AGENT = "OutgoingWebhooks/1.0"
_SENDING = {Mode.DISABLED: Sending.OFF, Mode.MOCK: Sending.MOCK, Mode.SANDBOX: Sending.ON, Mode.LIVE: Sending.ON}


@dataclass
class OutgoingWebhooksModule:
    service: WebhookService
    contribution: Contribution


def build_outgoing_webhooks(
    settings: OutgoingWebhooksSettings,
    core: CoreSettings,
    kernel: Kernel,
    auth: AuthDeps,
    events: Sequence[PublicEvent[Any]],
    overrides: Mapping[str, Any],
) -> OutgoingWebhooksModule:
    """``events`` is what every module offers (HOOK-02): a mistake in one stops startup, and no endpoint."""
    validate_public_events(events)
    # One object decides what an address may be, when it is saved and at every attempt. Tests replace it with one that
    # knows their receiver on the loopback address.
    http: PublicHttp = pick(overrides, "outgoing_webhook_http", lambda: PublicHttp(USER_AGENT))
    key = settings.outgoing_webhooks_signing_key
    service = WebhookService(
        kernel.transactions(PgWebhookRepository),
        kernel.clock,
        PublicHttpSender(http, deadline_seconds=DELIVERY_TIMEOUT_SECONDS),
        http.normalize_url,
        kernel.rate_limiter,
        events=events,
        signing_key=MOCK_SIGNING_KEY if key is None else key.get_secret_value().encode(),
        sending=_SENDING[settings.outgoing_webhooks_mode],
        max_attempts=core.outbox_max_attempts,
    )
    sources = dict.fromkeys(event.event for event in events)  # in the order of the events, each class once
    contribution = Contribution(
        routers=[
            build_router(
                service, auth, kernel.request_transaction, kernel.limit_writes(auth), kernel.idempotent_creates
            )
        ],
        subscriptions=[
            *(Subscription(source, "outgoing_webhooks.fan_out", service.fan_out) for source in sources),
            # It waits for a customer's server: these events run on the places slow events have, and hold up no other.
            Subscription(DeliveryDue, "outgoing_webhooks.deliver", service.deliver, slow=True),
            Subscription(UserDeleted, "outgoing_webhooks.forget_user", service.forget_user),
        ],
        jobs=[
            Job(
                "prune-webhook-deliveries",
                "Delete outgoing webhook deliveries older than 30 days.",
                "30 5 * * *",
                lambda: {"deliveries": service.prune(TIME_BUDGET_SECONDS / 2)},
            )
        ],
        model_tools=build_model_tools(service),  # pack:assistant
    )
    return OutgoingWebhooksModule(service, contribution)
