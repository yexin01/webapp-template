"""The most a request's body may be (SEC-09). A server takes a body of any size unless something bounds it, and a
field's own bound is checked only after the whole body is in memory.

The file imports starlette alone, so that another app can take it, with ``tests/unit/test_body_size_limit.py``."""

from __future__ import annotations

from collections.abc import Callable

from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class PayloadTooLargeError(HTTPException):
    """Raised while the body is being read.

    An ``HTTPException``, so FastAPI's body parsing re-raises it as is instead
    of turning it into a generic ``400``.
    """

    def __init__(self) -> None:
        super().__init__(status_code=413)


def plain_answer() -> Response:
    """The 413 as a problem (RFC 9457) with no request ID. The template passes its own answer, which has one."""
    body = {
        "type": "about:blank",
        "title": "Content Too Large",
        "status": 413,
        "code": "PAYLOAD_TOO_LARGE",
        "detail": "The request body is too large.",
        "request_id": None,
    }
    return JSONResponse(body, status_code=413, media_type="application/problem+json")


class BodySizeLimitMiddleware:
    """Rejects bodies above ``max_bytes`` using Content-Length and a streaming count.

    A declared length over the limit is answered here with ``too_large()``, before the app is called. A count that
    passes the limit raises ``PayloadTooLargeError`` into the app, whose handler answers: the template's answers the
    same as ``too_large``. Put CORS around this middleware, so that either way the answer carries its headers."""

    def __init__(
        self,
        app: ASGIApp,
        max_bytes: int,
        too_large: Callable[[], Response] = plain_answer,
        # pack:files:start
        uploads: dict[str, int] | None = None,  # paths whose PUT may take more, and how much
        # pack:files:end
    ) -> None:
        self.app = app
        self.max_bytes = max_bytes
        self.too_large = too_large
        self.uploads = dict(uploads or {})  # pack:files

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        max_bytes = self.max_bytes  # the limit of this request's body
        # pack:files:start
        if scope["method"] == "PUT":  # exactly the upload route's path: every other request keeps the small limit
            max_bytes = max(max_bytes, self.uploads.get(scope["path"], 0))
        # pack:files:end

        declared = dict(scope.get("headers") or []).get(b"content-length")
        if declared is not None:
            try:
                too_large = int(declared) > max_bytes
            except ValueError:
                too_large = True
            if too_large:
                await self.too_large()(scope, receive, send)
                return

        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > max_bytes:
                    raise PayloadTooLargeError()
            return message

        await self.app(scope, limited_receive, send)
