"""Feature flags (FLAG-01): what a module declares, and the port it asks through.

A module declares its flags in ``Contribution.flags`` and asks ``kernel.flags.is_on(ctx, key)`` whether one is on for
the caller of ``ctx``. The port is in every app: where nothing stores what operators override, ``DefaultFlags`` answers
each flag's declared default, so a module needs no ``if``. What a module is handed is a ``FlagsOutlet``, to which a
module that stores overrides connects.

The outlet refuses a key no module declared before it asks what is connected, so a module that asks for one fails in
every app, and at the first test of the path: a flag that was never declared is a mistake, never a default.

Ask outside a database block of your own: a store may read on a connection of its own.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from typing import Protocol

from app.kernel.tenancy import TenantContext
from app.kernel.text import one_line

MAX_DESCRIPTION_LENGTH = 200
_KEY = re.compile(r"[a-z][a-z0-9_]{0,39}\.[a-z][a-z0-9_]{0,39}")


@dataclass(frozen=True, slots=True)
class Flag:
    """One switch of one module: ``key`` is ``<module>.<name>``.

    ``default`` is the answer where no operator has said anything, and in an app that stores no override.
    ``browser_visible`` says that a signed-in user may learn their own value of it: a flag that is not is named in no
    answer to anyone but an operator.
    """

    key: str
    description: str
    default: bool = False
    browser_visible: bool = False

    def __post_init__(self) -> None:
        if not _KEY.fullmatch(self.key):
            raise ValueError(f"flag key {self.key!r} is not of the form <module>.<name>")
        if not self.description or one_line(self.description, MAX_DESCRIPTION_LENGTH) != self.description:
            raise ValueError(
                f"the description of {self.key!r} is not 1 to {MAX_DESCRIPTION_LENGTH} characters on one line"
            )


class FlagRegistry:
    """The flags the modules declare (``Contribution.flags``)."""

    def __init__(self) -> None:
        self._flags: dict[str, Flag] = {}

    def register(self, flags: Iterable[Flag]) -> None:
        added: dict[str, Flag] = {}
        for flag in flags:
            if flag.key in self._flags or flag.key in added:
                raise ValueError(f"flag {flag.key!r} is declared twice")
            added[flag.key] = flag
        self._flags.update(added)

    def all(self) -> list[Flag]:
        """Every declared flag, by key."""
        return [self._flags[key] for key in sorted(self._flags)]

    def get(self, key: str) -> Flag | None:
        return self._flags.get(key)

    def require(self, key: str) -> Flag:
        """The flag of that key. Asking for one nobody declared is a mistake in the module that asks."""
        if (flag := self._flags.get(key)) is None:
            raise ValueError(f"no module declared the flag {key!r}")
        return flag


class Flags(Protocol):
    def is_on(self, ctx: TenantContext, key: str) -> bool:
        """Whether the flag ``key`` is on for the caller of ``ctx``: their organization in an organization's context,
        themselves in the personal one. ``ValueError`` for a key nobody declared."""
        ...

    def values(self, ctx: TenantContext, keys: Collection[str]) -> dict[str, bool]:
        """``is_on`` for several keys at once, asked of the store once. ``ValueError`` for a key nobody declared."""
        ...


class DefaultFlags:
    """The port where nothing stores overrides: each flag answers its declared default."""

    def __init__(self, declared: FlagRegistry) -> None:
        self._declared = declared

    def is_on(self, ctx: TenantContext, key: str) -> bool:
        return self._declared.require(key).default

    def values(self, ctx: TenantContext, keys: Collection[str]) -> dict[str, bool]:
        return {key: self.is_on(ctx, key) for key in keys}


class FlagsOutlet:
    """The ``Flags`` the modules are handed: it asks what is connected to it, which answers the defaults until a module
    that stores overrides connects. A module keeps the outlet when it is built, so the order in which the modules are
    built does not decide which of them see an override."""

    def __init__(self, declared: FlagRegistry) -> None:
        self._declared = declared
        self.target: Flags = DefaultFlags(declared)

    def connect(self, flags: Flags) -> None:
        self.target = flags

    def is_on(self, ctx: TenantContext, key: str) -> bool:
        self._declared.require(key)
        return self.target.is_on(ctx, key)

    def values(self, ctx: TenantContext, keys: Collection[str]) -> dict[str, bool]:
        for key in keys:
            self._declared.require(key)
        return self.target.values(ctx, keys)
