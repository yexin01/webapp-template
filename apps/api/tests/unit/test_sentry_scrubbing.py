"""OBS-02, OBS-05: what Sentry is sent is scrubbed, carries the request ID, and collects no personal data.

The redaction itself, which the log formatter uses too, is tested in test_adapters.py.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import sentry_sdk
from sentry_sdk.data_collection import _resolve_data_collection
from sentry_sdk.envelope import Envelope
from sentry_sdk.integrations.logging import LoggingIntegration
from sentry_sdk.transport import Transport

from app.kernel.infrastructure.redaction import REDACTED
from app.kernel.infrastructure.sentry import scrub_breadcrumb, scrub_event, sentry_options
from app.kernel.request_context import request_id_var
from tests.conftest import make_settings


class _EventCapture(Transport):
    def __init__(self) -> None:
        super().__init__()
        self.events: list[dict[str, Any]] = []

    def capture_envelope(self, envelope: Envelope) -> None:
        self.events += [item.payload.json for item in envelope.items if item.type == "event"]


CANARIES = [
    "sk_" + "live_CANARY1234567890",
    "sk_test_CANARY1234567890",
    "whsec_CANARY1234567890",
    "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJjYW5hcnkifQ.c2lnbmF0dXJlY2FuYXJ5",
    "canary.person@example.com",
]


def test_sentry_event_scrubbed() -> None:
    sentry_event: dict[str, Any] = {
        "request": {
            "headers": {
                "Authorization": f"Bearer {CANARIES[3]}",
                "Stripe-Signature": "t=1,v1=x",  # pack:stripe
                "Accept": "x",
            },
            "cookies": {"__session": CANARIES[3]},
            "data": {"email": CANARIES[4]},
            "query_string": f"token={CANARIES[0]}",
        },
        "user": {"email": CANARIES[4]},
        "exception": {
            "values": [
                {
                    "value": f"failed for {CANARIES[4]} with {CANARIES[1]}",
                    "stacktrace": {"frames": [{"vars": {"key": CANARIES[2]}}]},
                }
            ]
        },
        "extra": {"api_key": CANARIES[0]},
        # From a log record: the template, the text with its arguments filled in, and the arguments.
        "logentry": {
            "message": f"upload failed for %s ({CANARIES[2]})",
            "formatted": f"upload failed for {CANARIES[4]} ({CANARIES[2]})",
            "params": [CANARIES[4]],
        },
    }
    scrubbed = json.dumps(scrub_event(sentry_event, None))
    for canary in CANARIES:
        assert canary not in scrubbed


def test_an_address_in_a_message_keeps_no_query_string_and_no_provider_id() -> None:
    """OBS-02, OBS-04: an HTTP client's exception quotes the whole URL it failed on, whose query holds what a user typed
    (a search) and whose path may hold a provider's ID."""
    url = "https://api.example.com/v1/users/user_2abcdefghij123/search?q=CANARY+CONDITION#CANARYFRAGMENT"
    message = f"Client error '429 Too Many Requests' for url '{url}'"
    cleaned = "https://api.example.com/v1/users/{id}/search'"
    event = scrub_event(
        {
            "exception": {"values": [{"type": "HTTPStatusError", "value": message}]},
            "message": message,
            "logentry": {"message": "%s", "formatted": message},
            "extra": {"last_url": url},
        },
        None,
    )
    crumb = scrub_breadcrumb({"message": message}, None)
    sent = json.dumps([event, crumb])
    assert "CANARY" not in sent
    assert "user_2abc" not in sent
    assert event["exception"]["values"][0]["value"] == f"Client error '429 Too Many Requests' for url '{cleaned}"
    assert event["message"] == event["logentry"]["formatted"] == crumb["message"]
    assert event["extra"] == {"last_url": "https://api.example.com/v1/users/{id}/search"}


def test_logged_error_reaches_sentry_scrubbed() -> None:
    """OBS-02: an ERROR log becomes an event whose filled-in message carries the log's arguments."""
    transport = _EventCapture()
    options = sentry_options(
        make_settings(error_reporting_mode="sandbox", sentry_dsn="https://public@o0.ingest.example/0")
    )
    # Only the logging integration, so no other library stays patched for the rest of the run.
    sentry_sdk.init(**options, transport=transport, default_integrations=False, integrations=[LoggingIntegration()])
    try:
        logging.getLogger("tests.library").error("upload failed for %s with key %s", CANARIES[4], CANARIES[0])
        sentry_sdk.flush(timeout=2)
    finally:
        sentry_sdk.get_client().close()
        sentry_sdk.get_global_scope().set_client(None)
    [event] = transport.events
    assert event["logentry"] == {
        "message": "upload failed for %s with key %s",
        "formatted": f"upload failed for {REDACTED} with key {REDACTED}",
    }
    assert not [canary for canary in CANARIES if canary in json.dumps(event)]


def test_sentry_event_carries_the_request_id() -> None:
    """OBS-05: an operator can go from a response's X-Request-ID to the error event."""
    token = request_id_var.set("req-1234567890")
    try:
        event = scrub_event({"tags": {"handler": "x"}}, None)
    finally:
        request_id_var.reset(token)
    assert event["tags"] == {"handler": "x", "request_id": "req-1234567890"}


def test_every_kind_of_data_the_sdk_can_collect_is_off() -> None:
    """Held whole, as the SDK resolves it: a release that adds a kind of data, collected unless the options say
    otherwise, fails here. Source lines of the application's own code are the one thing sent (``frame_context_lines``).
    """
    settings = make_settings(error_reporting_mode="sandbox", sentry_dsn="https://public@o0.ingest.example/0")
    off = {"mode": "off"}
    assert _resolve_data_collection(sentry_options(settings)) == {
        "provided_by_user": True,
        "user_info": False,
        "cookies": off,
        "http_headers": {"request": off},
        "http_bodies": [],
        "url_query_params": off,
        "graphql": {"document": False, "variables": False},
        "gen_ai": {"inputs": False, "outputs": False},
        "database_query_data": False,
        "queues": False,
        "stack_frame_variables": False,
        "frame_context_lines": 5,
    }


def test_sentry_collects_no_personal_or_request_data() -> None:
    settings = make_settings(error_reporting_mode="sandbox", sentry_dsn="https://public@o0.ingest.example/0")
    options = sentry_options(settings)
    collection = options["data_collection"]
    assert collection["user_info"] is False
    assert collection["http_bodies"] == []
    for key in ("cookies", "url_query_params"):
        assert collection[key] == {"mode": "off"}
    assert collection["http_headers"] == {"request": {"mode": "off"}}
    assert collection["stack_frame_variables"] is False
    # before_send is scrub_event behind the log-event throttle (OBS-07), which each client gets afresh.
    scrubbed = options["before_send"]({"user": {"id": "user_1"}, "extra": {"api_key": CANARIES[0]}}, {})
    assert scrubbed == {"extra": {"api_key": REDACTED}}
    assert options["before_send"] is not sentry_options(settings)["before_send"]
    assert options["before_breadcrumb"] is scrub_breadcrumb
