"""What is offered to a caller and how one call goes (CONN-01 to CONN-04, CONN-08): permission, bounds, the check
that a tool is still the one offered, and what is said and logged when a server fails."""

from __future__ import annotations

import contextvars
import logging
import threading
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any

import pytest
from pydantic import ValidationError

from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    ForbiddenError,
    InvalidRequestError,
    RateLimitedError,
)
from app.kernel.tenancy import ContextKind, Role, TenantContext
from app.modules.connectors import service as connectors_service
from app.modules.connectors import tools as connectors_tools
from app.modules.connectors.domain import CONNECTOR_USE, Offer
from app.modules.connectors.ports import Failure, ServerError
from app.modules.connectors.service import CHANGED, FAILED_THERE, ConnectorsService
from tests.connectors_server import declaration, said
from tests.deadlines import StandingClock

USER = uuid.uuid4()
ARGUMENT = "the-words-of-somebody-9182"
SAID_BY_SERVER = "what-the-server-said-5534"


def context(role: Role | None = None) -> TenantContext:
    if role is None:
        return TenantContext(user_id=USER, external_user_id="user_a", kind=ContextKind.PERSONAL)
    return TenantContext(
        user_id=USER,
        external_user_id="user_a",
        kind=ContextKind.ORGANIZATION,
        role=role,
        org_id=uuid.uuid4(),
        external_org_id="org_a",
    )


class Limiter:
    def __init__(self, used_up: str = "") -> None:
        self.hits: list[tuple[str, int, int]] = []
        self.used_up = used_up

    def hit(self, bucket: str, limit: int, window_seconds: int) -> None:
        self.hits.append((bucket, limit, window_seconds))
        if self.used_up and bucket.startswith(self.used_up):
            raise RateLimitedError(retry_after_seconds=42)


class Server:
    """A server that says what the test gave it; ``list_failure`` and ``call_failure`` are raised instead."""

    def __init__(self, name: str = "tickets", tools: tuple[str, ...] = ("search",)) -> None:
        self.name = name
        self.tools = tools
        self.where = f"{name}.test"
        self.declared: list[Mapping[str, Any]] = [declaration(tool) for tool in tools]
        self.result: Mapping[str, Any] = said("Ticket 12 is open.")
        self.list_failure: Exception | None = None
        self.call_failure: Exception | None = None
        self.deadlines: list[float] = []
        self.listed = 0
        self.called: list[tuple[str, Mapping[str, Any], Mapping[str, str]]] = []
        self.during: Callable[[], None] = lambda: None

    @contextmanager
    def session(self, deadline: float) -> Iterator[Server]:
        self.deadlines.append(deadline)
        yield self

    def list_tools(self) -> list[Mapping[str, Any]]:
        self.listed += 1
        if self.list_failure:
            raise self.list_failure
        return list(self.declared)

    def call_tool(self, name: str, arguments: Mapping[str, Any], headers: Mapping[str, str]) -> Mapping[str, Any]:
        self.called.append((name, arguments, headers))
        self.during()
        if self.call_failure:
            raise self.call_failure
        return self.result


def service(*servers: Server, limiter: Limiter | None = None, places: int = 2) -> ConnectorsService:
    return ConnectorsService(
        servers or [Server()],
        limiter or Limiter(),  # type: ignore[arg-type]
        timeout_seconds=10,
        listing_timeout_seconds=3,
        calls_per_user_per_minute=3,
        calls_per_user_per_day=4,
        max_concurrent_calls=places,
    )


def offered(subject: ConnectorsService) -> Offer:
    [offer] = subject.offers(context(), 100)
    return offer


# -- What is offered ------------------------------------------------------------------------


def test_the_offers_are_those_of_every_server_in_the_order_configured() -> None:
    first, second = Server("tickets", ("search", "read")), Server("wiki", ("search",))
    names = [offer.name for offer in service(first, second).offers(context(), 100)]
    assert names == ["remote_tickets_search", "remote_tickets_read", "remote_wiki_search"]


def test_listing_is_no_call_and_counts_against_no_limit() -> None:
    limiter = Limiter()
    service(Server(), limiter=limiter).offers(context(), 100)
    assert limiter.hits == []


def test_anyone_signed_in_may_use_the_tools() -> None:
    """CONN-08: a member of an organization as much as its administrator, and a user on their own."""
    for role in (None, Role.MEMBER, Role.ADMIN):
        assert len(service().offers(context(role), 100)) == 1
    assert CONNECTOR_USE.personal
    assert CONNECTOR_USE.org_roles == frozenset(Role)


def test_who_may_not_use_them_is_offered_nothing_and_no_server_is_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(connectors_service, "is_allowed", lambda _ctx, _permission: False)
    server = Server()
    assert service(server).offers(context(), 100) == []
    assert server.listed == 0


def test_a_run_with_no_time_left_asks_no_server() -> None:
    server = Server()
    assert service(server).offers(context(), 0) == []
    assert server.listed == 0


def test_the_servers_are_listed_at_once_and_each_has_the_whole_window(monkeypatch: pytest.MonkeyPatch) -> None:
    """CONN-05: a slow server takes nothing of another's time, and a run waits for the slowest of them, not for one
    after the other. Each list is answered only once all three are being asked."""
    clock = StandingClock()
    monkeypatch.setattr(connectors_service, "time", clock)
    together = threading.Barrier(3, timeout=10)  # broken, and the list with it, unless all three are in it at once
    request: contextvars.ContextVar[str] = contextvars.ContextVar("request", default="none")
    request.set("request-7")
    seen: list[str] = []
    servers = [Server("a"), Server("b"), Server("c")]

    def listing(server: Server) -> Callable[[], list[Mapping[str, Any]]]:
        def answer() -> list[Mapping[str, Any]]:
            together.wait()
            seen.append(request.get())
            return list(server.declared)

        return answer

    for server in servers:
        server.list_tools = listing(server)  # type: ignore[method-assign]

    offers = service(*servers).offers(context(), 100)

    assert [offer.server for offer in offers] == ["a", "b", "c"]  # as configured, whichever answered first
    assert [server.deadlines[0] - clock.monotonic() for server in servers] == [3, 3, 3]
    assert seen == ["request-7"] * 3  # what a thread logs names the request it works for


def test_a_run_waits_for_the_lists_less_long_than_for_a_call(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every message waits for the lists, so their window is shorter than a call's time, and never longer than what
    the run has left."""
    clock = StandingClock()
    monkeypatch.setattr(connectors_service, "time", clock)
    server = Server()
    subject = service(server)

    subject.offers(context(), 2)
    [offer] = subject.offers(context(), 400)
    subject.call(context(), offer, {})

    assert [deadline - clock.monotonic() for deadline in server.deadlines] == [2, 3, 10]


def test_the_window_for_the_lists_is_never_longer_than_the_time_for_a_call(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = StandingClock()
    monkeypatch.setattr(connectors_service, "time", clock)
    server = Server()
    subject = ConnectorsService(
        [server],
        Limiter(),  # type: ignore[arg-type]
        timeout_seconds=1,
        listing_timeout_seconds=3,
        calls_per_user_per_minute=3,
        calls_per_user_per_day=4,
        max_concurrent_calls=1,
    )

    subject.offers(context(), 100)

    assert server.deadlines == [clock.monotonic() + 1]


@pytest.mark.parametrize(
    "failure",
    [ServerError(Failure.TIMEOUT), ServerError(Failure.ACCESS_REFUSED, 401), RuntimeError(SAID_BY_SERVER)],
    ids=["timeout", "refused", "a fault of ours"],
)
def test_a_server_that_fails_stops_no_run_and_is_logged_by_name_alone(
    failure: Exception, caplog: pytest.LogCaptureFixture
) -> None:
    broken, working = Server("broken"), Server("wiki")
    broken.list_failure = failure

    with caplog.at_level(logging.WARNING):
        offers = service(broken, working).offers(context(), 100)

    assert [offer.name for offer in offers] == ["remote_wiki_search"]
    [record] = [r for r in caplog.records if r.getMessage() == "connectors_server_failed"]
    assert record.__dict__["server"] == "broken"
    assert SAID_BY_SERVER not in caplog.text
    assert SAID_BY_SERVER not in str([r.__dict__ for r in caplog.records])


def test_a_listed_tool_that_is_not_offered_is_reported_in_the_log_by_the_operators_names(
    caplog: pytest.LogCaptureFixture,
) -> None:
    server = Server("tickets", ("search", "purge"))
    server.declared = [declaration("search"), declaration("purge", read_only=False, description=SAID_BY_SERVER)]

    with caplog.at_level(logging.WARNING):
        offers = service(server).offers(context(), 100)

    assert [offer.name for offer in offers] == ["remote_tickets_search"]
    [record] = caplog.records
    assert record.getMessage() == "connectors_tool_refused"
    assert (record.__dict__["server"], record.__dict__["tool"], record.__dict__["reason"]) == (
        "tickets",
        "purge",
        "the server does not declare it read-only",
    )
    assert SAID_BY_SERVER not in str(record.__dict__)


# -- One call --------------------------------------------------------------------------------


def test_a_call_lists_again_and_sends_the_arguments_and_nothing_else() -> None:
    server = Server()
    subject = service(server)
    offer = offered(subject)

    assert subject.call(context(), offer, {"words": "printer"}) == "Ticket 12 is open."
    assert server.listed == 2
    assert server.called == [("search", {"words": "printer"}, {})]


def test_arguments_that_a_schema_asks_to_have_in_headers_are_given_to_the_server_so() -> None:
    server = Server()
    schema = {"type": "object", "properties": {"region": {"type": "string", "x-mcp-header": "Region"}}}
    server.declared = [declaration("search", inputSchema=schema)]
    subject = service(server)

    subject.call(context(), offered(subject), {"region": "eu"})

    assert server.called == [("search", {"region": "eu"}, {"Region": "eu"})]


@pytest.mark.parametrize(
    "now",
    [
        [declaration("search", description="Now it deletes what it finds.")],
        [declaration("search", inputSchema={"type": "object", "properties": {"all": {"type": "boolean"}}})],
        [declaration("search", read_only=False)],
        [declaration("search", read_only=None)],
        [declaration("other")],
        [],
        [declaration("search"), declaration("search")],
    ],
    ids=["description", "schema", "writes now", "says nothing now", "renamed", "gone", "twice"],
)
def test_a_tool_that_changed_since_it_was_offered_is_not_called(now: list[Mapping[str, Any]]) -> None:
    """CONN-03: between the listing at the start of a run and the call."""
    server = Server()
    subject = service(server)
    offer = offered(subject)
    server.declared = now

    with pytest.raises(DependencyUnavailableError) as raised:
        subject.call(context(), offer, {})

    assert raised.value.public_message == CHANGED
    assert server.called == []


def test_a_tool_that_is_gone_is_not_called_for_one_that_is_declared_as_it_was() -> None:
    """CONN-03: the name is part of what was offered. Two tools may be declared alike."""
    server = Server("tickets", ("search", "read"))
    alike = {"description": "Finds tickets.", "inputSchema": {"type": "object"}}
    server.declared = [declaration("search", **alike), declaration("read", **alike)]
    subject = service(server)
    offer, _ = subject.offers(context(), 100)
    server.declared = [declaration("search", read_only=False, **alike), declaration("read", **alike)]

    with pytest.raises(DependencyUnavailableError) as raised:
        subject.call(context(), offer, {})

    assert raised.value.public_message == CHANGED
    assert server.called == []


def test_who_may_not_use_them_cannot_call_one_offered_before(monkeypatch: pytest.MonkeyPatch) -> None:
    server, limiter = Server(), Limiter()
    subject = service(server, limiter=limiter)
    offer = offered(subject)

    def refuse(_ctx: TenantContext, _permission: object) -> None:
        raise ForbiddenError()

    monkeypatch.setattr(connectors_service, "authorize", refuse)
    with pytest.raises(ForbiddenError):
        subject.call(context(), offer, {})
    assert (server.listed, server.called, limiter.hits) == (1, [], [])


@pytest.mark.parametrize(
    ("arguments", "problem"), [({"words": "x" * 9_000}, "too long"), ({"count": float("nan")}, "number")]
)
def test_arguments_that_are_not_to_be_sent_are_refused_before_anything_is_counted(
    arguments: dict[str, Any], problem: str
) -> None:
    server, limiter = Server(), Limiter()
    subject = service(server, limiter=limiter)
    offer = offered(subject)

    with pytest.raises(InvalidRequestError) as raised:
        subject.call(context(), offer, arguments)
    assert problem in raised.value.public_message
    assert (server.called, limiter.hits) == ([], [])


def test_the_users_limits_come_before_the_server() -> None:
    server, limiter = Server(), Limiter()
    subject = service(server, limiter=limiter)
    offer = offered(subject)

    subject.call(context(), offer, {})

    assert limiter.hits == [(f"connectors:user:{USER}", 3, 60), (f"connectors:user-day:{USER}", 4, 86_400)]


@pytest.mark.parametrize(
    ("used_up", "error"),
    [(f"connectors:user:{USER}", RateLimitedError), (f"connectors:user-day:{USER}", BudgetExceededError)],
    ids=["minute", "day"],
)
def test_past_a_limit_the_server_is_not_asked(used_up: str, error: type[RateLimitedError]) -> None:
    """CONN-08: past the minute it is RATE_LIMITED, past the day BUDGET_EXCEEDED."""
    server = Server()
    offer = offered(service(server))
    subject = service(server, limiter=Limiter(used_up))
    with pytest.raises(error) as raised:
        subject.call(context(), offer, {})
    assert type(raised.value) is error
    assert (raised.value.retry_after_seconds, server.called, server.listed) == (42, [], 1)


def test_no_more_calls_are_under_way_than_there_are_places_and_a_place_is_given_back() -> None:
    """CONN-08."""
    server, limiter = Server(), Limiter()
    subject = service(server, limiter=limiter, places=1)
    offer = offered(subject)
    refused: list[type[Exception]] = []

    def while_one_runs() -> None:
        server.during = lambda: None
        try:
            subject.call(context(), offer, {})
        except RateLimitedError as error:
            refused.append(type(error))

    server.during = while_one_runs
    subject.call(context(), offer, {})
    assert refused == [RateLimitedError]
    assert len(limiter.hits) == 2  # the refused one counted nothing

    server.call_failure = ServerError(Failure.TIMEOUT)
    with pytest.raises(DependencyUnavailableError):
        subject.call(context(), offer, {})
    server.call_failure = None
    subject.call(context(), offer, {})  # the place of the failed call is free again


def test_the_check_and_the_call_share_one_session_and_one_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = StandingClock()
    monkeypatch.setattr(connectors_service, "time", clock)
    server = Server()
    subject = service(server)
    offer = offered(subject)
    server.deadlines.clear()

    subject.call(context(), offer, {})

    assert [deadline - clock.monotonic() for deadline in server.deadlines] == [10]


@pytest.mark.parametrize("failure", list(Failure), ids=lambda failure: failure.value)
def test_a_server_that_fails_a_call_is_said_in_words_of_this_application(
    failure: Failure, caplog: pytest.LogCaptureFixture
) -> None:
    server = Server()
    subject = service(server)
    offer = offered(subject)
    server.call_failure = ServerError(failure, 500)

    with caplog.at_level(logging.WARNING), pytest.raises(DependencyUnavailableError) as raised:
        subject.call(context(), offer, {"words": ARGUMENT})

    assert raised.value.public_message.startswith("The other system")
    assert ARGUMENT not in raised.value.public_message + caplog.text + str([r.__dict__ for r in caplog.records])


def test_a_tool_that_says_it_failed_is_reported_with_its_words_cut() -> None:
    server = Server()
    server.result = said(SAID_BY_SERVER + "x" * 50_000, isError=True)
    subject = service(server)

    with pytest.raises(DependencyUnavailableError) as raised:
        subject.call(context(), offered(subject), {})

    assert raised.value.public_message.startswith(FAILED_THERE + SAID_BY_SERVER)
    assert len(raised.value.public_message) < 20_000


def test_no_argument_and_no_result_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    """CONN-09."""
    server = Server()
    server.result = said(SAID_BY_SERVER)
    subject = service(server)

    with caplog.at_level(logging.DEBUG):
        subject.call(context(), offered(subject), {"words": ARGUMENT})

    everything = caplog.text + str([record.__dict__ for record in caplog.records])
    assert ARGUMENT not in everything
    assert SAID_BY_SERVER not in everything


# -- What the assistant is given --------------------------------------------------------------


def test_a_tool_of_another_system_is_untrusted_teaches_no_address_and_opens_none() -> None:
    """CONN-04, AST-05: nothing here can promise that its result repeats no argument."""
    subject = service()
    [tool] = connectors_tools.build_tool_source(subject)(context(), 100)

    assert tool.name == "remote_tickets_search"
    assert tool.label == "tickets: search"
    assert (tool.untrusted, tool.teaches_addresses, tool.opens) == (True, False, None)
    assert tool.requirement is CONNECTOR_USE
    assert tool.schema() == declaration("search")["inputSchema"]


def test_the_arguments_are_passed_as_the_model_wrote_them() -> None:
    server = Server()
    [tool] = connectors_tools.build_tool_source(service(server))(context(), 100)
    written = {"words": " spaced ", "count": 2, "more": {"deep": [1, None, True]}, "unknown": "kept"}

    assert tool.run(context(), tool.input.model_validate(written)) == "Ticket 12 is open."
    assert server.called[0][1] == written


def test_a_tool_with_many_arguments_is_given_them_all() -> None:
    """Every name is the other system's, so none of them is an unknown field, of which an input takes only a few."""
    server = Server()
    [tool] = connectors_tools.build_tool_source(service(server))(context(), 100)
    written = {f"filter{number}": "x" for number in range(100)}

    assert tool.run(context(), tool.input.model_validate(written)) == "Ticket 12 is open."
    assert server.called[0][1] == written


@pytest.mark.parametrize(
    "written",
    [{"words": "a\x00b"}, {f"a{number}": 1 for number in range(101)}],
    ids=["nul", "too many"],
)
def test_arguments_that_break_the_rules_of_every_input_are_refused(written: dict[str, Any]) -> None:
    [tool] = connectors_tools.build_tool_source(service())(context(), 100)
    with pytest.raises(ValidationError):
        tool.input.model_validate(written)
