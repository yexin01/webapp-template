"""What a module declares and code asks (FLAG-01, FLAG-04): the startup check of a module's flags, the outlet that
carries the port to modules built before it is connected, and the memory that reads the rules once for a request."""

from __future__ import annotations

import threading
from contextvars import copy_context
from typing import cast
from uuid import UUID, uuid4

import pytest

from app.kernel.feature_flags import (
    MAX_FLAGS,
    FeatureFlag,
    FlagDeclarations,
    Flags,
    FlagsOutlet,
    one_read_per_request,
    read_once,
)
from app.kernel.tenancy import TenantContext


def flag(key: str) -> FeatureFlag:
    return FeatureFlag(key, "A flag made for a test.")


def test_a_flag_is_off_and_private_unless_it_says_otherwise() -> None:
    made = flag("projects.new_board")
    assert (made.default, made.public) == (False, False)


def test_a_module_declares_flags_whose_keys_begin_with_its_name() -> None:
    declarations = FlagDeclarations()
    declarations.register("projects", [flag("projects.new_board"), flag("projects.b2")])
    declarations.register("data_reports", [flag("data_reports.retry_v2")])

    assert declarations.get("projects.new_board") == flag("projects.new_board")
    assert declarations.get("projects.other") is None
    assert [declared.key for declared in declarations.all()] == [
        "data_reports.retry_v2",
        "projects.b2",
        "projects.new_board",
    ]


@pytest.mark.parametrize(
    "key",
    [
        "reports.new_board",  # another module's name
        "projects_v2.new_board",  # a name that only begins like the module's
        "new_board",  # no module name
        "projects",  # no flag name
        "projects.",  # an empty flag name
        "projects.new.board",  # two dots
        "projects.NewBoard",  # upper case
        "projects.new-board",  # a dash
        "projects.2nd",  # a name that begins with a digit
        "projects.new board",  # a space
        "projects.new_board\n",  # a line end after a key that reads as good
        "Projects.new_board",
    ],
)
def test_a_key_that_is_not_the_modules_name_a_dot_and_a_lower_case_name_stops_startup(key: str) -> None:
    with pytest.raises(ValueError, match="feature flag"):
        FlagDeclarations().register("projects", [flag(key)])


def test_a_key_of_80_characters_is_declared_and_one_of_81_stops_startup() -> None:
    declarations = FlagDeclarations()
    declarations.register("projects", [flag("projects." + "a" * 71)])  # 9 + 71 = 80
    with pytest.raises(ValueError, match="80"):
        declarations.register("projects", [flag("projects." + "a" * 72)])


@pytest.mark.parametrize(
    "registrations",
    [[["projects.a", "projects.a"]], [["projects.a"], ["projects.a"]]],
    ids=["in-one-list", "in-two-registrations"],
)
def test_a_key_declared_twice_stops_startup(registrations: list[list[str]]) -> None:
    declarations = FlagDeclarations()
    *earlier, last = registrations
    for keys in earlier:
        declarations.register("projects", [flag(key) for key in keys])
    with pytest.raises(ValueError, match="declared twice"):
        declarations.register("projects", [flag(key) for key in last])


def test_an_application_declares_at_most_200_flags() -> None:
    declarations = FlagDeclarations()
    assert MAX_FLAGS == 200
    declarations.register("projects", [flag(f"projects.f{n}") for n in range(MAX_FLAGS)])
    with pytest.raises(ValueError, match="200"):
        declarations.register("reports", [flag("reports.one_more")])
    assert len(declarations.all()) == MAX_FLAGS


class Recording:
    """A ``Flags`` that records what it was asked."""

    def __init__(self) -> None:
        self.asked: list[object] = []

    def enabled(self, ctx: TenantContext, asked: FeatureFlag) -> bool:
        self.asked.append((ctx, asked))
        return True

    def enabled_for(self, asked: FeatureFlag, *, user_id: UUID, org_id: UUID | None) -> bool:
        self.asked.append((asked, user_id, org_id))
        return True

    def public_values(self, ctx: TenantContext) -> dict[str, bool]:
        self.asked.append(ctx)
        return {"projects.a": True}


def test_the_outlet_answers_from_what_is_connected_to_it() -> None:
    ctx = cast(TenantContext, object())
    outlet = FlagsOutlet()
    with pytest.raises(RuntimeError, match="connect"):
        outlet.enabled(ctx, flag("projects.a"))
    with pytest.raises(RuntimeError, match="connect"):
        outlet.public_values(ctx)
    someone = uuid4()
    with pytest.raises(RuntimeError, match="connect"):
        outlet.enabled_for(flag("projects.a"), user_id=someone, org_id=None)

    service = Recording()
    connected: Flags = outlet  # the outlet is itself the port that modules are handed
    outlet.connect(service)

    assert connected.enabled(ctx, flag("projects.a")) is True
    assert connected.public_values(ctx) == {"projects.a": True}
    assert connected.enabled_for(flag("projects.a"), user_id=someone, org_id=None) is True
    assert service.asked == [(ctx, flag("projects.a")), ctx, (flag("projects.a"), someone, None)]


class Reads:
    def __init__(self) -> None:
        self.count = 0

    def __call__(self) -> int:
        self.count += 1
        return self.count


def test_outside_a_request_every_question_reads_anew() -> None:
    read = Reads()
    assert [read_once("key", read), read_once("key", read)] == [1, 2]


def test_within_a_request_each_key_is_read_once_and_the_next_request_reads_again() -> None:
    read = Reads()
    with one_read_per_request():
        assert [read_once("alice", read), read_once("alice", read), read_once("bob", read)] == [1, 1, 2]
    with one_read_per_request():
        assert read_once("alice", read) == 3
    assert read_once("alice", read) == 4  # nothing is kept after the request


def test_threads_of_one_request_that_ask_at_once_read_once() -> None:
    """Sync dependencies and endpoints run in threads that see a copy of the request's context, and so its memory."""
    release = threading.Event()
    read = Reads()

    def slow_read() -> int:
        release.wait(5)
        return read()

    answers: list[int] = []
    with one_read_per_request():
        threads = [
            threading.Thread(target=copy_context().run, args=(lambda: answers.append(read_once("key", slow_read)),))
            for _ in range(4)
        ]
        for thread in threads:
            thread.start()
        release.set()
        for thread in threads:
            thread.join(5)

    assert answers == [1, 1, 1, 1]
    assert read.count == 1
