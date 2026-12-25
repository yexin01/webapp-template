"""``PublicHttp.send``, the one way the API sends to an address that someone else gave (SCR-01, SEC-01, HOOK-05).

Every receiver is a server on the loopback address (``tests/public_web.py``), as for ``get``.
"""

from __future__ import annotations

from collections.abc import Mapping

import pytest

from app.kernel.errors import DependencyUnavailableError, InvalidRequestError
from app.kernel.infrastructure.public_http import (
    NOT_PUBLIC,
    CertificateError,
    PublicHttp,
    TooSlowError,
)
from tests.deadlines import AMPLE_SECONDS, socket_waits
from tests.public_web import USER_AGENT, Authority, Names, Site, client, drip, redirect, reply, web_server

OK = reply(body=b"ok")
HEADERS = {"Content-Type": "application/json", "webhook-id": "msg_1"}


def send(
    http: PublicHttp, url: str, *, body: bytes = b"{}", headers: Mapping[str, str] = HEADERS, seconds=AMPLE_SECONDS
) -> int:
    return http.send(url, body=body, headers=headers, deadline_seconds=seconds)


def known(site: Site, **options) -> PublicHttp:
    return client(Names({"site.test": ["127.0.0.1"]}), http=site, **options)


def test_it_posts_the_body_and_the_headers_and_gives_the_status() -> None:
    body = '{"name":"é"}'.encode()
    with web_server(lambda _seen: reply(201)) as site:
        assert send(known(site), f"http://site.test:{site.port}/hook?key=1", body=body) == 201
    [seen] = site.requests
    assert (seen.method, seen.target, seen.body) == ("POST", "/hook?key=1", body)
    assert seen.headers == {
        "host": f"site.test:{site.port}",
        "user-agent": USER_AGENT,
        "content-type": "application/json",
        "webhook-id": "msg_1",
        "content-length": str(len(body)),
        "accept-encoding": "gzip, deflate",
        "connection": "close",
    }


@pytest.mark.parametrize("status", [200, 204, 299, 400, 401, 404, 410, 418, 500, 503])
def test_any_status_is_an_answer(status: int) -> None:
    with web_server(lambda _seen: reply(status)) as site:
        assert send(known(site), f"http://site.test:{site.port}/") == status


def test_a_redirect_is_not_followed() -> None:
    with web_server(lambda _seen: redirect("/elsewhere", 307)) as site:
        assert send(known(site), f"http://site.test:{site.port}/") == 307
    assert len(site.requests) == 1


def test_the_body_of_the_answer_is_not_read() -> None:
    """50 MB, sent as slowly as a test can stand: the status is all that is waited for."""
    start = reply(200, b"", length=50_000_000)
    with web_server(lambda _seen: drip(start, b"x" * 1000)) as site:  # the body takes far longer than the deadline
        assert send(known(site), f"http://site.test:{site.port}/") == 200


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(drip(b"HTTP/1.1 200 OK\r\n", b"X-A: b\r\n"), id="headers without end"),
        pytest.param(drip(b"HTT", b"P"), id="a status line that drips"),
        pytest.param(drip(b"", b""), id="nothing at all"),
    ],
)
def test_an_endpoint_that_hangs_is_cut_by_the_deadline(answer, monkeypatch: pytest.MonkeyPatch) -> None:
    waits = socket_waits(monkeypatch)
    with web_server(lambda _seen: answer) as site, pytest.raises(TooSlowError):
        send(known(site), f"http://site.test:{site.port}/", seconds=0.3)

    assert waits
    assert max(waits) <= 0.3 + 1e-6  # no operation on the socket was allowed past the deadline


def test_a_name_that_leads_to_a_private_address_is_refused_and_not_connected_to() -> None:
    with web_server(lambda _seen: OK) as site:
        names = Names({"site.test": ["10.0.0.5"]})
        with pytest.raises(InvalidRequestError, match="public web server"):
            send(client(names, http=site), f"http://site.test:{site.port}/")
    assert (site.connections, site.requests) == (0, [])


def test_a_name_that_starts_to_resolve_to_a_private_address_is_refused_at_that_attempt() -> None:
    """The name is looked up and checked again at every attempt, so a change after the first one is seen."""
    with web_server(lambda _seen: OK) as site:
        names = Names({"site.test": [["127.0.0.1"], ["169.254.169.254"]]})
        http = client(names, http=site)
        assert send(http, f"http://site.test:{site.port}/") == 200
        with pytest.raises(InvalidRequestError) as refused:
            send(http, f"http://site.test:{site.port}/")
    assert str(refused.value) == NOT_PUBLIC
    assert (len(names.calls), len(site.requests)) == (2, 1)


def test_an_address_that_may_not_be_requested_is_refused_before_any_lookup() -> None:
    names = Names({})
    for url in ("http://127.0.0.2/", "https://localhost/", "https://user:pw@example.com/", "ftp://example.com/"):
        with pytest.raises(InvalidRequestError):
            send(client(names), url)
    assert names.calls == []


def test_a_certificate_that_does_not_prove_the_host_says_so() -> None:
    authority, stranger = Authority(), Authority()
    with web_server(lambda _seen: OK, tls=authority.server_context("site.test")) as site:
        names = Names({"site.test": ["127.0.0.1"], "other.test": ["127.0.0.1"]})
        trusted = client(names, https=site, trust=authority.client_context())
        assert send(trusted, f"https://site.test:{site.port}/") == 200
        for http, url in [
            (trusted, f"https://other.test:{site.port}/"),  # another name than the certificate's
            (client(names, https=site, trust=stranger.client_context()), f"https://site.test:{site.port}/"),
        ]:
            with pytest.raises(CertificateError):
                send(http, url)
    assert len(site.requests) == 1


def test_a_server_that_does_not_take_the_connection_is_unreachable() -> None:
    with web_server(lambda _seen: OK) as site:
        closed = site.port
    http = client(Names({"site.test": ["127.0.0.1"]}), http=Site(port=closed))
    with pytest.raises(DependencyUnavailableError) as failed:
        send(http, f"http://site.test:{closed}/")
    assert not isinstance(failed.value, TooSlowError | CertificateError)
    assert "site.test" not in str(failed.value)


@pytest.mark.parametrize(
    "headers",
    [{"x-id": "a\r\nX-Injected: 1"}, {"x-id": "a\nb"}, {"x-id": " a "}, {"x-id": "é"}, {"x id": "a"}, {"": "a"}],
    ids=["a line break and a header", "a line feed", "outer blanks", "not ascii", "a blank in the name", "no name"],
)
def test_what_is_no_header_is_refused_before_anything_is_connected(headers: dict[str, str]) -> None:
    with web_server(lambda _seen: OK) as site, pytest.raises(ValueError, match="not a header") as raised:
        send(known(site), f"http://site.test:{site.port}/", headers=headers)
    assert (site.connections, site.requests) == (0, [])
    assert "Injected" not in str(raised.value)  # a value may be a secret: only the name is told


@pytest.mark.parametrize(
    "name", ["Host", "user-agent", "Content-Length", "Transfer-Encoding", "Connection", "Accept-Encoding"]
)
def test_a_header_that_the_client_writes_may_not_be_given(name: str) -> None:
    with pytest.raises(ValueError, match="itself"):
        send(PublicHttp(USER_AGENT), "http://example.com/", headers={name: "x"})
