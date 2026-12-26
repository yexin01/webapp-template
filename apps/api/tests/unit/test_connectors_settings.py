"""Configuration of the tools of other systems (CONN-06): what startup refuses, and what a mode builds. Nothing here
asks a server."""

from __future__ import annotations

import base64
import json
from types import SimpleNamespace
from typing import Any

import pytest

from app.kernel.infrastructure.config import ConfigError, Mode
from app.modules.connectors.adapters import BuiltInServer, HttpToolServer
from app.modules.connectors.module import ConnectorsModule, build_connectors, describe
from app.modules.connectors.settings import configured_servers
from tests.conftest import make_settings

TOKEN = "token-not-a-real-one-1234"
TICKETS = {"name": "tickets", "url": "https://tickets.example.com/mcp", "tools": ["search_tickets"]}


def servers(*entries: Any) -> str:
    return json.dumps(list(entries))


def settings(mode: str = "sandbox", listed: str | None = None, **more: Any) -> Any:
    return make_settings(
        connectors_mode=mode, connectors_servers=servers(TICKETS) if listed is None else listed, **more
    )


def build(configured: Any, **overrides: Any) -> ConnectorsModule:
    return build_connectors(configured, SimpleNamespace(rate_limiter=None), overrides)  # type: ignore[arg-type]


def refusal(**values: Any) -> str:
    with pytest.raises(ConfigError) as refused:
        make_settings(**values)
    return str(refused.value)


def test_the_default_is_the_mock_which_needs_nothing_and_opens_no_connection() -> None:
    """CONN-07, ENV-02: a clone works without a server."""
    configured = make_settings()
    assert configured.connectors_mode is Mode.MOCK
    module = build(configured)
    [server] = module.service._servers.values()
    assert isinstance(server, BuiltInServer)
    assert module.contribution.closers == []
    assert len(module.contribution.model_tool_sources) == 1


def test_mock_mode_asks_no_configured_server() -> None:
    module = build(settings("mock"))
    assert [type(server) for server in module.service._servers.values()] == [BuiltInServer]


def test_a_disabled_module_offers_nothing_and_asks_no_server() -> None:
    module = build(settings("disabled"))
    assert module.service._servers == {}
    assert module.contribution.model_tool_sources == []
    assert describe(settings("disabled")).details == ("Disabled: no server is asked",)


@pytest.mark.parametrize("mode", [Mode.SANDBOX, Mode.LIVE])
def test_the_configured_servers_are_built_with_their_tools_and_tokens(mode: Mode) -> None:
    checked = settings(
        "sandbox",
        servers(TICKETS, {"name": "wiki", "url": "http://127.0.0.1:4600/", "tools": ["find.page", "Read-page"]}),
        connectors_tokens=json.dumps({"tickets": TOKEN}),
    )
    configured = checked.model_copy(update={"connectors_mode": mode})  # live is only accepted in production
    tickets, wiki = configured_servers(configured)
    assert (tickets.name, tickets.tools, tickets.token) == ("tickets", ("search_tickets",), TOKEN)
    assert (wiki.name, wiki.tools, wiki.token) == ("wiki", ("find.page", "Read-page"), "")
    assert TOKEN not in repr(tickets)
    built = list(build(configured).service._servers.values())
    assert all(isinstance(server, HttpToolServer) for server in built)
    assert [server.where for server in built] == ["tickets.example.com", "127.0.0.1:4600"]


def test_what_the_operator_reads_holds_the_hosts_and_tools_and_no_token_or_path() -> None:
    configured = settings(connectors_tokens=json.dumps({"tickets": TOKEN}))
    info = describe(configured)
    assert info.details[0] == "tickets (tickets.example.com): search_tickets"
    assert info.details[1] == "Limits: 10/min and 200/day per user, 10 s a call, 3 s for the lists of tools"
    assert TOKEN not in str(info)
    assert "/mcp" not in str(info)


@pytest.mark.parametrize("mode", ["sandbox", "live"])
@pytest.mark.parametrize("listed", ["", "  "])
def test_a_mode_that_asks_servers_needs_them_named(mode: str, listed: str) -> None:
    assert "CONNECTORS_SERVERS is required when CONNECTORS_MODE is sandbox or live" in refusal(
        connectors_mode=mode, connectors_servers=listed
    )


@pytest.mark.parametrize(
    "listed",
    [
        "not json",
        "{}",
        "[]",
        '"tickets"',
        "[" * 100_000,
        json.dumps([TICKETS | {"name": f"s{number}"} for number in range(6)]),
    ],
    ids=["text", "object", "empty", "string", "deep", "six servers"],
)
def test_a_value_that_is_no_list_of_one_to_five_servers_is_refused(listed: str) -> None:
    assert "CONNECTORS_SERVERS must be a JSON list" in refusal(connectors_mode="sandbox", connectors_servers=listed)


@pytest.mark.parametrize(
    ("entry", "wrong"),
    [
        ("tickets", 'must have "name", "url" and "tools"'),
        ({"name": "a", "url": "https://a.test"}, 'must have "name", "url" and "tools"'),
        (TICKETS | {"token": "x"}, "and nothing else"),
        (TICKETS | {"name": "My_Server"}, "has a name"),
        (TICKETS | {"name": "a_b"}, "has a name"),
        (TICKETS | {"name": "9a"}, "has a name"),
        (TICKETS | {"name": "a" * 17}, "has a name"),
        (TICKETS | {"name": 5}, "has a name"),
        (TICKETS | {"url": "tickets.example.com/mcp"}, "has a url"),
        (TICKETS | {"url": "ftp://tickets.example.com/"}, "has a url"),
        (TICKETS | {"url": "https://user:pass@tickets.example.com/"}, "has a url"),
        (TICKETS | {"url": "https://tickets.example.com/mcp?key=1"}, "has a url"),
        (TICKETS | {"url": "https://tickets.example.com/mcp#a"}, "has a url"),
        (TICKETS | {"url": "https://tickets.example.com/a b"}, "has a url"),
        (TICKETS | {"url": "https://tïckets.example.com/"}, "has a url"),
        (TICKETS | {"url": "https://tickets.example.com:0/"}, "has a url"),
        (TICKETS | {"url": "https://tickets.example.com:99999/"}, "has a url"),
        (TICKETS | {"url": "https://[not-an-address]/"}, "has a url"),
        (TICKETS | {"url": "https://tickets.example.com\\mcp"}, "has a url"),
        (TICKETS | {"url": "https://tickets.example.com/a%2e%2e"}, "has a url"),
        (TICKETS | {"url": "https://tickets!.example.com/"}, "has a url"),
        (TICKETS | {"url": 5}, "has a url"),
        (TICKETS | {"tools": []}, 'has "tools"'),
        (TICKETS | {"tools": "search"}, 'has "tools"'),
        (TICKETS | {"tools": ["two words"]}, 'has "tools"'),
        (TICKETS | {"tools": ["a", "a"]}, 'has "tools"'),
        (TICKETS | {"tools": [f"t{number}" for number in range(21)]}, 'has "tools"'),
    ],
)
def test_a_server_that_is_not_described_as_asked_is_refused_by_its_place_in_the_list(entry: Any, wrong: str) -> None:
    message = refusal(connectors_mode="sandbox", connectors_servers=servers(entry))
    assert "CONNECTORS_SERVERS: server 1" in message
    assert wrong in message


def test_two_servers_with_one_name_and_too_many_tools_together_are_refused() -> None:
    message = refusal(connectors_mode="sandbox", connectors_servers=servers(TICKETS, TICKETS))
    assert "two servers have the same name" in message
    many = [TICKETS | {"name": name, "tools": [f"t{number}" for number in range(11)]} for name in ("a", "b")]
    assert "at most 20 tools" in refusal(connectors_mode="sandbox", connectors_servers=servers(*many))


@pytest.mark.parametrize(
    "tokens",
    [
        "not json",
        "[]",
        json.dumps({"tickets": 5}),
        json.dumps({"tickets": "two words"}),
        json.dumps({"tickets": "line\nbreak"}),
        json.dumps({"tickets": ""}),
        json.dumps({"tickets": "clé"}),
        json.dumps({"tickets": "x" * 4_097}),
    ],
)
def test_tokens_that_cannot_go_in_a_header_are_refused_without_being_echoed(tokens: str) -> None:
    message = refusal(connectors_mode="sandbox", connectors_servers=servers(TICKETS), connectors_tokens=tokens)
    assert "CONNECTORS_TOKENS must be a JSON object" in message
    assert tokens not in message


@pytest.mark.parametrize("listed", [servers(TICKETS), ""])
def test_a_token_for_no_server_is_refused_without_naming_its_value(listed: str) -> None:
    """A token under a misspelled name would leave its server without one, unnoticed."""
    message = refusal(connectors_mode="mock", connectors_servers=listed, connectors_tokens=json.dumps({"wiki": TOKEN}))
    assert "CONNECTORS_TOKENS names a server that CONNECTORS_SERVERS does not list" in message
    assert TOKEN not in message


def test_what_is_set_is_checked_in_every_mode() -> None:
    """So that a mistake shows before the mode is changed, not after."""
    assert "server 1" in refusal(connectors_mode="mock", connectors_servers=servers({"name": "x"}))


@pytest.mark.parametrize("app_env", ["preview", "production"])
def test_http_is_refused_outside_local_use(app_env: str) -> None:
    plain = servers(TICKETS | {"url": "http://127.0.0.1:4600/mcp"})
    with pytest.raises(ConfigError, match="CONNECTORS_SERVERS: a url is https"):
        make_settings(app_env=app_env, connectors_mode="sandbox", connectors_servers=plain)


@pytest.mark.parametrize(
    "url",
    [
        "http://tickets.example.com/mcp",
        "http://10.0.0.1/mcp",
        "http://127.0.0.1.example.com/mcp",
        # One rule for every provider's address (``provider_address``): an IPv4 address written as an IPv6 one is not
        # this machine, on every release of Python alike.
        "http://[::ffff:127.0.0.1]:4600/mcp",
    ],
)
def test_http_is_refused_for_a_server_elsewhere_even_locally(url: str) -> None:
    with pytest.raises(ConfigError, match="a url is https"):
        make_settings(app_env="local", connectors_mode="sandbox", connectors_servers=servers(TICKETS | {"url": url}))


LOCAL = {
    "app_env": "local",
    "clerk_publishable_key": "pk_test_" + base64.b64encode(b"example.clerk.accounts.dev$").decode(),
    "clerk_secret_key": "sk_test_" + "c" * 30,
}


@pytest.mark.parametrize("environment", [{}, LOCAL], ids=["test", "local"])
@pytest.mark.parametrize("url", ["http://localhost:4600/mcp", "http://127.0.0.1:4600/mcp", "http://[::1]:4600/mcp"])
def test_http_is_accepted_for_a_server_on_this_machine_in_local_use(url: str, environment: dict[str, str]) -> None:
    configured = make_settings(
        connectors_mode="sandbox", connectors_servers=servers(TICKETS | {"url": url}), **environment
    )
    assert configured_servers(configured)[0].url == url


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("connectors_timeout_seconds", 0),
        ("connectors_timeout_seconds", 31),
        ("connectors_listing_timeout_seconds", 0),
        ("connectors_listing_timeout_seconds", 31),
        ("connectors_calls_per_user_per_minute", 0),
        ("connectors_calls_per_user_per_day", 0),
        ("connectors_max_concurrent_calls", 0),
        ("connectors_max_concurrent_calls", 17),
    ],
)
def test_the_bounds_have_limits(name: str, value: int) -> None:
    assert name.upper() in refusal(**{name: value})


def test_a_mock_is_refused_in_production() -> None:
    assert "CONNECTORS_MODE" in refusal(app_env="production", connectors_mode="mock")
