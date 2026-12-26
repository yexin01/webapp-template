"""A tool server on this machine that speaks the Model Context Protocol, for the tests of ``app.modules.connectors``.

It is a responder for ``tests.public_web.web_server``: ``with web_server(Speaks(...)) as site``. It speaks revision
2026-07-28, or one of the older revisions with their handshake, and answers in JSON or as a stream of events. What a
well-behaved server does not do is said by ``instead``. Nothing leaves the machine.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Any

from tests.public_web import Reply, Seen, Site, reply

REVISION = "2026-07-28"
OLDER = "2025-11-25"


def declaration(name: str, *, read_only: object = True, **fields: Any) -> dict[str, Any]:
    """A tool as a server declares it. ``read_only`` is the value of ``readOnlyHint``; None leaves it out."""
    declared: dict[str, Any] = {
        "name": name,
        "description": f"What {name} does.",
        "inputSchema": {"type": "object", "properties": {"words": {"type": "string"}}},
    }
    if read_only is not None:
        declared["annotations"] = {"readOnlyHint": read_only}
    declared.update(fields)
    return declared


def said(text: str, **fields: Any) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], **fields}


def address(site: Site, host: str = "127.0.0.1", scheme: str = "http") -> str:
    return f"{scheme}://{host}:{site.port}/mcp"


class Speaks:
    def __init__(
        self,
        *tools: Mapping[str, Any],
        revision: str = REVISION,
        stream: bool = False,
        session: str | None = None,
        token: str | None = None,
        page: int = 100,
    ) -> None:
        self.tools = list(tools)
        self.results: dict[str, Any] = {}  # by tool name
        self.revision = revision
        self.stream = stream
        self.session = session
        self.token = token
        self.page = page
        self.messages: list[tuple[Seen, Any]] = []
        self.instead: Callable[[Seen, Any], Reply | None] = lambda _seen, _message: None

    def methods(self) -> list[str]:
        """What was asked, in order: each request's method, and ``DELETE`` for the end of a session."""
        return [seen.method if message is None else message["method"] for seen, message in self.messages]

    def calls(self) -> list[tuple[str, dict[str, Any]]]:
        return [
            (message["params"]["name"], message["params"]["arguments"])
            for _seen, message in self.messages
            if message is not None and message["method"] == "tools/call"
        ]

    def __call__(self, seen: Seen) -> Reply:
        message = json.loads(seen.body) if seen.body else None
        self.messages.append((seen, message))
        if (other := self.instead(seen, message)) is not None:
            return other
        if self.token is not None and seen.headers.get("authorization") != f"Bearer {self.token}":
            return reply(401, b"", content_type=None, headers=[("WWW-Authenticate", 'Bearer resource="x"')])
        if seen.method == "DELETE":
            return reply(200, b"", content_type=None)
        assert seen.method == "POST", seen.method
        return self._current(seen, message) if self.revision == REVISION else self._older(seen, message)

    def _current(self, seen: Seen, message: Any) -> Reply:
        params, method = message["params"], message["method"]
        meta = params.get("_meta", {})
        if (
            seen.headers.get("mcp-protocol-version") != REVISION
            or seen.headers.get("mcp-method") != method
            or meta.get("io.modelcontextprotocol/protocolVersion") != REVISION
            or "io.modelcontextprotocol/clientCapabilities" not in meta
        ):
            return self.error(message, -32020, "Header mismatch", status=400)
        if method not in ("tools/list", "tools/call"):
            return self.error(message, -32601, "Method not found", status=404)
        return self.result(message, {"resultType": "complete", **self._does(method, params)})

    def _older(self, seen: Seen, message: Any) -> Reply:
        method = message["method"]
        if method == "initialize":
            assert seen.headers.get("mcp-protocol-version") is None
            result = {
                "protocolVersion": self.revision,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "older", "version": "1"},
            }
            session = [("Mcp-Session-Id", self.session)] if self.session else []
            return self.result(message, result, headers=session)
        initialized = [each for each in self.messages if each[1] is not None and each[1]["method"] == "initialize"]
        if not initialized or (self.session and seen.headers.get("mcp-session-id") != self.session):
            refusal = {"code": -32000, "message": "Bad Request: Server not initialized"}
            body = json.dumps({"jsonrpc": "2.0", "id": None, "error": refusal}).encode()
            return reply(400, body, content_type="application/json")
        assert seen.headers.get("mcp-protocol-version") == self.revision
        if method == "notifications/initialized":
            assert "id" not in message
            return reply(202, b"", content_type=None)
        return self.result(message, self._does(method, message["params"]))

    def _does(self, method: str, params: Mapping[str, Any]) -> dict[str, Any]:
        if method == "tools/call":
            return dict(self.results.get(params["name"], said(f"{params['name']} answered")))
        start = int(params.get("cursor") or 0)
        page: dict[str, Any] = {"tools": self.tools[start : start + self.page]}
        if start + self.page < len(self.tools):
            page["nextCursor"] = str(start + self.page)
        return page

    def result(self, message: Any, result: Any, *, headers: list[tuple[str, str]] | None = None) -> bytes:
        return self.answered({"jsonrpc": "2.0", "id": message["id"], "result": result}, headers=headers)

    def error(self, message: Any, code: int, text: str, *, status: int = 200, data: Any = None) -> bytes:
        error: dict[str, Any] = {"code": code, "message": text}
        if data is not None:
            error["data"] = data
        return self.answered({"jsonrpc": "2.0", "id": message.get("id"), "error": error}, status=status)

    def answered(self, response: Any, *, status: int = 200, headers: list[tuple[str, str]] | None = None) -> bytes:
        body = json.dumps(response).encode()
        if not self.stream or status != 200:
            return reply(status, body, content_type="application/json", headers=headers or ())
        notice = {"jsonrpc": "2.0", "method": "notifications/progress", "params": {"progress": 1}}
        events = b": keep-alive\r\n\r\nevent: message\r\ndata: " + json.dumps(notice).encode() + b"\r\n\r\n"
        events += b"event: message\ndata: " + body + b"\n\n"
        return reply(status, events, content_type="text/event-stream", headers=headers or ())
