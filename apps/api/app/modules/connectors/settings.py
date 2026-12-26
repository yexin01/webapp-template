"""Configuration of the tools of other systems (CONN-06): the mode, the servers with the tools the assistant may
use of each, their tokens, and the bounds on cost.

The servers are settings, never a table: nothing a user types adds one.
"""

from __future__ import annotations

import ipaddress
import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, SecretStr

from app.kernel.infrastructure.config import AppEnv, CoreSettings, Mode, mode_problems, secret
from app.kernel.infrastructure.reservations import Reservation

MAX_SERVERS = 5
MAX_LISTED_TOOLS = 20  # over all servers: the model is told of each, in every run
# A server's name is part of its tools' names, with an underscore after it: so it holds none.
_SERVER_NAME = re.compile(r"[a-z][a-z0-9]{0,15}")
_TOOL_NAME = re.compile(r"[A-Za-z0-9_.\-]{1,128}")  # the characters the protocol recommends
_TOKEN = re.compile(r"[!-~]{1,4096}")  # it goes into a header
_HOST = re.compile(r"[a-z0-9_]([a-z0-9_.\-]*[a-z0-9_])?")
_SHAPE = 'a JSON list of {"name": "tickets", "url": "https://host/path", "tools": ["search_tickets"]}'


class ConnectorsSettings(BaseModel):
    connectors_mode: Mode = Mode.MOCK
    connectors_servers: str | None = None
    connectors_tokens: SecretStr | None = None
    # For one call, its check of the tool included.
    connectors_timeout_seconds: float = Field(default=10.0, gt=0, le=30)
    # What a run waits for the servers' lists of tools, before it goes on without those of a server that is not done:
    # every message waits for it, so it is short. Never more than the time for a call.
    connectors_listing_timeout_seconds: float = Field(default=3.0, gt=0, le=30)
    connectors_calls_per_user_per_minute: int = Field(default=10, ge=1, le=600)
    connectors_calls_per_user_per_day: int = Field(default=200, ge=1, le=1_000_000)
    # Calls in flight at once per API instance.
    connectors_max_concurrent_calls: int = Field(default=4, ge=1, le=16)


@dataclass(frozen=True)
class ConfiguredServer:
    name: str
    url: str
    tools: tuple[str, ...]
    token: str = field(default="", repr=False)


def configured_servers(s: ConnectorsSettings) -> list[ConfiguredServer]:
    """The servers of a configuration that ``connectors_problems`` accepted."""
    return _read(s)[0]


def connectors_problems(s: ConnectorsSettings, core: CoreSettings) -> list[str]:
    """Names of variables and what is wrong with them, never their values."""
    problems = mode_problems("CONNECTORS_MODE", s.connectors_mode, core.app_env)
    servers, wrong = _read(s)
    problems += wrong
    if s.connectors_mode in (Mode.SANDBOX, Mode.LIVE) and not (s.connectors_servers or "").strip():
        problems.append("CONNECTORS_SERVERS is required when CONNECTORS_MODE is sandbox or live")
    local = core.app_env in (AppEnv.LOCAL, AppEnv.TEST)
    if any(_is_plain(server.url) and not (local and _is_loopback(server.url)) for server in servers):
        problems.append(
            "CONNECTORS_SERVERS: a url is https; http is only for a server on this machine (localhost, 127.0.0.1) "
            "when APP_ENV is local or test"
        )
    return problems


def connectors_reservations(s: ConnectorsSettings) -> list[Reservation]:
    """The request threads the calls may hold: none, as the reason says."""
    return [
        Reservation(
            "CONNECTORS_MAX_CONCURRENT_CALLS",
            0,
            "a tool of another system is called on the thread its caller already has, a run's own",
        )
    ]


def _read(s: ConnectorsSettings) -> tuple[list[ConfiguredServer], list[str]]:
    written = (s.connectors_servers or "").strip()
    tokens, problems = _tokens(secret(s.connectors_tokens).strip())
    if not written:
        if tokens:
            problems.append("CONNECTORS_TOKENS names a server that CONNECTORS_SERVERS does not list")
        return [], problems
    entries = _json(written)
    if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_SERVERS:
        return [], [*problems, f"CONNECTORS_SERVERS must be {_SHAPE}, of 1 to {MAX_SERVERS} servers"]
    servers: list[ConfiguredServer] = []
    for index, entry in enumerate(entries, start=1):
        wrong = _entry_problem(entry)
        if wrong:
            problems.append(f"CONNECTORS_SERVERS: server {index} {wrong}")
            continue
        servers.append(
            ConfiguredServer(entry["name"], entry["url"], tuple(entry["tools"]), tokens.get(entry["name"], ""))
        )
    names = [server.name for server in servers]
    if len(set(names)) != len(names):
        problems.append("CONNECTORS_SERVERS: two servers have the same name")
    if sum(len(server.tools) for server in servers) > MAX_LISTED_TOOLS:
        problems.append(f"CONNECTORS_SERVERS: at most {MAX_LISTED_TOOLS} tools in all servers together")
    if len(servers) == len(entries) and set(tokens) - set(names):
        problems.append("CONNECTORS_TOKENS names a server that CONNECTORS_SERVERS does not list")
    return servers, problems


def _tokens(written: str) -> tuple[dict[str, str], list[str]]:
    if not written:
        return {}, []
    value = _json(written)
    if not isinstance(value, dict) or not all(
        isinstance(token, str) and _TOKEN.fullmatch(token) for token in value.values()
    ):
        return {}, [
            'CONNECTORS_TOKENS must be a JSON object {"server name": "token"}, each token printable ASCII '
            "without spaces"
        ]
    return value, []


def _entry_problem(entry: object) -> str | None:
    if not isinstance(entry, dict) or set(entry) != {"name", "url", "tools"}:
        return 'must have "name", "url" and "tools", and nothing else'
    name, url, tools = entry["name"], entry["url"], entry["tools"]
    if not isinstance(name, str) or not _SERVER_NAME.fullmatch(name):
        return "has a name that is not 1 to 16 lower-case letters and digits, the first a letter"
    if not isinstance(url, str) or not _is_url(url):
        return "has a url that is not http(s)://host[:port][/path], without user, query or fragment"
    if (
        not isinstance(tools, list)
        or not 1 <= len(tools) <= MAX_LISTED_TOOLS
        or not all(isinstance(tool, str) and _TOOL_NAME.fullmatch(tool) for tool in tools)
        or len(set(tools)) != len(tools)
    ):
        return f'has "tools" that is not a list of 1 to {MAX_LISTED_TOOLS} different tool names'
    return None


def _json(written: str) -> Any:
    try:
        return json.loads(written)
    except (ValueError, RecursionError):
        return None


def _is_url(url: str) -> bool:
    if not url.isascii() or not url.isprintable() or any(c in url for c in " ?#@\\%"):
        return False
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    host = parts.hostname or ""
    if parts.scheme not in ("http", "https") or port == 0:
        return False
    if ":" in host:
        try:
            ipaddress.IPv6Address(host)
        except ValueError:
            return False
        return True
    return bool(_HOST.fullmatch(host))


def _is_plain(url: str) -> bool:
    return urlsplit(url).scheme == "http"


def _is_loopback(url: str) -> bool:
    host = urlsplit(url).hostname or ""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
