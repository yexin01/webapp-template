"""The rules of outgoing webhooks that need no database and no network (HOOK-03, HOOK-05, HOOK-06).

The signing test uses the vector the Standard Webhooks project publishes with its Go library
(``libraries/go/webhook_test.go``, ``TestWebhookSign``, at
https://github.com/standard-webhooks/standard-webhooks, read 2026-12-22). Its key is public and signs nothing of
ours. It is written here as the base64 it is, without the ``whsec_`` prefix that the secret scan rightly treats as a
real secret wherever it finds one written down.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from app.kernel.errors import InvalidRequestError
from app.modules.outgoing_webhooks import domain

_VECTOR = base64.b64decode("MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw")
ENDPOINT = UUID("7d0b0f2e-6b7a-4a53-9a3b-0d5c9d5f1b11")
NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)


def test_the_specifications_test_vector() -> None:
    signed = domain.signature(_VECTOR, "msg_p5jXN8AQM9LWM0D4loKWxJek", 1614265330, '{"test": 2432232314}')

    assert signed == "v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE="


def test_a_request_carries_the_three_headers_of_the_specification_signed_over_id_time_and_body() -> None:
    headers = domain.signed_headers([_VECTOR], "msg_abc", NOW, '{"type":"é"}')

    timestamp = str(int(NOW.timestamp()))
    expected = hmac.new(_VECTOR, f'msg_abc.{timestamp}.{{"type":"é"}}'.encode(), hashlib.sha256).digest()
    assert headers == {
        "webhook-id": "msg_abc",
        "webhook-timestamp": timestamp,
        "webhook-signature": "v1," + base64.b64encode(expected).decode(),
    }


def test_two_keys_sign_one_request_side_by_side() -> None:
    headers = domain.signed_headers([_VECTOR, b"other-key"], "msg_abc", NOW, "{}")

    first, second = headers["webhook-signature"].split(" ")
    assert first == domain.signature(_VECTOR, "msg_abc", int(NOW.timestamp()), "{}")
    assert second == domain.signature(b"other-key", "msg_abc", int(NOW.timestamp()), "{}")


def test_the_id_of_a_delivery_has_no_dot_which_separates_what_is_signed() -> None:
    assert domain.webhook_id(ENDPOINT) == "msg_7d0b0f2e6b7a4a539a3b0d5c9d5f1b11"


def test_a_secret_is_derived_from_the_key_the_endpoint_and_the_version_and_is_never_stored() -> None:
    secret = domain.endpoint_secret(b"signing-key", ENDPOINT, 1)

    assert secret.startswith("whsec_")
    assert len(domain.secret_key(secret)) == 32  # within the 24 to 64 bytes the specification asks for
    assert domain.endpoint_secret(b"signing-key", ENDPOINT, 1) == secret
    others = [
        domain.endpoint_secret(b"another-key", ENDPOINT, 1),
        domain.endpoint_secret(b"signing-key", uuid4(), 1),
        domain.endpoint_secret(b"signing-key", ENDPOINT, 2),
    ]
    assert len({secret, *others}) == 4


@pytest.mark.parametrize(
    ("version", "until", "signing"),
    [
        (1, None, (1,)),
        (2, NOW + timedelta(seconds=1), (2, 1)),
        (2, NOW, (2,)),
        (3, NOW - timedelta(hours=1), (3,)),
    ],
)
def test_the_previous_secret_signs_too_until_its_time_is_over(
    version: int, until: datetime | None, signing: tuple[int, ...]
) -> None:
    assert domain.signing_versions(version, until, NOW) == signing


def test_a_rotation_keeps_the_previous_secret_for_24_hours() -> None:
    assert timedelta(hours=24) == domain.ROTATION_OVERLAP


@pytest.mark.parametrize(
    ("failures", "since", "off"),
    [
        (19, NOW - timedelta(days=30), False),
        (20, NOW - timedelta(hours=23, minutes=59), False),
        (20, NOW - timedelta(days=1), True),
        (500, NOW - timedelta(days=2), True),
    ],
)
def test_an_endpoint_is_turned_off_after_20_failed_deliveries_over_at_least_a_day(
    failures: int, since: datetime, off: bool
) -> None:
    assert domain.turns_off(failures, since, NOW) is off


@pytest.mark.parametrize(
    ("status", "failure"),
    [
        (200, None),
        (204, None),
        (299, None),
        (301, domain.Failure.REDIRECT),
        (307, domain.Failure.REDIRECT),
        (100, domain.Failure.STATUS),
        (400, domain.Failure.STATUS),
        (410, domain.Failure.GONE),
        (429, domain.Failure.STATUS),
        (500, domain.Failure.STATUS),
    ],
)
def test_what_an_answer_means(status: int, failure: domain.Failure | None) -> None:
    assert domain.failure_of(status) == failure


@pytest.mark.parametrize(
    ("given", "kept"),
    [
        ("https://example.com/hooks", "https://example.com/hooks"),
        ("  HTTPS://Example.COM:443/a/../hooks?x=1#part ", "https://example.com/hooks?x=1"),
        ("https://bücher.example/", "https://xn--bcher-kva.example/"),
    ],
)
def test_an_address_is_kept_in_its_one_form_without_its_fragment(given: str, kept: str) -> None:
    assert domain.endpoint_url(given) == kept


@pytest.mark.parametrize(
    "given",
    [
        "http://example.com/hooks",
        "ftp://example.com/",
        "example.com/hooks",
        "https://user:pw@example.com/",
        "https://exa mple.com/",
        "https://127.1/",
        "",
    ],
)
def test_an_address_that_is_not_an_https_address_is_refused(given: str) -> None:
    with pytest.raises(InvalidRequestError, match="https://"):
        domain.endpoint_url(given)


OFFERED = ("project.created", "thing.made")


def test_the_events_of_an_endpoint_are_those_offered_each_once() -> None:
    assert domain.chosen_events(["thing.made", "project.created", "thing.made"], OFFERED) == OFFERED


@pytest.mark.parametrize("names", [[], ["nothing.here"], ["project.created", "endpoint.test"]])
def test_an_endpoint_subscribes_to_at_least_one_offered_event_and_no_other(names: list[str]) -> None:
    with pytest.raises(InvalidRequestError, match="event"):
        domain.chosen_events(names, OFFERED)


def test_the_body_names_the_event_when_it_happened_and_its_data() -> None:
    happened = datetime(2026, 6, 1, 14, 0, 5, 1000, tzinfo=timezone(timedelta(hours=2)))

    body = domain.message_body("project.created", happened, {"project_id": "abc", "note": "né"})

    assert json.loads(body) == {
        "type": "project.created",
        "timestamp": "2026-06-01T12:00:05.001000Z",
        "data": {"project_id": "abc", "note": "né"},
    }
    assert " " not in body  # compact: the bytes signed are the bytes sent
    assert "né" in body


@pytest.mark.parametrize(
    ("event_name", "redeliveries", "manual"),
    [("project.created", 0, False), ("project.created", 1, True), ("endpoint.test", 0, True)],
)
def test_what_a_person_sends_by_hand_is_a_test_or_a_redelivery(
    event_name: str, redeliveries: int, manual: bool
) -> None:
    assert domain.sent_by_hand(event_name, redeliveries) is manual


def test_only_an_administrator_manages_webhooks_in_an_organization() -> None:
    from app.kernel.tenancy import Role

    assert domain.WEBHOOK_MANAGE.name == "webhook:manage"
    assert domain.WEBHOOK_MANAGE.personal
    assert domain.WEBHOOK_MANAGE.org_roles == frozenset({Role.ADMIN})


@pytest.mark.parametrize(
    ("status", "took", "rest"),
    [
        (200, 0.2, None),
        (500, 1.0, None),  # a second is not slow
        (200, 1.5, timedelta(seconds=4.5)),
        (503, 4.0, timedelta(seconds=12)),  # whatever it said
        (200, 10.4, timedelta(seconds=30)),  # no longer than the longest an attempt may take, three times
        (None, 0.0, timedelta(minutes=5)),  # no answer: however soon that was known
        (None, 10.0, timedelta(minutes=5)),
        (429, 0.1, timedelta(seconds=30)),  # asked to send less, however soon it said so
        (502, 0.1, timedelta(seconds=30)),
        (504, 9.0, timedelta(seconds=30)),
        (503, 0.1, None),  # the specification names it only for Retry-After, which is not read
    ],
)
def test_how_long_an_endpoint_is_left_alone(status: int | None, took: float, rest: timedelta | None) -> None:
    assert domain.rest_after(status, took) == rest
