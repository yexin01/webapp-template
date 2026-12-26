"""What the module asks of another system's server: its tools and one call of one of them (CONN-05)."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import AbstractContextManager
from enum import StrEnum
from typing import Any, Protocol


class Failure(StrEnum):
    """Why a server gave no usable answer. Words of this application: nothing the server said is in them."""

    UNREACHABLE = "unreachable"
    TIMEOUT = "timeout"
    CERTIFICATE = "certificate"
    ACCESS_REFUSED = "access_refused"  # it answered 401 or 403
    BUSY = "busy"  # it answered 429
    FAILED = "failed"  # it answered with a server error
    REFUSED = "refused"  # it refused the request
    UNREADABLE = "unreadable"  # not an answer of the protocol
    TOO_LARGE = "too_large"
    UNSUPPORTED = "unsupported"  # a revision of the protocol, or a kind of answer, that is not spoken here
    REDIRECTED = "redirected"  # redirects are not followed


class ServerError(Exception):
    def __init__(self, failure: Failure, status: int | None = None) -> None:
        super().__init__(failure.value)
        self.failure = failure
        self.status = status


class Session(Protocol):
    """What one operation asks of a server, all within the operation's one deadline. Each method raises
    ``ServerError``."""

    def list_tools(self) -> list[Mapping[str, Any]]:
        """The tools the server declares, as it declares them: data from outside."""
        ...

    def call_tool(self, name: str, arguments: Mapping[str, Any], headers: Mapping[str, str]) -> Mapping[str, Any]:
        """The result of one call, as the server gave it: data from outside. ``headers`` are the arguments the server
        asks to have in headers too, by the header's name (the protocol's ``x-mcp-header``)."""
        ...


class ToolServer(Protocol):
    @property
    def name(self) -> str:
        """The operator's name for the server."""
        ...

    @property
    def tools(self) -> tuple[str, ...]:
        """The names of the tools the operator listed for it, as the server writes them."""
        ...

    @property
    def where(self) -> str:
        """Its host, or that it is in this process: what may be shown to an operator."""
        ...

    def session(self, deadline: float) -> AbstractContextManager[Session]:
        """One operation's exchange with the server, which ends by ``deadline``, a moment of ``time.monotonic``."""
        ...
