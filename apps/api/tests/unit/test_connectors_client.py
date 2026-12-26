"""The client of another system's server (CONN-05): the protocol, both ways of speaking it, and its bounds.

Every server here is on the loopback address (``tests.connectors_server``).
"""

from __future__ import annotations

import base64
import json
import socket
import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest

from app.kernel.infrastructure import public_http
from app.modules.connectors.adapters import client
from app.modules.connectors.adapters.client import HttpToolServer, events, header_value
from app.modules.connectors.ports import Failure, ServerError
from tests.connectors_server import OLDER, REVISION, Speaks, address, declaration, said
from tests.cpu_budget import within
from tests.deadlines import AMPLE_SECONDS, StandingClock, socket_waits
from tests.public_web import Authority, Site, drip, redirect, reply, web_server

TOKEN = "tool-token-1234567890"


@pytest.fixture(scope="module")
def authority() -> Authority:
    return Authority()


def server(site: Site, *, token: str = "", url: str = "", **kwargs: Any) -> HttpToolServer:
    return HttpToolServer("tickets", url or address(site), ("search",), token, **kwargs)


def deadline(seconds: float = AMPLE_SECONDS) -> float:
    return time.monotonic() + seconds


def listed(site: Site, **kwargs: Any) -> list[str]:
    with server(site, **kwargs).session(deadline()) as session:
        return [tool["name"] for tool in session.list_tools()]


def failure(site: Site, **kwargs: Any) -> Failure:
    with pytest.raises(ServerError) as raised, server(site, **kwargs).session(deadline()) as session:
        session.list_tools()
    return raised.value.failure


# -- Revision 2026-07-28 ----------------------------------------------------------------


@pytest.mark.parametrize("stream", [False, True], ids=["json", "events"])
def test_tools_are_listed_and_one_is_called_in_the_current_revision(stream: bool) -> None:
    speaks = Speaks(declaration("search"), stream=stream, token=TOKEN)
    speaks.results["search"] = said("Ticket 12 is open.")
    with web_server(speaks) as site, server(site, token=TOKEN).session(deadline()) as session:
        [tool] = session.list_tools()
        result = session.call_tool("search", {"words": "printer"}, {})

    assert tool == declaration("search")
    assert result == {"resultType": "complete", **said("Ticket 12 is open.")}
    assert speaks.methods() == ["tools/list", "tools/call"]
    seen, message = speaks.messages[1]
    assert message["params"]["name"] == "search"
    assert message["params"]["arguments"] == {"words": "printer"}
    assert message["params"]["_meta"] == {
        "io.modelcontextprotocol/protocolVersion": REVISION,
        "io.modelcontextprotocol/clientInfo": {"name": "connectors", "version": "1"},
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    assert seen.headers["mcp-method"] == "tools/call"
    assert seen.headers["mcp-name"] == "search"
    assert seen.headers["authorization"] == f"Bearer {TOKEN}"


def test_a_request_holds_these_headers_and_no_other() -> None:
    """CONN-09: nothing about a user or the application goes to a server but the arguments themselves."""
    speaks = Speaks(declaration("search"))
    with web_server(speaks) as site, server(site, token=TOKEN).session(deadline()) as session:
        session.call_tool("search", {"words": "x"}, {})

    seen, _message = speaks.messages[0]
    assert sorted(seen.headers) == [
        "accept",
        "accept-encoding",
        "authorization",
        "content-length",
        "content-type",
        "host",
        "mcp-method",
        "mcp-name",
        "mcp-protocol-version",
        "user-agent",
    ]
    assert seen.headers["accept"] == "application/json, text/event-stream"
    assert seen.headers["accept-encoding"] == "identity"
    assert seen.headers["user-agent"] == "connectors/1"
    assert seen.headers["host"] == f"127.0.0.1:{site.port}"
    assert seen.target == "/mcp"


def test_without_a_token_no_authorization_is_sent() -> None:
    speaks = Speaks(declaration("search"))
    with web_server(speaks) as site:
        assert listed(site) == ["search"]
    assert "authorization" not in speaks.messages[0][0].headers


def test_every_page_of_the_list_is_read() -> None:
    speaks = Speaks(declaration("one"), declaration("two"), declaration("three"), page=1)
    with web_server(speaks) as site:
        assert listed(site) == ["one", "two", "three"]
    assert [message["params"].get("cursor") for _seen, message in speaks.messages] == [None, "1", "2"]


def test_a_list_without_end_is_read_no_further_than_its_pages() -> None:
    speaks = Speaks()
    speaks.instead = lambda _seen, message: speaks.result(message, {"tools": [], "nextCursor": "again"})
    with web_server(speaks) as site:
        assert listed(site) == []
    assert len(speaks.messages) == client.MAX_PAGES


def test_a_list_of_too_many_tools_is_too_large() -> None:
    tools = [{"name": f"t{number}"} for number in range(client.MAX_DECLARED + 1)]
    speaks = Speaks(*tools, page=len(tools))
    with web_server(speaks) as site:
        assert failure(site) is Failure.TOO_LARGE


def test_what_the_list_holds_that_is_no_tool_is_passed_over() -> None:
    speaks = Speaks()
    speaks.instead = lambda _seen, message: speaks.result(message, {"tools": ["text", 5, None, {"name": "one"}]})
    with web_server(speaks) as site:
        assert listed(site) == ["one"]


@pytest.mark.parametrize(
    ("value", "sent"),
    [
        ("us-west1", "us-west1"),
        ("two words", "two words"),
        ("", ""),
        (" padded ", "=?base64?IHBhZGRlZCA=?="),
        ("line1\nline2", "=?base64?bGluZTEKbGluZTI=?="),
        ("Grüße", f"=?base64?{base64.b64encode('Grüße'.encode()).decode()}?="),
        ("\x7f", "=?base64?fw==?="),
        ("=?base64?bm90?=", "=?base64?PT9iYXNlNjQ/Ym05MD89?="),
    ],
)
def test_a_value_is_put_into_a_header_as_the_protocol_says(value: str, sent: str) -> None:
    assert header_value(value) == sent


def test_arguments_a_server_asks_for_in_headers_are_sent_there_too() -> None:
    speaks = Speaks(declaration("search"))
    with web_server(speaks) as site, server(site).session(deadline()) as session:
        session.call_tool("search", {"region": "Grüße"}, {"Region": "Grüße", "Limit": "5"})

    seen, _message = speaks.messages[0]
    assert seen.headers["mcp-param-region"] == f"=?base64?{base64.b64encode('Grüße'.encode()).decode()}?="
    assert seen.headers["mcp-param-limit"] == "5"


def test_a_name_that_is_not_plain_text_is_encoded_in_its_header() -> None:
    speaks = Speaks()
    with web_server(speaks) as site, server(site).session(deadline()) as session:
        session.call_tool("Grüße", {}, {})

    assert speaks.messages[0][0].headers["mcp-name"] == header_value("Grüße")


# -- The older revisions ----------------------------------------------------------------


@pytest.mark.parametrize("revision", client.HANDSHAKE_REVISIONS)
@pytest.mark.parametrize("stream", [False, True], ids=["json", "events"])
def test_a_server_of_an_older_revision_is_spoken_to_with_its_handshake(revision: str, stream: bool) -> None:
    speaks = Speaks(declaration("search"), revision=revision, stream=stream, session="session-1", token=TOKEN)
    with web_server(speaks) as site, server(site, token=TOKEN).session(deadline()) as session:
        assert [tool["name"] for tool in session.list_tools()] == ["search"]
        assert session.call_tool("search", {"words": "x"}, {}) == said("search answered")

    assert speaks.methods() == [
        "tools/list",  # as the current revision asks it, which the server refuses
        "initialize",
        "notifications/initialized",
        "tools/list",
        "tools/call",
        "DELETE",  # the session ends with the operation
    ]
    handshake = speaks.messages[1][1]["params"]
    assert handshake == {
        "protocolVersion": OLDER,
        "capabilities": {},
        "clientInfo": {"name": "connectors", "version": "1"},
    }
    for seen, message in speaks.messages[2:]:
        assert seen.headers["mcp-session-id"] == "session-1"
        assert seen.headers["mcp-protocol-version"] == revision
        assert "mcp-method" not in seen.headers
        assert message is None or "_meta" not in message.get("params", {})
    assert all(seen.headers["authorization"] == f"Bearer {TOKEN}" for seen, _message in speaks.messages)


def test_a_session_is_not_carried_into_the_next_operation() -> None:
    speaks = Speaks(declaration("search"), revision=OLDER, session="session-1")
    with web_server(speaks) as site:
        listed(site)
        listed(site)

    assert speaks.methods().count("initialize") == 2
    assert speaks.methods().count("DELETE") == 2


def test_a_server_that_gives_no_session_is_asked_to_end_none() -> None:
    speaks = Speaks(declaration("search"), revision=OLDER)
    with web_server(speaks) as site:
        assert listed(site) == ["search"]
    assert "DELETE" not in speaks.methods()
    assert "mcp-session-id" not in speaks.messages[-1][0].headers


def test_a_session_the_server_will_not_end_costs_nothing() -> None:
    speaks = Speaks(declaration("search"), revision=OLDER, session="session-1")
    speaks.instead = lambda seen, _message: reply(405, b"", content_type=None) if seen.method == "DELETE" else None
    with web_server(speaks) as site:
        assert listed(site) == ["search"]


@pytest.mark.parametrize(
    "refusal",
    [
        {"status": 200, "code": -32601, "data": None},
        {"status": 404, "code": -32601, "data": None},
        {"status": 400, "code": -32602, "data": None},
        {"status": 400, "code": -32022, "data": {"supported": [OLDER], "requested": REVISION}},
    ],
    ids=["an error with 200", "not found", "a bad request", "it names the revisions it speaks"],
)
def test_each_refusal_an_older_server_gives_leads_to_the_handshake(refusal: dict[str, Any]) -> None:
    speaks = Speaks(declaration("search"), revision=OLDER)

    def instead(_seen: Any, message: Any) -> bytes | None:
        if "_meta" not in message.get("params", {}):
            return None
        return speaks.error(message, refusal["code"], "no", status=refusal["status"], data=refusal["data"])

    speaks.instead = instead
    with web_server(speaks) as site:
        assert listed(site) == ["search"]
    assert speaks.methods()[1] == "initialize"


@pytest.mark.parametrize(
    ("status", "code", "data"),
    [
        (400, -32020, None),
        (400, -32021, None),
        (400, -32022, {"supported": ["2027-01-01"]}),
        (400, -32022, None),
    ],
    ids=["headers", "capabilities", "only later revisions", "no revisions named"],
)
def test_an_error_of_the_current_revision_is_no_reason_for_the_handshake(status: int, code: int, data: Any) -> None:
    speaks = Speaks()
    speaks.instead = lambda _seen, message: speaks.error(message, code, "no", status=status, data=data)
    with web_server(speaks) as site:
        assert failure(site) is Failure.REFUSED
    assert speaks.methods() == ["tools/list"]


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (401, Failure.ACCESS_REFUSED),
        (403, Failure.ACCESS_REFUSED),
        (429, Failure.BUSY),
        (500, Failure.FAILED),
        (503, Failure.FAILED),
    ],
)
def test_a_server_that_refuses_or_fails_is_asked_once(status: int, expected: Failure) -> None:
    speaks = Speaks()
    speaks.instead = lambda _seen, _message: reply(status, b"secret words of the server", content_type="text/plain")
    with web_server(speaks) as site, pytest.raises(ServerError) as raised, server(site).session(deadline()) as session:
        session.list_tools()

    assert (raised.value.failure, raised.value.status) == (expected, status)
    assert "secret words" not in str(raised.value)
    assert speaks.methods() == ["tools/list"]


def test_a_handshake_for_a_revision_not_spoken_here_fails() -> None:
    speaks = Speaks(revision="2024-11-05")
    with web_server(speaks) as site:
        assert failure(site) is Failure.UNSUPPORTED


@pytest.mark.parametrize("session_id", ["two words", "x" * 257])
def test_a_session_id_that_is_no_header_value_is_not_sent_back(session_id: str) -> None:
    speaks = Speaks(revision=OLDER, session=session_id)
    with web_server(speaks) as site:
        assert failure(site) is Failure.UNREADABLE
    assert speaks.methods() == ["tools/list", "initialize"]


def test_an_older_server_that_refuses_to_be_initialized_fails() -> None:
    speaks = Speaks(revision=OLDER)

    def instead(_seen: Any, message: Any) -> bytes | None:
        return reply(400, b"", content_type=None) if message["method"] == "notifications/initialized" else None

    speaks.instead = instead
    with web_server(speaks) as site:
        assert failure(site) is Failure.REFUSED


# -- What is not an answer --------------------------------------------------------------


def _with(body: bytes, content_type: str = "application/json", **kwargs: Any) -> Speaks:
    speaks = Speaks()
    speaks.instead = lambda _seen, _message: reply(200, body, content_type=content_type, **kwargs)
    return speaks


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"not json",
        b'{"jsonrpc": "2.0", "id": 1, "result": {"tools": [], "x": NaN}}',
        b'{"jsonrpc": "2.0", "id": 1, "result": ' + b"[" * 100_000 + b"]" * 100_000 + b"}",
        b'{"jsonrpc": "2.0", "id": 1, "result": ' + b"9" * 10_000 + b"}",
        b'{"jsonrpc": "2.0", "id": 2, "result": {"tools": []}}',
        b'{"jsonrpc": "2.0", "id": "1", "result": {"tools": []}}',
        b'{"id": 1, "result": {"tools": []}}',
        b'{"jsonrpc": "2.0", "id": 1, "result": []}',
        b'{"jsonrpc": "2.0", "id": 1, "result": {"tools": "none"}}',
        b'[{"jsonrpc": "2.0", "id": 1, "result": {"tools": []}}]',
    ],
    ids=lambda body: body[:30].decode(),
)
def test_what_is_no_answer_of_the_protocol_is_unreadable(body: bytes) -> None:
    with web_server(_with(body)) as site:
        assert failure(site) is Failure.UNREADABLE


@pytest.mark.parametrize("content_type", ["text/html", "text/plain", ""])
def test_an_answer_of_another_type_is_unreadable(content_type: str) -> None:
    body = b'{"jsonrpc": "2.0", "id": 1, "result": {"tools": []}}'
    with web_server(_with(body, content_type)) as site:
        assert failure(site) is Failure.UNREADABLE


def test_a_stream_that_ends_before_the_answer_is_unreadable() -> None:
    notice = b'data: {"jsonrpc": "2.0", "method": "notifications/progress", "params": {}}\n\n'
    with web_server(_with(notice, "text/event-stream")) as site:
        assert failure(site) is Failure.UNREADABLE


def test_a_request_of_the_servers_on_the_stream_is_passed_over() -> None:
    asked = b'data: {"jsonrpc": "2.0", "id": 1, "method": "sampling/createMessage", "params": {}}\n\n'
    answer = b'data: {"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": "one"}]}}\n\n'
    speaks = _with(asked + answer, "text/event-stream")
    with web_server(speaks) as site:
        assert listed(site) == ["one"]
    assert speaks.methods() == ["tools/list"]  # nothing is answered to it


@pytest.mark.parametrize("result_type", ["input_required", "a_kind_of_later_revisions"])
def test_an_answer_that_asks_for_input_is_not_followed(result_type: str) -> None:
    """Nor one of a kind this client does not know."""
    speaks = Speaks()
    speaks.instead = lambda _seen, message: speaks.result(message, {"resultType": result_type, "tools": []})
    with web_server(speaks) as site:
        assert failure(site) is Failure.UNSUPPORTED


@pytest.mark.parametrize("encoding", ["gzip", "br", "deflate", "identity, gzip"])
def test_a_compressed_answer_is_not_unpacked(encoding: str) -> None:
    body = b'{"jsonrpc": "2.0", "id": 1, "result": {"tools": []}}'
    with web_server(_with(body, headers=[("Content-Encoding", encoding)])) as site:
        assert failure(site) is Failure.UNREADABLE


def test_a_content_encoding_sent_twice_is_read_as_both() -> None:
    """The second line does not take the first's place: the body may be compressed, so it is not read."""
    body = b'{"jsonrpc": "2.0", "id": 1, "result": {"tools": []}}'
    twice = [("Content-Encoding", "gzip"), ("Content-Encoding", "identity")]
    with web_server(_with(body, headers=twice)) as site:
        assert failure(site) is Failure.UNREADABLE


@pytest.mark.parametrize(
    "url", ["http://tools.example.com/mcp", "http://[::ffff:127.0.0.1]/mcp", "https://user@tools.example.com/mcp"]
)
def test_no_server_is_built_for_an_address_a_token_may_not_be_sent_to(url: str) -> None:
    """CONN-05: the settings refuse it too. An application that has settings of its own is held to it here."""
    with pytest.raises(ValueError, match="https"):
        HttpToolServer("tickets", url, ("search",), TOKEN)


def test_the_bounds_of_an_answer_are_those_the_guide_states() -> None:
    """CONN-05: the tests above write each by its name, so that a bound changed would take its test along."""
    assert (client.MAX_ANSWER_BYTES, client.MAX_PAGES, client.MAX_DECLARED) == (1_000_000, 10, 500)


@pytest.mark.parametrize("content_type", ["application/json", "text/event-stream"])
def test_an_answer_longer_than_its_bound_is_not_read(content_type: str) -> None:
    body = b"data: " + b"x" * client.MAX_ANSWER_BYTES
    with web_server(_with(body, content_type)) as site:
        assert failure(site) is Failure.TOO_LARGE


def test_no_redirect_is_followed() -> None:
    elsewhere = Speaks(declaration("search"))
    with web_server(elsewhere) as other:
        with web_server(lambda _seen: redirect(address(other), 307)) as site:
            assert failure(site) is Failure.REDIRECTED
        assert other.connections == 0
    assert elsewhere.messages == []


def test_a_closed_port_is_unreachable() -> None:
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
    with pytest.raises(ServerError) as raised, server(Site(port)).session(deadline()) as session:
        session.list_tools()
    assert raised.value.failure is Failure.UNREACHABLE


# -- One deadline -----------------------------------------------------------------------


def test_a_server_that_never_answers_is_left_at_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    waits = socket_waits(monkeypatch)
    hanging = drip(b"", b"")
    with (
        web_server(lambda _seen: hanging) as site,
        pytest.raises(ServerError) as raised,
        server(site).session(deadline(0.3)) as session,
    ):
        session.list_tools()

    assert raised.value.failure is Failure.TIMEOUT
    assert waits
    assert max(waits) <= 0.3


def test_an_answer_that_arrives_a_little_at_a_time_is_cut_by_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every read gets its bytes in time, so only the deadline of the whole operation ends it: by a clock that the
    server moves past the deadline once it has sent a part."""
    clock = StandingClock()
    monkeypatch.setattr(public_http, "time", clock)
    answer = b'{"jsonrpc": "2.0", "id": 1, "result": {"tools": []}}'

    def little_by_little() -> Iterator[bytes]:
        yield b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n"
        for number, byte in enumerate(answer):
            if number == 5:
                clock.advance(AMPLE_SECONDS + 1)
            time.sleep(0.001)
            yield bytes([byte])

    with (
        web_server(lambda _seen: little_by_little()) as site,
        pytest.raises(ServerError) as raised,
        server(site).session(clock.monotonic() + AMPLE_SECONDS) as session,
    ):
        session.list_tools()

    assert raised.value.failure is Failure.TIMEOUT


def test_a_stream_left_open_after_the_answer_is_not_waited_for() -> None:
    """A server should end the stream after its answer, and one that does not must cost nothing."""
    released = threading.Event()

    def held_open() -> Iterator[bytes]:
        yield b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n"
        yield b'data: {"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": "one"}]}}\n\n'
        released.wait(AMPLE_SECONDS * 2)  # past the client's deadline: waiting for the end would fail the call

    with web_server(lambda _seen: held_open()) as site:
        with server(site).session(time.monotonic() + AMPLE_SECONDS) as session:
            assert session.list_tools() == [{"name": "one"}]
        released.set()


def test_a_host_with_several_addresses_that_do_not_answer_keeps_to_the_one_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CONN-05: ``socket.create_connection`` gives every address of a name the whole time it is given, one after the
    other. By a clock that each attempt moves past what it was allowed to wait."""
    clock = StandingClock()
    monkeypatch.setattr(public_http, "time", clock)
    waited: list[float] = []

    def never(sock: socket.socket, _address: object) -> None:
        allowed = sock.gettimeout()
        assert allowed is not None
        waited.append(allowed)
        clock.advance(allowed)
        raise TimeoutError("timed out")

    def three_addresses(host: str, port: int, *_args: object, **_kwargs: object) -> list[tuple[Any, ...]]:
        found = ["192.0.2.1", "192.0.2.2", "192.0.2.3"] if host == "tickets.test" else [host]  # a literal is itself
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port)) for address in found]

    monkeypatch.setattr(socket, "getaddrinfo", three_addresses)
    monkeypatch.setattr(socket.socket, "connect", never)
    server = HttpToolServer("tickets", "https://tickets.test/mcp", ("search",))

    with pytest.raises(ServerError) as raised, server.session(clock.monotonic() + 8) as session:
        session.list_tools()

    assert raised.value.failure is Failure.TIMEOUT
    assert waited == [4, 2, 2]  # half of what is left while there is another address to try


def test_a_name_whose_lookup_hangs_is_left_at_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    """CONN-05: ``getaddrinfo`` takes no time limit, and a message to the assistant waits for the list of tools."""
    places = threading.BoundedSemaphore(1)
    monkeypatch.setattr(public_http, "_LOOKUPS", places)  # its own: the lookup left behind touches no other test
    released, looked_up = threading.Event(), threading.Event()

    def hangs(*_args: object, **_kwargs: object) -> list[tuple[Any, ...]]:
        released.wait(AMPLE_SECONDS)
        looked_up.set()
        return []

    monkeypatch.setattr(socket, "getaddrinfo", hangs)
    server = HttpToolServer("tickets", "https://tickets.test/mcp", ("search",))
    try:
        with pytest.raises(ServerError) as raised, server.session(deadline(0.3)) as session:
            session.list_tools()
        assert raised.value.failure is Failure.TIMEOUT
        assert not looked_up.is_set()  # the call did not wait for the lookup to come back
    finally:
        released.set()
    assert places.acquire(timeout=AMPLE_SECONDS)


def test_a_deadline_already_passed_opens_no_connection() -> None:
    speaks = Speaks()
    with (
        web_server(speaks) as site,
        pytest.raises(ServerError) as raised,
        server(site).session(deadline(-1)) as session,
    ):
        session.list_tools()

    assert raised.value.failure is Failure.TIMEOUT
    assert site.connections == 0


# -- TLS --------------------------------------------------------------------------------


def test_over_https_the_certificate_is_checked(authority: Authority) -> None:
    speaks = Speaks(declaration("search"))
    with web_server(speaks, tls=authority.server_context("localhost")) as site:
        url = address(site, "localhost", "https")
        assert listed(site, url=url, ssl_context=authority.client_context()) == ["search"]
        assert failure(site, url=url) is Failure.CERTIFICATE  # the system trusts no authority made for a test
    with web_server(speaks, tls=authority.server_context("other.test")) as site:
        url = address(site, "localhost", "https")
        assert failure(site, url=url, ssl_context=authority.client_context()) is Failure.CERTIFICATE


# -- Events -----------------------------------------------------------------------------


def _data(*chunks: bytes) -> list[bytes]:
    return list(events(chunks))


@pytest.mark.parametrize("end", [b"\n", b"\r\n", b"\r"])
def test_events_are_read_whatever_ends_their_lines(end: bytes) -> None:
    stream = end.join([b": comment", b"event: message", b"data: one", b"data:two", b"id: 1", b"", b"data:  three", b""])
    assert _data(stream + end) == [b"one\ntwo", b" three"]


def test_an_event_cut_anywhere_reads_the_same() -> None:
    stream = b"data: one\r\n\r\ndata: two\r\ndata: three\r\n\r\n"
    for cut in range(len(stream) + 1):
        assert _data(stream[:cut], stream[cut:]) == [b"one", b"two\nthree"], cut
    assert _data(*[stream[at : at + 1] for at in range(len(stream))]) == [b"one", b"two\nthree"]


def test_an_event_that_no_blank_line_ends_is_none() -> None:
    assert _data(b"data: one\n\ndata: two\n") == [b"one"]
    assert _data(b"data: one") == []
    assert _data(b"\n\n\n") == []


@pytest.mark.parametrize(
    "stream",
    [b"data: x\n\n" * 100_000, b"x\n" * 450_000, b"data: " + b"x" * 990_000 + b"\n\n", b"data:\n" * 160_000 + b"\n"],
    ids=["many events", "many lines", "one long line", "one event of many lines"],
)
def test_reading_the_largest_stream_grows_with_its_length(stream: bytes) -> None:
    """In pieces of a few bytes each, the worst a server can do to a reader that joins what it has."""
    assert len(stream) <= client.MAX_ANSWER_BYTES
    chunks = [stream[at : at + 64] for at in range(0, len(stream), 64)]
    within(1.0, lambda: sum(1 for _ in events(chunks)))


def test_the_token_is_not_in_what_a_server_says_of_itself() -> None:
    held = HttpToolServer("tickets", "https://tools.example.com:8443/mcp", ("search",), TOKEN)
    assert TOKEN not in repr(held) + held.where
    assert held.where == "tools.example.com:8443"
    assert json.dumps([held.name, held.tools])  # nothing of it needs the token
