"""The rules of a notice (NTF-02 to NTF-04), which hold in every app, whether or not anything stores notices."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import uuid4

import pytest

from app.kernel.notices import (
    MAX_BODY_LENGTH,
    MAX_LINK_LENGTH,
    MAX_TITLE_LENGTH,
    NoopNotifier,
    Notice,
    NoticeKind,
    NoticeKinds,
    NotifierOutlet,
)

KIND = NoticeKind("tests.happened", "Something happened")


def notice(**values: Any) -> Notice:
    return Notice(**{"user_id": uuid4(), "kind": KIND.name, "title": "A title", "key": "tests.happened:1", **values})


def declared(*kinds: NoticeKind) -> NoticeKinds:
    found = NoticeKinds()
    found.register(kinds)
    return found


def test_a_notice_has_no_body_no_link_and_no_organization_unless_it_says_so() -> None:
    found = notice()
    assert (found.body, found.link, found.org_id) == ("", None, None)


@pytest.mark.parametrize("field", ["title", "body"])
def test_title_and_body_are_one_line_of_plain_text(field: str) -> None:
    """Line breaks and runs of white space become one space; control characters, unpaired surrogates and the
    characters that reorder text, which can make it read other than it is stored, are dropped."""
    said = " a\n\nline\t\tand\u00a0another\x00\x1b\u202eevil\ud800 "
    assert getattr(notice(**{field: said}), field) == "a line and anotherevil"


@pytest.mark.parametrize("field", ["title", "body"])
def test_title_and_body_hold_nothing_that_shows_as_nothing(field: str) -> None:
    """A notice often holds a file's name or a page's title: what it hides would be stored and shown with it."""
    said = "in\u200bvoice\u00ad \U000e0041\ufeffready\u2028now"
    assert getattr(notice(**{field: said}), field) == "invoice ready now"


def test_markup_is_kept_as_the_text_it_is() -> None:
    assert notice(title="<b>bold</b>", body="[x](y)").title == "<b>bold</b>"


@pytest.mark.parametrize(("field", "limit"), [("title", MAX_TITLE_LENGTH), ("body", MAX_BODY_LENGTH)])
def test_text_that_is_too_long_is_cut_at_the_limit_and_says_so(field: str, limit: int) -> None:
    """A notice often holds a name someone else chose. Refusing it would lose the notice and dead-letter its event."""
    assert getattr(notice(**{field: "x" * limit}), field) == "x" * limit
    cut = getattr(notice(**{field: "x" * (limit + 1)}), field)
    assert len(cut) == limit
    assert cut == "x" * (limit - 1) + "…"


def test_the_limits_are_the_ones_the_requirement_names() -> None:
    assert (MAX_TITLE_LENGTH, MAX_BODY_LENGTH) == (120, 500)


@pytest.mark.parametrize("title", ["", "   ", "\x00\x07", "\u202e"])
def test_a_notice_without_a_title_is_refused(title: str) -> None:
    with pytest.raises(ValueError, match="title"):
        notice(title=title)


@pytest.mark.parametrize(
    "link",
    [
        "/",
        "/dashboard",
        "/dashboard/",
        "/projects?tab=all#top",
        "/projects/4f1c2a9e-0000-4000-8000-000000000000",
        "/search?q=a%2Fb&next=https://example.com",
        "/a.b/c..d/.e",
        "/x" * (MAX_LINK_LENGTH // 2),
    ],
)
def test_a_link_is_a_path_of_this_application(link: str) -> None:
    assert notice(link=link).link == link


@pytest.mark.parametrize(
    "link",
    [
        "",
        "dashboard",
        " /dashboard",
        "https://evil.example/dashboard",
        "//evil.example",
        "///evil.example",
        "/\\evil.example",
        "\\\\evil.example",
        "/\tevil.example",
        "/\n/evil.example",
        "javascript:alert(1)",
        "/a//evil.example",
        "/.//evil.example",
        "/..//evil.example",
        "/%2e%2e/x",
        "/a/%2E/b",
        "/a/./b",
        "/a/..",
        "/a\x00",
        "/café",
        "/a b",
        "/x" * (MAX_LINK_LENGTH // 2) + "y",
    ],
)
def test_a_link_that_is_not_a_path_of_this_application_is_refused(link: str) -> None:
    """NTF-04, SEC-14: browsers read ``\\`` as ``/`` and drop tabs and line breaks, and ``//host`` names another
    host, so a path is only what none of them can turn into an address."""
    with pytest.raises(ValueError, match="link"):
        notice(link=link)


@pytest.mark.parametrize("key", ["", "a b", "é", "a\x00b", "a\nb", "k" * 201])
def test_a_key_is_one_to_200_visible_ascii_characters(key: str) -> None:
    with pytest.raises(ValueError, match="key"):
        notice(key=key)
    assert notice(key="k" * 200).key == "k" * 200


@pytest.mark.parametrize("name", ["", "happened", "Tests.happened", "tests.", ".happened", "tests.a.b", "tests.a b"])
def test_a_kind_is_named_module_dot_fact(name: str) -> None:
    with pytest.raises(ValueError, match="kind"):
        NoticeKind(name, "A label")
    with pytest.raises(ValueError, match="kind"):
        notice(kind=name)


@pytest.mark.parametrize("label", ["", "  ", "two\nlines", "x" * 81])
def test_a_kind_has_a_label_a_person_can_read(label: str) -> None:
    with pytest.raises(ValueError, match="label"):
        NoticeKind("tests.happened", label)


def test_the_kinds_are_listed_in_the_order_the_modules_declare_them() -> None:
    other = NoticeKind("tests.other", "Something else")
    kinds = declared(other, KIND)
    assert kinds.all() == [other, KIND]
    assert kinds.require("tests.happened") is KIND


@pytest.mark.parametrize(
    "register",
    [
        pytest.param(lambda kinds: kinds.register([KIND, KIND]), id="in one list"),
        pytest.param(lambda kinds: (kinds.register([KIND]), kinds.register([KIND])), id="by two modules"),
    ],
)
def test_a_kind_declared_twice_is_refused(register: Callable[[NoticeKinds], object]) -> None:
    with pytest.raises(ValueError, match=r"tests\.happened.*declared twice"):
        register(NoticeKinds())


def test_the_port_that_stores_nothing_still_refuses_a_kind_nobody_declared() -> None:
    """NTF-02, NTF-03: so that a module's mistake shows in an app where nothing stores notices too."""
    notifier = NoopNotifier(declared(KIND))
    notifier.notify(notice())
    with pytest.raises(ValueError, match=r"no module declared the notice kind 'tests\.nobody'"):
        notifier.notify(notice(kind="tests.nobody"))


def test_a_module_that_took_the_outlet_reaches_what_is_connected_to_it_later() -> None:
    """So that the order in which modules are built does not decide which of them tell a user anything."""

    class Recording:
        def __init__(self) -> None:
            self.told: list[Notice] = []

        def notify(self, notice: Notice) -> None:
            self.told.append(notice)

    outlet = NotifierOutlet(declared(KIND))
    taken_by_a_module = outlet
    taken_by_a_module.notify(notice())
    stored = Recording()
    outlet.connect(stored)
    sent = notice()
    taken_by_a_module.notify(sent)
    assert stored.told == [sent]


def test_the_outlet_refuses_a_notice_inside_a_requests_transaction_in_every_app() -> None:
    """NTF-02: also where nothing stores notices, so that the mistake shows in the app it is written in."""
    told: list[Notice] = []

    class Recording:
        def notify(self, notice: Notice) -> None:
            told.append(notice)

    inside = [True]
    outlet = NotifierOutlet(declared(KIND), lambda: inside[0])
    with pytest.raises(RuntimeError, match=r"'tests\.happened' was sent inside a request"):
        outlet.notify(notice())
    outlet.connect(Recording())
    with pytest.raises(RuntimeError, match="inside a request"):
        outlet.notify(notice())
    inside[0] = False
    outlet.notify(notice())
    assert len(told) == 1


def test_an_outlet_with_nothing_connected_keeps_the_rules_of_the_port() -> None:
    with pytest.raises(ValueError, match=r"no module declared the notice kind 'tests\.nobody'"):
        NotifierOutlet(declared(KIND)).notify(notice(kind="tests.nobody"))
