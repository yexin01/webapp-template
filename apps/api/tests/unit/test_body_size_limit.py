"""The request body limit at the ASGI level (``BodySizeLimitMiddleware``, SEC-09 in the spec).

It has two arms: a body that declares a length over the limit is refused by the middleware itself, before the app is
called or any of the body is read; a body that declares none is counted as it arrives, and the count stops it from
inside the app. The route-level tests (``tests/integration/test_transport_security.py``) cannot tell the arms apart,
since the count also refuses a body that declared its length: these tests pin each arm on its own, at its boundary.

Evidence: mocked (an ASGI app of the test's own; no server, no database).
"""

from __future__ import annotations

import json
from typing import Any

import anyio
import pytest

from app.kernel.http.middleware import BodySizeLimitMiddleware
from app.kernel.http.problem import PayloadTooLargeError

LIMIT = 2048


class Exchange:
    """One request through the middleware: what the wrapped app saw and what was sent back."""

    def __init__(self) -> None:
        self.app_called = False
        self.receive_calls = 0
        self.status: int | None = None
        self.headers: dict[bytes, bytes] = {}
        self.body = b""

    async def app(self, _scope: Any, receive: Any, send: Any) -> None:
        self.app_called = True
        while (await receive()).get("more_body"):
            pass
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"read"})

    def run(self, declared: bytes | None, *pieces: bytes) -> Exchange:
        """Sends the body in ``pieces``, one ``http.request`` message each, the last without ``more_body``."""
        pending = list(pieces)

        async def receive() -> dict[str, Any]:
            self.receive_calls += 1
            body = pending.pop(0)
            return {"type": "http.request", "body": body, "more_body": bool(pending)}

        async def send(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                self.status = message["status"]
                self.headers = dict(message.get("headers", []))
            else:
                self.body += message.get("body", b"")

        headers = [(b"content-type", b"application/json")]
        if declared is not None:
            headers.append((b"content-length", declared))
        scope = {"type": "http", "method": "POST", "path": "/api/v1/projects", "headers": headers}
        anyio.run(BodySizeLimitMiddleware(self.app, max_bytes=LIMIT), scope, receive, send)
        return self


@pytest.mark.parametrize(
    "declared",
    [
        pytest.param(str(LIMIT + 1).encode(), id="one byte over"),
        pytest.param(str(10**12).encode(), id="far over"),
        pytest.param(b"12x", id="not a number"),
    ],
)
def test_a_declared_length_over_the_limit_is_refused_before_the_app_or_the_body_is_reached(declared: bytes) -> None:
    exchange = Exchange().run(declared, b"x" * (LIMIT + 1))
    assert exchange.status == 413
    assert (exchange.app_called, exchange.receive_calls) == (False, 0)
    # The problem the app's handler sends for the other arm (tests/unit/test_app_factory.py compares the two).
    assert exchange.headers[b"content-type"] == b"application/problem+json"
    assert exchange.headers[b"content-length"] == str(len(exchange.body)).encode()
    assert json.loads(exchange.body) == {
        "type": "about:blank",
        "title": "Content Too Large",
        "status": 413,
        "code": "PAYLOAD_TOO_LARGE",
        "detail": "The request body is too large.",
        "request_id": None,  # the request context middleware sets it; these tests run the limit alone
    }


def test_a_declared_length_at_the_limit_reaches_the_app() -> None:
    exchange = Exchange().run(str(LIMIT).encode(), b"x" * LIMIT)
    assert (exchange.status, exchange.body) == (200, b"read")
    assert (exchange.app_called, exchange.receive_calls) == (True, 1)


# The second arm: a body that declares no length (chunked) is counted across its pieces as the app reads them.
IN_ONE_PIECE, IN_TWO_PIECES = "in one piece", "in two pieces"


@pytest.mark.parametrize(
    "pieces",
    [pytest.param([b"x" * LIMIT], id=IN_ONE_PIECE), pytest.param([b"x" * (LIMIT - 1), b"x"], id=IN_TWO_PIECES)],
)
def test_a_body_without_a_length_reaches_the_app_up_to_the_limit(pieces: list[bytes]) -> None:
    exchange = Exchange().run(None, *pieces)
    assert (exchange.status, exchange.body) == (200, b"read")
    assert (exchange.app_called, exchange.receive_calls) == (True, len(pieces))


@pytest.mark.parametrize(
    "pieces",
    [pytest.param([b"x" * (LIMIT + 1)], id=IN_ONE_PIECE), pytest.param([b"x" * LIMIT, b"x"], id=IN_TWO_PIECES)],
)
def test_a_body_without_a_length_is_refused_by_the_count_one_byte_past_the_limit(pieces: list[bytes]) -> None:
    """The count raises into the app, whose handler answers the 413 (``tests/unit/test_app_factory.py``): here, with no
    handler, the error leaves the app before it answers anything."""
    exchange = Exchange()
    with pytest.raises(PayloadTooLargeError):
        exchange.run(None, *pieces)
    assert (exchange.app_called, exchange.receive_calls, exchange.status) == (True, len(pieces), None)
