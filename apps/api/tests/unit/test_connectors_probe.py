"""The diagnostics check of the connectors (CONN-10): what an operator is told of each server, from the servers'
answers alone. It calls no tool."""

from __future__ import annotations

import pytest

from app.kernel.diagnostics import IntegrationInfo, IntegrationKey, IntegrationMode, Outcome
from app.modules.connectors import service as connectors_service
from app.modules.connectors.ports import Failure, ServerError
from app.modules.connectors.probe import ConnectorsProbe
from tests.connectors_server import declaration
from tests.deadlines import StandingClock
from tests.unit.test_connectors_service import SAID_BY_SERVER, Limiter, Server, context, service

INFO = IntegrationInfo(IntegrationKey.CONNECTORS, "Tools of other systems", IntegrationMode.SANDBOX, ())


def checked(*servers: Server, limiter: Limiter | None = None) -> tuple[Outcome, str]:
    verdict = ConnectorsProbe(INFO, service(*servers, limiter=limiter)).check(context())
    return verdict.outcome, verdict.summary


def test_it_passes_when_every_server_answers_and_offers_every_listed_tool() -> None:
    tickets, wiki = Server("tickets", ("search", "read")), Server("wiki")
    limiter = Limiter()

    assert checked(tickets, wiki, limiter=limiter) == (
        Outcome.PASSED,
        "tickets answers and offers search, read. wiki answers and offers search.",
    )
    assert tickets.called == wiki.called == []
    assert limiter.hits == []  # listing is no call


def test_a_listed_tool_that_is_not_offered_fails_it_with_the_reason_in_words_of_this_application() -> None:
    server = Server("tickets", ("search", "purge", "gone"))
    server.declared = [declaration("search"), declaration("purge", read_only=False, description=SAID_BY_SERVER)]

    assert checked(server) == (
        Outcome.FAILED,
        "tickets answers and offers search. Not offered: purge, as the server does not declare it read-only; "
        "gone, as the server does not offer it.",
    )
    assert server.called == []


def test_a_server_that_does_not_answer_fails_it_and_the_others_are_still_asked() -> None:
    refused, broken, wiki = Server("tickets"), Server("files"), Server("wiki")
    refused.list_failure = ServerError(Failure.ACCESS_REFUSED, 401)
    broken.list_failure = RuntimeError(SAID_BY_SERVER)

    assert checked(refused, broken, wiki) == (
        Outcome.FAILED,
        "tickets does not answer: access refused (HTTP 401). files does not answer: unreadable. "
        "wiki answers and offers search.",
    )


def test_a_server_of_which_nothing_listed_is_offered_says_so() -> None:
    server = Server("tickets")
    server.declared = []

    assert checked(server) == (
        Outcome.FAILED,
        "tickets answers and offers no listed tool. Not offered: search, as the server does not offer it.",
    )


def test_it_waits_for_a_server_no_longer_than_a_run_does(monkeypatch: pytest.MonkeyPatch) -> None:
    """Or it would say that a server offers tools which no run is patient enough to get."""
    clock = StandingClock()
    monkeypatch.setattr(connectors_service, "time", clock)
    server = Server()

    checked(server)

    assert server.deadlines == [clock.monotonic() + 3]
