"""What the assistant may read of outgoing webhooks, for the user it answers (design R6, T-29).

Only the host of an address is given to the model: the path and the query of a webhook address often hold a token.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel

from app.kernel.http.schemas import StrictInput
from app.kernel.model_tools import ModelTool
from app.kernel.tenancy import TenantContext
from app.modules.outgoing_webhooks.domain import WEBHOOK_MANAGE, Sending
from app.modules.outgoing_webhooks.service import WebhookService


class WebhookEndpointArguments(StrictInput):
    pass


class WebhookEndpointSummary(BaseModel):
    host: str
    events: list[str]
    enabled: bool
    # Why it is off: "owner", "gone" or "failing".
    disabled_reason: str | None


class WebhookEndpointSummaries(BaseModel):
    # False while this server sends nothing, whatever an endpoint says (OUTGOING_WEBHOOKS_MODE=disabled or mock).
    deliveries_are_sent: bool
    endpoints: list[WebhookEndpointSummary]


def build_model_tools(webhooks: WebhookService) -> list[ModelTool]:
    def list_endpoints(ctx: TenantContext, _args: Any) -> WebhookEndpointSummaries:
        return WebhookEndpointSummaries(
            deliveries_are_sent=webhooks.sending is Sending.ON,
            endpoints=[
                WebhookEndpointSummary(
                    host=urlsplit(endpoint.url).hostname or "",
                    events=list(endpoint.events),
                    enabled=endpoint.enabled,
                    disabled_reason=None if endpoint.disabled_reason is None else endpoint.disabled_reason.value,
                )
                for endpoint in webhooks.endpoints(ctx)
            ],
        )

    return [
        ModelTool(
            name="list_webhook_endpoints",
            label="Look at webhook endpoints",
            description=(
                "The addresses (host only) that receive this workspace's events as outgoing webhooks, the events each "
                "subscribes to, and whether it is on, with why not. While deliveries_are_sent is false this server "
                "sends nothing at all, whatever an endpoint says. Use it to say what is sent where."
            ),
            input=WebhookEndpointArguments,
            requirement=WEBHOOK_MANAGE,
            run=list_endpoints,
            untrusted=True,
        )
    ]
