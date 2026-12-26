"""Another system's server: the Model Context Protocol over its Streamable HTTP transport (CONN-05).

Written from the protocol's specification, revision 2026-07-28, read on 2026-12-26 (the repository
``modelcontextprotocol/modelcontextprotocol``): every request stands for itself and says its revision, and the
answer is JSON or a stream of events. A server that refuses the first such request as one of the older revisions
does is spoken to with their handshake instead (2025-11-25 and 2025-06-18: ``initialize``, then the requests, in
the session the server may give, which is ended with the operation). Nothing is kept from one operation to the next.

Left out, on purpose: no stream is opened to listen on, none is resumed, a request a server sends on a stream is not
answered (no capability is declared), no authorization flow is followed (a fixed token or none), no redirect is
followed, and an answer that asks for input is a failure.

One deadline for the whole operation: looking the host up, and every read and write of its connection, get only the
time left. No answer is read past its bound. The address is held to the one rule for where a key and a caller's words
may be sent (``kernel.infrastructure.provider_address``), and no proxy of the environment is asked to carry a call.
Nothing here logs anything: an address, a token, an argument and a result are all somebody's.

This is not ``kernel.infrastructure.provider_http``'s way of reading, which reads an ``httpx`` answer and checks the
deadline between its pieces: here a single read cannot outlast the deadline either (``public_http.BoundedStream``),
since a run of the assistant waits for the answer.
"""

from __future__ import annotations

import base64
import contextlib
import json
import re
import ssl
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpcore

from app.kernel.infrastructure.provider_address import may_be_sent
from app.kernel.infrastructure.public_http import BoundedStream, OutOfTimeError, look_up, time_left
from app.modules.connectors.ports import Failure, ServerError

REVISION = "2026-07-28"
HANDSHAKE_REVISIONS = ("2025-11-25", "2025-06-18")  # the newest is the one asked for
MAX_ANSWER_BYTES = 1_000_000  # of one answer: a page of the tools, or a result
MAX_PAGES = 10  # of the list of tools; what stands on a later one is not offered
MAX_DECLARED = 500  # tools in all pages together
MAX_CURSOR_CHARS = 4_096
# The errors only a server of revision 2026-07-28 gives: a header that does not match the body, a capability the
# client lacks, a revision it does not speak.
_HEADER_MISMATCH, _MISSING_CAPABILITY, _UNSUPPORTED_REVISION = -32020, -32021, -32022
_CLIENT = {"name": "connectors", "version": "1"}  # nothing about the application or its users
_USER_AGENT = b"connectors/1"
_SESSION_ID = re.compile(r"[!-~]{1,256}")
_PORTS = {"http": 80, "https": 443}


@dataclass(frozen=True)
class _Answer:
    status: int
    message: Mapping[str, Any] | None  # the JSON-RPC response, when the body holds one that answers the request
    headers: Mapping[str, str]  # names in lower case

    @property
    def error(self) -> Mapping[str, Any] | None:
        error = None if self.message is None else self.message.get("error")
        return error if isinstance(error, dict) else None


class HttpToolServer:
    """One configured server. It holds no connection: each operation makes its own and closes it."""

    def __init__(
        self,
        name: str,
        url: str,
        tools: tuple[str, ...],
        token: str = "",
        *,
        ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        # The settings refuse this too. An application that has settings of its own is held to it here.
        if not may_be_sent(url):
            raise ValueError(
                "A server's address is an https URL without credentials, query or fragment; http is accepted only to "
                "this machine."
            )
        self.name = name
        self.tools = tools
        parts = urlsplit(url)
        host, port = parts.hostname or "", parts.port
        self.where = parts.netloc
        self._authority = parts.netloc.encode("ascii")
        self._url = httpcore.URL(
            scheme=parts.scheme.encode("ascii"),
            host=host.encode("ascii"),
            port=port or _PORTS[parts.scheme],
            target=(parts.path or "/").encode("ascii"),
        )
        self._token = token
        self._ssl_context = ssl_context

    def __repr__(self) -> str:  # never the token
        return f"HttpToolServer({self.name!r}, {self.where!r})"

    @contextmanager
    def session(self, deadline: float) -> Iterator[_Exchange]:
        if self._url.scheme == b"https" and self._ssl_context is None:
            self._ssl_context = httpcore.default_ssl_context()  # reading the certificates takes some milliseconds
        # A pool of the operation's own: no proxy from the environment, no cookie, and nothing to close later.
        pool = httpcore.ConnectionPool(
            ssl_context=self._ssl_context, max_connections=1, network_backend=_Backend(deadline)
        )
        exchange = _Exchange(pool, self._url, self._headers())
        try:
            yield exchange
        finally:
            exchange.end()
            pool.close()

    def _headers(self) -> list[tuple[bytes, bytes]]:
        headers = [
            (b"Host", self._authority),
            (b"User-Agent", _USER_AGENT),
            (b"Accept", b"application/json, text/event-stream"),
            # An answer is not to be compressed: what unpacks would be counted only after it was unpacked.
            (b"Accept-Encoding", b"identity"),
        ]
        if self._token:
            headers.append((b"Authorization", b"Bearer " + self._token.encode("ascii")))
        return headers


class _Exchange:
    def __init__(self, pool: httpcore.ConnectionPool, url: httpcore.URL, headers: list[tuple[bytes, bytes]]) -> None:
        self._pool = pool
        self._url = url
        self._headers = headers
        self._revision: str | None = None  # the one spoken, once known
        self._session_id: str | None = None
        self._last_id = 0

    def list_tools(self) -> list[Mapping[str, Any]]:
        tools: list[Mapping[str, Any]] = []
        cursor: str | None = None
        for _ in range(MAX_PAGES):
            result = self._request("tools/list", {} if cursor is None else {"cursor": cursor})
            page = result.get("tools")
            if not isinstance(page, list):
                raise ServerError(Failure.UNREADABLE)
            tools += [entry for entry in page if isinstance(entry, dict)]
            if len(tools) > MAX_DECLARED:
                raise ServerError(Failure.TOO_LARGE)
            following = result.get("nextCursor")
            if not isinstance(following, str) or not following:
                break
            if len(following) > MAX_CURSOR_CHARS:
                raise ServerError(Failure.UNREADABLE)
            cursor = following
        return tools

    def call_tool(self, name: str, arguments: Mapping[str, Any], headers: Mapping[str, str]) -> Mapping[str, Any]:
        mirrored = {f"Mcp-Param-{header}": header_value(value) for header, value in headers.items()}
        return self._request("tools/call", {"name": name, "arguments": dict(arguments)}, name, mirrored)

    def end(self) -> None:
        """Tells a server that gave a session that it is over. It forgets it in its own time if this does not work."""
        if self._session_id is None:
            return
        with (
            contextlib.suppress(Exception),
            self._pool.stream("DELETE", self._url, headers=self._with(self._older_headers())),
        ):
            pass

    def _request(
        self,
        method: str,
        params: Mapping[str, Any],
        name: str | None = None,
        mirrored: Mapping[str, str] | None = None,
    ) -> Mapping[str, Any]:
        """The result of one request, in the revision the server speaks, which the operation's first request
        finds out."""
        if self._revision in (None, REVISION):
            meta = {
                "io.modelcontextprotocol/protocolVersion": REVISION,
                "io.modelcontextprotocol/clientInfo": _CLIENT,
                "io.modelcontextprotocol/clientCapabilities": {},
            }
            headers = {"MCP-Protocol-Version": REVISION, "Mcp-Method": method, **(mirrored or {})}
            if name is not None:
                headers["Mcp-Name"] = header_value(name)
            answer = self._post(method, {**params, "_meta": meta}, headers)
            if self._revision is None and _is_of_an_older_server(answer):
                self._handshake()
            else:
                result = _result(answer)
                self._revision = REVISION
                return result
        return _result(self._post(method, params, self._older_headers()))

    def _handshake(self) -> None:
        offer = {"protocolVersion": HANDSHAKE_REVISIONS[0], "capabilities": {}, "clientInfo": _CLIENT}
        answer = self._post("initialize", offer, {})
        revision = _result(answer).get("protocolVersion")
        if revision not in HANDSHAKE_REVISIONS:
            raise ServerError(Failure.UNSUPPORTED)
        session_id = answer.headers.get("mcp-session-id")
        if session_id is not None and not _SESSION_ID.fullmatch(session_id):
            raise ServerError(Failure.UNREADABLE)
        self._revision, self._session_id = revision, session_id
        told = self._post("notifications/initialized", None, self._older_headers(), notification=True)
        if not 200 <= told.status < 300:
            raise ServerError(_failure(told.status), told.status)

    def _older_headers(self) -> dict[str, str]:
        headers = {} if self._revision is None else {"MCP-Protocol-Version": self._revision}
        if self._session_id is not None:
            headers["Mcp-Session-Id"] = self._session_id
        return headers

    def _with(self, extra: Mapping[str, str]) -> list[tuple[bytes, bytes]]:
        return [*self._headers, *((key.encode("ascii"), value.encode("ascii")) for key, value in extra.items())]

    def _post(
        self,
        method: str,
        params: Mapping[str, Any] | None,
        headers: Mapping[str, str],
        *,
        notification: bool = False,
    ) -> _Answer:
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        if not notification:
            self._last_id += 1
            message["id"] = self._last_id
        content = json.dumps(message, allow_nan=False).encode("ascii")
        sent = self._with({"Content-Type": "application/json", "Content-Length": str(len(content)), **headers})
        try:
            with self._pool.stream("POST", self._url, headers=sent, content=content) as response:
                return _read(response, None if notification else self._last_id)
        except (OutOfTimeError, httpcore.TimeoutException):
            raise ServerError(Failure.TIMEOUT) from None
        except httpcore.ConnectError as error:
            # A pool raises it again ``from None``, which leaves the reason as the context only.
            certificate = isinstance(error.__cause__ or error.__context__, ssl.SSLCertVerificationError)
            raise ServerError(Failure.CERTIFICATE if certificate else Failure.UNREACHABLE) from None
        except (httpcore.NetworkError, httpcore.ProtocolError, OSError):
            raise ServerError(Failure.UNREACHABLE) from None


class _Backend(httpcore.NetworkBackend):
    """Connects as httpcore does, to a stream on which nothing outlasts the operation's deadline."""

    def __init__(self, deadline: float) -> None:
        self._deadline = deadline

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.NetworkStream:
        # Address by address, each within the time that is left. Given the name, the system's ``create_connection``
        # gives every address the whole time it was given, so three that do not answer would take three deadlines.
        try:
            addresses = look_up(host, port, self._deadline)
        except (OSError, UnicodeError):  # a name that is not found, or cannot be looked up
            raise httpcore.ConnectError from None
        direct = httpcore.SyncBackend()
        while True:
            address, *addresses = addresses
            left = time_left(self._deadline)
            try:
                # Half the time is kept back while there is another address to try. TLS checks the name all the same.
                stream = direct.connect_tcp(
                    address, port, left / 2 if addresses else left, local_address, socket_options
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout):
                if not addresses:
                    raise
                continue
            return BoundedStream(stream, self._deadline)

    def sleep(self, seconds: float) -> None:  # httpcore waits only between retries, of which there are none
        raise OutOfTimeError


def header_value(value: str) -> str:
    """A value as the protocol puts it into a header: itself when it is visible ASCII, blanks only inside it, and no
    text that looks encoded; else its UTF-8 in base64 between ``=?base64?`` and ``?=``."""
    plain = (
        all(" " <= character <= "~" for character in value)
        and value == value.strip()
        and not (value.startswith("=?base64?") and value.endswith("?="))
    )
    if plain:
        return value
    return f"=?base64?{base64.b64encode(value.encode('utf-8', 'replace')).decode('ascii')}?="


def _is_of_an_older_server(answer: _Answer) -> bool:
    """Whether the answer to the first request is the refusal a server of the older revisions would give: it holds no
    error of revision 2026-07-28 that says otherwise."""
    error = answer.error
    code = None if error is None else error.get("code")
    if code == _UNSUPPORTED_REVISION:
        data = error.get("data") if error else None
        supported = data.get("supported") if isinstance(data, dict) else None
        return isinstance(supported, list) and any(each in supported for each in HANDSHAKE_REVISIONS)
    if code in (_HEADER_MISMATCH, _MISSING_CAPABILITY):
        return False
    return answer.status in (400, 404, 405) or (answer.status == 200 and error is not None)


def _result(answer: _Answer) -> Mapping[str, Any]:
    if answer.status != 200:
        raise ServerError(_failure(answer.status), answer.status)
    if answer.message is None:
        raise ServerError(Failure.UNREADABLE)
    if "error" in answer.message:
        raise ServerError(Failure.REFUSED)
    result = answer.message.get("result")
    if not isinstance(result, dict):
        raise ServerError(Failure.UNREADABLE)
    # Absent is "complete", as the older revisions have no such word.
    if result.get("resultType", "complete") != "complete":
        raise ServerError(Failure.UNSUPPORTED)
    return result


def _failure(status: int) -> Failure:
    if status in (401, 403):
        return Failure.ACCESS_REFUSED
    if status == 429:
        return Failure.BUSY
    if 300 <= status < 400:
        return Failure.REDIRECTED
    return Failure.FAILED if status >= 500 else Failure.REFUSED


def _read(response: httpcore.Response, request_id: int | None) -> _Answer:
    """What the answer holds. ``request_id`` is None for a notification, whose answer has nothing to read."""
    status = response.status
    headers: dict[str, str] = {}
    for name, value in response.headers:
        key, text = name.decode("latin-1").lower(), value.decode("latin-1")
        # A header sent twice is both, as for every other answer the API reads: the second takes nothing's place.
        headers[key] = f"{headers[key]}, {text}" if key in headers else text
    if headers.get("content-encoding", "identity").strip().lower() != "identity":
        raise ServerError(Failure.UNREADABLE)
    if request_id is None:
        return _Answer(status, None, headers)
    kind = headers.get("content-type", "").partition(";")[0].strip().lower()
    body = _bounded(response.iter_stream())
    if kind == "text/event-stream" and status == 200:
        # The answer is one of the events; a notification or a request of the server's before it is passed over, and
        # nothing is read past it.
        for data in events(body):
            message = _parsed(data)
            if _answers(message, request_id):
                return _Answer(status, message, headers)
        return _Answer(status, None, headers)
    if kind != "application/json":
        return _Answer(status, None, headers)
    message = _parsed(b"".join(body))
    # A refusal names no request when the server could not read one.
    of_refusal = status != 200 and isinstance(message, dict) and "error" in message
    return _Answer(status, message if of_refusal or _answers(message, request_id) else None, headers)


def _bounded(chunks: Iterable[bytes]) -> Iterator[bytes]:
    size = 0
    for chunk in chunks:
        size += len(chunk)
        if size > MAX_ANSWER_BYTES:
            raise ServerError(Failure.TOO_LARGE)
        yield chunk


def events(chunks: Iterable[bytes]) -> Iterator[bytes]:
    """The data of each event of a stream of server-sent events, in time that grows with its length. An event that no
    blank line ends is none."""
    line: list[bytes] = []  # the pieces of a line not yet ended
    data: list[bytes] = []
    after_return = False
    for chunk in chunks:
        if after_return and chunk.startswith(b"\n"):
            chunk = chunk[1:]  # the second half of a CR LF that two chunks parted
        after_return = chunk.endswith(b"\r")
        first, *others = chunk.replace(b"\r\n", b"\n").replace(b"\r", b"\n").split(b"\n")
        line.append(first)
        for following in others:
            ended = b"".join(line)
            line = [following]
            if not ended:
                if data:
                    yield b"\n".join(data)
                data = []
            elif ended.startswith(b"data:"):
                data.append(ended[6:] if ended[5:6] == b" " else ended[5:])


def _parsed(data: bytes) -> Any:
    """The JSON of ``data``, or ``None``. Stricter than ``provider_http.parsed``, which takes ``NaN`` and ``Infinity``
    for the sake of an answer of which only some fields are read: a server's schema and result are written into the
    JSON of a request to a model, where these are no numbers."""
    try:
        return json.loads(data, parse_constant=_not_json)
    except (ValueError, RecursionError):  # not JSON, a number too long to read, or nested too deep
        return None


def _not_json(constant: str) -> float:
    raise ValueError(constant)


def _answers(message: object, request_id: int) -> bool:
    return (
        isinstance(message, dict)
        and message.get("jsonrpc") == "2.0"
        and type(message.get("id")) is int
        and message["id"] == request_id
        and ("result" in message) != ("error" in message)
    )
