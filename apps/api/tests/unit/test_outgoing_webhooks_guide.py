"""The receiver written in docs/features/outgoing-webhooks.md, run against the product's signer (HOOK-03).

Readers of the guide copy it, so it is tested as it is written there. The TypeScript one is run by
apps/web/src/features/outgoing-webhooks/guide.test.ts with the same request, which this file shows to be signed as the
product signs it.
"""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from app.modules.outgoing_webhooks import domain

GUIDE = Path(__file__).parents[4] / "docs/features/outgoing-webhooks.md"
REQUEST = json.loads((Path(__file__).parent / "outgoing_webhooks_signed_request.json").read_text("utf-8"))
KEY = REQUEST["key"].encode()
SECRET = "whsec_" + base64.b64encode(KEY).decode()
BODY = REQUEST["body"].encode()
SIGNED_AT = int(REQUEST["headers"]["webhook-timestamp"])


@pytest.fixture(scope="module")
def verify() -> Callable[..., Any]:
    found = re.search(r"<!-- receiver: python -->\n```python\n(.*?)```", GUIDE.read_text("utf-8"), re.DOTALL)
    assert found, "the guide no longer marks its Python receiver"
    namespace: dict[str, Any] = {}
    exec(compile(found[1], str(GUIDE), "exec"), namespace)  # noqa: S102 - the guide's own code
    return namespace["verify"]


def test_the_request_of_these_tests_is_signed_as_the_product_signs_it() -> None:
    headers = REQUEST["headers"]
    now = datetime.fromtimestamp(SIGNED_AT, UTC)

    assert domain.signed_headers([KEY], headers["webhook-id"], now, REQUEST["body"]) == headers


def test_the_guides_receiver_takes_the_request_and_gives_the_event(verify: Callable[..., Any]) -> None:
    assert verify(REQUEST["headers"], BODY, SECRET, SIGNED_AT + 60) == json.loads(REQUEST["body"])


def test_it_takes_either_secret_while_a_rotation_signs_with_both(verify: Callable[..., Any]) -> None:
    signing_key, endpoint = b"k" * 32, UUID("7d0b0f2e-6b7a-4a53-9a3b-0d5c9d5f1b11")
    new, old = (domain.endpoint_secret(signing_key, endpoint, version) for version in (2, 1))
    now = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    keys = [domain.secret_key(new), domain.secret_key(old)]
    headers = domain.signed_headers(keys, "msg_1", now, "{}")

    for secret in (new, old):
        assert verify(headers, b"{}", secret, now=now.timestamp()) == {}


@pytest.mark.parametrize(
    ("changed", "body", "secret", "seconds_later", "says"),
    [
        pytest.param({}, BODY + b" ", SECRET, 0, "signature", id="another body"),
        pytest.param({}, BODY, "whsec_" + base64.b64encode(b"x" * 32).decode(), 0, "signature", id="another secret"),
        pytest.param({"webhook-id": "msg_2"}, BODY, SECRET, 0, "signature", id="another id"),
        pytest.param({"webhook-signature": "v1,é"}, BODY, SECRET, 0, "signature", id="not base64"),
        pytest.param({}, BODY, SECRET, 301, "long ago", id="too old"),
        pytest.param({}, BODY, SECRET, -301, "long ago", id="from the future"),
        pytest.param({"webhook-timestamp": "soon"}, BODY, SECRET, 0, "not a signed request", id="no time"),
        pytest.param({"webhook-signature": ""}, BODY, SECRET, 0, "not a signed request", id="no signature"),
        pytest.param({"webhook-id": ""}, BODY, SECRET, 0, "not a signed request", id="no id"),
    ],
)
def test_it_refuses_what_was_not_signed_for_it_or_is_old(
    verify: Callable[..., Any], changed: dict[str, str], body: bytes, secret: str, seconds_later: int, says: str
) -> None:
    with pytest.raises(ValueError, match=says):
        verify({**REQUEST["headers"], **changed}, body, secret, SIGNED_AT + seconds_later)


def test_a_time_past_any_clock_is_refused_as_an_old_one_is(verify: Callable[..., Any]) -> None:
    """With the clock of a real receiver, which gives a float: a number too large to convert to one is still a number
    that no header may make the receiver fail on."""
    with pytest.raises(ValueError, match="long ago"):
        verify({**REQUEST["headers"], "webhook-timestamp": "9" * 400}, BODY, SECRET)
