"""The kernel's flag port (FLAG-01): what a module declares, and what answers in an app that stores no override.

It is in every app, whatever stores the overrides, so these tests store nothing.
"""

from __future__ import annotations

from collections.abc import Collection
from uuid import uuid4

import pytest

from app.kernel.flags import DefaultFlags, Flag, FlagRegistry, FlagsOutlet
from app.kernel.tenancy import ContextKind, TenantContext

CTX = TenantContext(uuid4(), "user_a", ContextKind.PERSONAL)
OFF = Flag("tests.off", "Off unless an operator says otherwise.")
ON = Flag("tests.on", "On unless an operator says otherwise.", default=True, browser_visible=True)


def declared(*flags: Flag) -> FlagRegistry:
    registry = FlagRegistry()
    registry.register(flags)
    return registry


def test_a_flag_is_off_and_hidden_from_the_browser_unless_it_says_otherwise() -> None:
    assert (OFF.default, OFF.browser_visible) == (False, False)


@pytest.mark.parametrize(
    "key", ["", "tests", "Tests.off", "tests.Off", "tests.off.again", "tests.", ".off", "tests.off ", "tests/off"]
)
def test_a_key_that_is_not_module_and_name_is_refused(key: str) -> None:
    with pytest.raises(ValueError, match=r"<module>\.<name>"):
        Flag(key, "Something.")


def test_a_key_of_the_longest_parts_is_accepted() -> None:
    assert Flag(f"{'m' * 40}.{'n' * 40}", "Something.").key.count(".") == 1
    with pytest.raises(ValueError, match=r"<module>\.<name>"):
        Flag(f"{'m' * 41}.name", "Something.")


@pytest.mark.parametrize("description", ["", " padded ", "two\nlines", "x" * 201])
def test_a_description_is_one_line_of_at_most_200_characters(description: str) -> None:
    with pytest.raises(ValueError, match="description"):
        Flag("tests.off", description)


def test_a_key_declared_twice_is_refused_and_neither_declaration_of_the_call_is_kept() -> None:
    registry = declared(OFF)
    with pytest.raises(ValueError, match="declared twice"):
        registry.register([Flag("tests.other", "Another."), Flag("tests.off", "The same key again.")])
    assert [flag.key for flag in registry.all()] == ["tests.off"]


def test_one_declaration_that_names_a_key_twice_is_refused() -> None:
    registry = declared()
    with pytest.raises(ValueError, match="declared twice"):
        registry.register([OFF, Flag(OFF.key, "The same key again.")])
    assert registry.all() == []


def test_without_a_store_every_flag_answers_its_default() -> None:
    flags = DefaultFlags(declared(OFF, ON))
    assert (flags.is_on(CTX, "tests.off"), flags.is_on(CTX, "tests.on")) == (False, True)
    assert flags.values(CTX, ["tests.on", "tests.off"]) == {"tests.on": True, "tests.off": False}


def test_a_key_no_module_declared_is_refused_whatever_answers() -> None:
    class Anything:
        """A store that would answer any key: the outlet must refuse before it asks."""

        def is_on(self, ctx: TenantContext, key: str) -> bool:
            return True

        def values(self, ctx: TenantContext, keys: Collection[str]) -> dict[str, bool]:
            return dict.fromkeys(keys, True)

    registry = declared(OFF)
    outlet = FlagsOutlet(registry)
    for connected in (None, Anything()):
        if connected is not None:
            outlet.connect(connected)
        with pytest.raises(ValueError, match=r"no module declared the flag 'tests\.unknown'"):
            outlet.is_on(CTX, "tests.unknown")
        with pytest.raises(ValueError, match=r"no module declared the flag 'tests\.unknown'"):
            outlet.values(CTX, ["tests.off", "tests.unknown"])


def test_the_outlet_answers_defaults_until_a_store_connects_and_then_what_it_says() -> None:
    class Stored:
        def is_on(self, ctx: TenantContext, key: str) -> bool:
            return True

        def values(self, ctx: TenantContext, keys: Collection[str]) -> dict[str, bool]:
            return dict.fromkeys(keys, True)

    outlet = FlagsOutlet(declared(OFF))
    assert outlet.is_on(CTX, "tests.off") is False
    outlet.connect(Stored())
    assert outlet.is_on(CTX, "tests.off") is True
    assert outlet.values(CTX, ["tests.off"]) == {"tests.off": True}
