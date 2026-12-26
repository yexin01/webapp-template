"""Feature flags (FLAG-01, FLAG-02, FLAG-04): what a module declares, what code asks, and the one read of a request.

A module declares its flags in ``Contribution.feature_flags`` and asks ``Kernel.flags`` whether one is on for the
caller of a request (``enabled``), or, in work that has no request, for the user and the organization the work is for
(``enabled_for``). The rules that turn a flag on or off are stored and read by the feature_flags module; a route is
closed while a flag is off with ``Kernel.requires_flag`` (``app.kernel.http.feature_flags``). A flag is never a
permission (FLAG-06). The rules of a declaration are here, not in that module, so that a module that breaks one fails
in every app, when it is composed. Without the pack there are no flags.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable, Hashable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Protocol, cast
from uuid import UUID

from app.kernel.tenancy import TenantContext

MAX_KEY_LENGTH = 80
# The most flags an application declares (§15.3): a caller's read covers everyone's rules, one row for each.
MAX_FLAGS = 200

_KEY = re.compile(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*")


@dataclass(frozen=True, slots=True)
class FeatureFlag:
    """A flag a module declares: its key ``<module>.<name>``, what it turns on, what it is while no rule names it,
    and whether the browser may see its value (FLAG-05)."""

    key: str
    description: str
    default: bool = False
    public: bool = False


class Flags(Protocol):
    """Whether flags are on for the caller of a request, or for the user that work without one is for."""

    def enabled(self, ctx: TenantContext, flag: FeatureFlag) -> bool:
        """Whether ``flag`` is on for the caller ``ctx``. Ask before opening a database block of your own."""
        ...

    def enabled_for(self, flag: FeatureFlag, *, user_id: UUID, org_id: UUID | None) -> bool:
        """Whether ``flag`` is on for work that has no request, such as a job or an event handler: for the user
        ``user_id`` in the organization ``org_id``, or, with None, for that user's own work. The answer comes from the
        two IDs alone (a membership is not checked), so give only those the work was stored with."""
        ...

    def public_values(self, ctx: TenantContext) -> dict[str, bool]:
        """The value for the caller of each flag declared public, by key, in the order of the keys."""
        ...


class FlagDeclarations:
    """The flags of every module, checked as each is declared (FLAG-01)."""

    def __init__(self) -> None:
        self._flags: dict[str, FeatureFlag] = {}

    def register(self, module: str, flags: Iterable[FeatureFlag]) -> None:
        for flag in flags:
            if not _KEY.fullmatch(flag.key) or flag.key.split(".")[0] != module:
                raise ValueError(
                    f"feature flag {flag.key!r}: a key is {module}.<name>, the module's own name, a dot and a name of "
                    "lower-case letters, digits and underscores that begins with a letter"
                )
            if len(flag.key) > MAX_KEY_LENGTH:
                raise ValueError(f"feature flag {flag.key!r}: a key holds at most {MAX_KEY_LENGTH} characters")
            if flag.key in self._flags:
                raise ValueError(f"feature flag {flag.key!r} is declared twice")
            if len(self._flags) >= MAX_FLAGS:
                raise ValueError(f"feature flag {flag.key!r}: an application declares at most {MAX_FLAGS} flags")
            self._flags[flag.key] = flag

    def get(self, key: str) -> FeatureFlag | None:
        return self._flags.get(key)

    def all(self) -> list[FeatureFlag]:
        return [self._flags[key] for key in sorted(self._flags)]


class FlagsOutlet:
    """What ``Kernel.flags`` is: modules are handed it as they are built, and the feature_flags module connects."""

    def __init__(self) -> None:
        self._flags: Flags | None = None

    def connect(self, flags: Flags) -> None:
        self._flags = flags

    def _connected(self) -> Flags:
        if self._flags is None:
            raise RuntimeError("no module has connected to the flags outlet yet")
        return self._flags

    def enabled(self, ctx: TenantContext, flag: FeatureFlag) -> bool:
        return self._connected().enabled(ctx, flag)

    def enabled_for(self, flag: FeatureFlag, *, user_id: UUID, org_id: UUID | None) -> bool:
        return self._connected().enabled_for(flag, user_id=user_id, org_id=org_id)

    def public_values(self, ctx: TenantContext) -> dict[str, bool]:
        return self._connected().public_values(ctx)


class _Memory:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.read: dict[Hashable, object] = {}


_memory: ContextVar[_Memory | None] = ContextVar("feature_flag_rules_of_the_request", default=None)


@contextmanager
def one_read_per_request() -> Iterator[None]:
    """Within the block, ``read_once`` reads each key once. The HTTP application opens one for each request
    (``app.kernel.http.feature_flags.OneReadPerRequest``); dependencies and endpoints that run in threads see the same
    one, as a copy of the context they run in holds the same memory."""
    token = _memory.set(_Memory())
    try:
        yield
    finally:
        _memory.reset(token)


def read_once[T](key: Hashable, read: Callable[[], T]) -> T:
    """What ``read`` answers, called at most once for ``key`` in a request; called each time outside one."""
    memory = _memory.get()
    if memory is None:
        return read()
    with memory.lock:
        if key not in memory.read:
            memory.read[key] = read()
        return cast(T, memory.read[key])
