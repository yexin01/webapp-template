"""Reranking configuration (DEC-018, RRK-01): the mode, the provider, its key, model and address, and the bounds on
cost."""

from __future__ import annotations

import ipaddress
from enum import StrEnum
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, SecretStr

from app.kernel.infrastructure.config import AppEnv, CoreSettings, Mode, mode_problems, secret
from app.kernel.infrastructure.reservations import Reservation


class RerankProviderName(StrEnum):
    COHERE = "cohere"
    VOYAGE = "voyage"
    JINA = "jina"
    COMPATIBLE = "compatible"  # a server of one's own that takes the same request, at RERANK_BASE_URL


# The model each hosted provider is asked for where RERANK_MODEL names none: the one its documentation named as its
# current, general one on 2026-12-25 (the adapters name the pages). A server of one's own serves the model it was
# started with, so there is none to guess.
_MODELS: dict[RerankProviderName, str] = {
    RerankProviderName.COHERE: "rerank-v5.0-pro",
    RerankProviderName.VOYAGE: "rerank-3",
    RerankProviderName.JINA: "jina-reranker-v3.5",
}
# This machine, as an address: every address of 127.0.0.0/8, and ::1 alone.
_LOOPBACK_V4 = ipaddress.IPv4Network("127.0.0.0/8")
_LOOPBACK_V6 = ipaddress.IPv6Address("::1")


class RerankSettings(BaseModel):
    rerank_mode: Mode = Mode.MOCK
    rerank_provider: RerankProviderName = RerankProviderName.COHERE
    rerank_api_key: SecretStr | None = None  # optional for a server of one's own
    rerank_model: str | None = Field(default=None, max_length=200)
    # In place of the provider's own address, without the provider's path: a gateway, a regional endpoint, or the
    # server of one's own, which has no other.
    rerank_base_url: str | None = None
    # For all attempts of one call together. Not a hard bound: looking the provider's name up, and waits to connect and
    # for the answer that add up, can pass it (adapters/http.py).
    rerank_timeout_seconds: float = Field(default=10.0, gt=0, le=30)
    # What is sent of each document, from its start. A provider cuts or refuses what its model cannot read.
    rerank_max_document_characters: int = Field(default=4_000, ge=100, le=32_000)
    rerank_calls_per_user_per_minute: int = Field(default=60, ge=1, le=6_000)
    rerank_calls_per_user_per_day: int = Field(default=2_000, ge=1, le=1_000_000)
    rerank_calls_global_per_day: int = Field(default=20_000, ge=1, le=10_000_000)
    # Calls to the provider in flight at once per API instance, whoever makes them.
    rerank_max_concurrent_calls: int = Field(default=4, ge=1, le=16)
    # pack:rag:start
    # Whether a search of the knowledge base may ask for the reranker's order of its first candidates (RRK-05). False
    # turns only that off: the route and other modules still rerank.
    rerank_knowledge: bool = True

    @property
    def reranks_knowledge(self) -> bool:
        """Whether the knowledge base is given the reranker: only where one is set up (``sandbox`` or ``live``) and
        ``RERANK_KNOWLEDGE`` is not false. The mock shows reranking on its own page and route: it never changes what
        another feature answers."""
        return self.rerank_knowledge and self.rerank_mode in (Mode.SANDBOX, Mode.LIVE)

    # pack:rag:end


def model_of(s: RerankSettings) -> str:
    """The model that is asked for: RERANK_MODEL, else the provider's current one; "" where a server of one's own
    chooses it."""
    return s.rerank_model or _MODELS.get(s.rerank_provider, "")


def rerank_problems(s: RerankSettings, core: CoreSettings) -> list[str]:
    # disabled is valid everywhere, and reads nothing else: an application that never reranks needs no key.
    problems = mode_problems("RERANK_MODE", s.rerank_mode, core.app_env)
    if s.rerank_mode is Mode.DISABLED:
        return problems
    compatible = s.rerank_provider is RerankProviderName.COMPATIBLE
    key = secret(s.rerank_api_key)
    if s.rerank_mode in (Mode.SANDBOX, Mode.LIVE):
        if not key and not compatible:  # a server of one's own may ask for none
            problems.append("RERANK_API_KEY is required when RERANK_MODE is sandbox or live")
        if not s.rerank_base_url and compatible:
            problems.append("RERANK_BASE_URL is required when RERANK_PROVIDER is compatible")
    # A key goes in a header: a space or a line break would be refused there, with the key in the error.
    if not all("!" <= char <= "~" for char in key):
        problems.append("RERANK_API_KEY must be printable ASCII without spaces or line breaks")
    # Neither value is repeated: an address can hold a key of its own.
    if s.rerank_base_url and not _is_provider_address(s.rerank_base_url, core.app_env):
        problems.append(
            "RERANK_BASE_URL must be an https URL without credentials, query or fragment; http is accepted only to "
            "this machine (localhost, 127.0.0.0/8 or [::1]), and only when APP_ENV is local or test"
        )
    return problems


def _is_provider_address(url: str, app_env: AppEnv) -> bool:
    """Whether the key, a query and documents may be sent to ``url``: never in the clear over a network.

    The adapters hold the same rule (``adapters/http.py``, ``may_be_sent``), which this file may not import
    (docs/architecture.md, Module anatomy): the two functions below are copies of theirs, and a test holds the copies
    to the same text. Here ``http`` is also bound to development: a deployment has no reranker on its own machine.
    """
    found = _scheme_and_host(url)
    if found is None:
        return False
    scheme, host = found
    if scheme == "https":
        return True
    return scheme == "http" and app_env in (AppEnv.LOCAL, AppEnv.TEST) and _is_this_machine(host)


def _scheme_and_host(url: str) -> tuple[str, str] | None:
    """The scheme and the host of ``url``, in lower case, when it is written in printable ASCII without a space, has
    no query and no fragment, and its authority is nothing but a host and an optional port; ``None`` for any other
    address.

    The characters are checked before the address is parsed, and the authority is compared with the host and the port
    that were read from it, so that the answer does not depend on what an interpreter makes of a malformed address:
    ``urlsplit`` drops a tab and a line break from inside one, drops a space before it since Python 3.11.4 only, and
    ``http://[::1].example.com`` has the host ``::1`` to Python 3.12.7 and is no address at all to 3.12.13. Here each
    is none on every release. Credentials, a port that is no plain number and an empty port are refused the same way.
    A name in another script is written in its ASCII form (``xn--``).
    """
    if not all("!" <= char <= "~" for char in url) or "?" in url or "#" in url:
        return None
    try:
        parts = urlsplit(url)
        port = parts.port  # reading it refuses a port out of range
    except ValueError:
        return None
    host = parts.hostname or ""
    written = f"[{host}]" if ":" in host else host
    if not host or parts.netloc.lower() != (written if port is None else f"{written}:{port}"):
        return None
    # A host in brackets is an IPv6 address and one of four numbers an IPv4 one, or the client refuses the address
    # when it is built. Whether a text parses as an address is the same on every release.
    labels = host.split(".")
    try:
        if ":" in host:
            ipaddress.IPv6Address(host)
        elif len(labels) == 4 and all(label.isdigit() for label in labels):
            ipaddress.IPv4Address(host)
    except ValueError:
        return None
    return parts.scheme, host


def _is_this_machine(host: str) -> bool:
    """Whether ``host``, in lower case and without the brackets of an IPv6 address, is this machine.

    Decided here, not by the interpreter: the name ``localhost``, an IPv4 address of ``127.0.0.0/8``, or ``::1``.
    Nothing else: not a name that resolves to this machine, not ``localhost.`` or ``127.0.0.1.`` with a trailing dot,
    not ``::1`` with a zone, and not an IPv4 address written as an IPv6 one (``::ffff:127.0.0.1``). Of that last form
    ``is_loopback`` says False before Python 3.12.4 and True since, and one setting must not be taken by one
    interpreter and refused by another.
    """
    if host == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:  # a name: what it resolves to is not asked
        return False
    if isinstance(address, ipaddress.IPv6Address):
        return address == _LOOPBACK_V6
    return address in _LOOPBACK_V4


def rerank_reservations(s: RerankSettings) -> list[Reservation]:
    """The request threads reranking may hold: none are counted, as the reason says."""
    return [
        Reservation(
            "RERANK_MAX_CONCURRENT_CALLS",
            0,
            "the route calls the reranker on threads of its own (OwnThreads), and a module that asks for an order on "
            "the thread its caller already has; a module that reranks from a request holds a request thread that is "
            "not counted",
        )
    ]
