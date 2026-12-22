"""Why an attempt failed, in the one word its owner is shown (HOOK-05), from ``PublicHttp`` to receivers on the
loopback address."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from app.kernel.infrastructure.public_http import PublicHttp
from app.modules.outgoing_webhooks.adapters import PublicHttpSender
from app.modules.outgoing_webhooks.domain import Failure, Sent
from tests.public_web import Authority, Names, Site, client, drip, reply, web_server

URL = "https://hooks.test:{port}/in"


@pytest.fixture(scope="module")
def authority() -> Authority:
    return Authority()


def sender(site: Site, authority: Authority, *, leads_to: str = "127.0.0.1", deadline: float = 5.0) -> PublicHttpSender:
    http: PublicHttp = client(Names({"hooks.test": [leads_to]}), https=site, trust=authority.client_context())
    return PublicHttpSender(http, deadline_seconds=deadline)


@pytest.fixture
def site(authority: Authority) -> Iterator[Site]:
    with web_server(lambda _seen: reply(202), tls=authority.server_context("hooks.test")) as running:
        yield running


def send(with_: PublicHttpSender, port: int) -> Sent:
    return with_.send(URL.format(port=port), body=b"{}", headers={"Content-Type": "application/json"})


def test_an_answer_gives_its_status_and_no_failure(site: Site, authority: Authority) -> None:
    assert send(sender(site, authority), site.port) == Sent(202)


def test_an_endpoint_that_hangs_is_a_timeout(authority: Authority) -> None:
    hanging = drip(b"", b"")
    with web_server(lambda _seen: hanging, tls=authority.server_context("hooks.test")) as site:
        assert send(sender(site, authority, deadline=0.3), site.port) == Sent(None, Failure.TIMEOUT)


def test_a_certificate_for_another_host_is_a_certificate_failure(authority: Authority) -> None:
    with web_server(lambda _seen: reply(200), tls=authority.server_context("other.test")) as site:
        assert send(sender(site, authority), site.port) == Sent(None, Failure.CERTIFICATE)


def test_a_private_address_and_a_refused_connection_read_the_same(site: Site, authority: Authority) -> None:
    private = send(sender(site, authority, leads_to="10.0.0.9"), site.port)
    with web_server(lambda _seen: reply(200), tls=authority.server_context("hooks.test")) as gone:
        port = gone.port
    refused = send(sender(gone, authority), port)

    assert private == refused == Sent(None, Failure.UNREACHABLE)
