"""The first steps a module declares (STEP-01): what a declaration may say, and what the composition may register.

The rules are the kernel's, so a module that breaks one stops startup in every app that keeps the pack."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest

from app.kernel.authorization import ALL_ROLES, Permission
from app.kernel.first_steps import MAX_STEPS, FirstStep, FirstSteps
from app.kernel.notices import Notice
from app.kernel.tenancy import TenantContext

READ = Permission("thing:read", personal=True, org_roles=ALL_ROLES)


def never(ctx: TenantContext) -> bool:
    return False


def step(**changed: Any) -> FirstStep:
    said: dict[str, Any] = {
        "key": "things.add",
        "title": "Add a thing",
        "description": "Make your first one.",
        "path": "/things",
        "permission": READ,
        "done": never,
    }
    said.update(changed)
    return FirstStep(**said)


def test_a_step_says_what_to_do_where_and_how_to_tell_that_it_was_done() -> None:
    declared = step()

    assert (declared.key, declared.title, declared.description, declared.path) == (
        "things.add",
        "Add a thing",
        "Make your first one.",
        "/things",
    )
    assert declared.permission is READ
    assert declared.done is never


@pytest.mark.parametrize(
    "key",
    [
        "things",
        "things.add.more",
        "Things.add",
        "things.Add",
        "things-x.add",
        "things. add",
        "things.",
        ".add",
        "",
        "things.add\n",
        "9things.add",
        "things." + "a" * 80,
    ],
)
def test_a_key_is_two_lower_case_words_joined_by_one_dot(key: str) -> None:
    with pytest.raises(ValueError, match="key"):
        step(key=key)


@pytest.mark.parametrize("field", ["title", "description"])
@pytest.mark.parametrize(
    "text",
    [
        "",
        "  ",
        "two\nlines",
        " spaced",
        "spaced ",
        "two  spaces",
        "hidden\u202etext",
        "zero\u200bwidth",
        "x" * 201,
        "\u200d",  # a joiner alone shows nothing
        "\u0301",  # nor does an accent alone
    ],
)
def test_a_title_and_a_description_are_plain_text_on_one_line(field: str, text: str) -> None:
    with pytest.raises(ValueError, match=field):
        step(**{field: text})


def test_the_longest_title_and_description() -> None:
    step(title="t" * 80, description="d" * 200)
    with pytest.raises(ValueError, match="title"):
        step(title="t" * 81)


# The rule of a notice's link, which is the one of every declaration that names a page (SEC-14).
ELSEWHERE = [
    "https://example.com/things",
    "//example.com/things",
    "javascript:alert(1)",
    "/\\example.com",
    "/things\\more",
    "/things\x00",
    "/things\nmore",
    "/things more",
    "things",
    "",
    "/.//example.com",
    "/a/%2e%2E/b",
    "/" + "a" * 500,
]


@pytest.mark.parametrize("path", ELSEWHERE)
def test_a_page_that_is_no_path_of_this_application_is_refused(path: str) -> None:
    with pytest.raises(ValueError, match="path"):
        step(path=path)
    with pytest.raises(ValueError, match="path"):
        Notice(user_id=uuid4(), kind="things.added", title="t", key="k", link=path)


@pytest.mark.parametrize("path", ["/", "/things", "/things?new=1#form", "/things/", "/a.b/c-d_e~f"])
def test_a_page_of_this_application(path: str) -> None:
    assert step(path=path).path == path
    Notice(user_id=uuid4(), kind="things.added", title="t", key="k", link=path)


def test_the_permission_is_a_permission_and_the_check_a_function() -> None:
    with pytest.raises(ValueError, match="permission"):
        step(permission="thing:read")
    with pytest.raises(ValueError, match="done"):
        step(done=True)


def test_steps_keep_the_order_they_are_registered_in() -> None:
    steps = FirstSteps()
    steps.register("things", [step(key="things.add"), step(key="things.share")])
    steps.register("notes", [step(key="notes.write")])

    assert [s.key for s in steps.all()] == ["things.add", "things.share", "notes.write"]


@pytest.mark.parametrize("key", ["notes.add", "thing.add", "things_more.add"])
def test_a_key_begins_with_the_name_of_the_module_that_declares_it(key: str) -> None:
    with pytest.raises(ValueError, match="module 'things'"):
        FirstSteps().register("things", [step(key=key)])


def test_a_key_is_declared_once() -> None:
    steps = FirstSteps()
    with pytest.raises(ValueError, match=r"'things\.add' is declared twice"):
        steps.register("things", [step(), step(title="Again")])


def test_at_most_twelve_steps() -> None:
    steps = FirstSteps()
    steps.register("things", [step(key=f"things.s{n}") for n in range(MAX_STEPS)])

    with pytest.raises(ValueError, match="12"):
        steps.register("notes", [step(key="notes.write")])

    assert MAX_STEPS == 12
    assert len(steps.all()) == MAX_STEPS
