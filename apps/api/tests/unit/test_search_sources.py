"""How a module says its rows are found (FIND-01), and the one way titles are matched (FIND-04):
``app/kernel/search_sources.py``. What the SQL does in PostgreSQL is in tests/integration/test_search_sources_pg.py."""

from __future__ import annotations

import unicodedata
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest

from app.kernel import notices
from app.kernel.authorization import ALL_ROLES, Permission
from app.kernel.search_sources import (
    MAX_LABEL_LENGTH,
    MAX_SNIPPET_LENGTH,
    MAX_TITLE_LENGTH,
    MAX_WORDS,
    Found,
    SearchHit,
    SearchSource,
    SearchSources,
    is_app_path,
    is_kind,
    title_match,
)
from app.kernel.tenancy import TenantContext

# The permission of a module of this test's own: the contract knows no module.
THING_READ = Permission("things:read", personal=True, org_roles=ALL_ROLES)
WHEN = datetime(2026, 12, 25, 9, 30, tzinfo=UTC)
ROW = UUID("00000000-0000-4000-8000-0000000000aa")
ILIKE = "ILIKE %s ESCAPE '\\'"


def nothing(ctx: TenantContext, query: str, limit: int) -> list[Found]:
    return []


def source(**changes: Any) -> SearchSource:
    given: dict[str, Any] = {
        "kind": "things",
        "label": "Things",
        "permission": THING_READ,
        "search": nothing,
        "path": "/things",
        **changes,
    }
    return SearchSource(**given)


# ------------------------------------------------------------------------------------------- a source's declaration


def test_a_source_names_its_kind_its_label_the_permission_that_reads_it_and_its_page() -> None:
    declared = source()

    assert (declared.kind, declared.label, declared.permission, declared.path) == (
        "things",
        "Things",
        THING_READ,
        "/things",
    )
    assert declared.search is nothing


@pytest.mark.parametrize(
    "kind",
    ["", "Things", "my things", "things!", "9things", "_things", "thing-s", "th\u00efngs", "t" * 41, "things\n"],
    ids=repr,
)
def test_a_kind_is_a_lower_case_word(kind: str) -> None:
    assert not is_kind(kind)
    with pytest.raises(ValueError, match="lower-case word"):
        source(kind=kind)


@pytest.mark.parametrize("kind", [None, 7, b"things", ["things"]], ids=repr)
def test_what_is_no_text_is_no_kind(kind: object) -> None:
    assert not is_kind(kind)


@pytest.mark.parametrize("kind", ["t", "things", "zzquick_items", "a2", "t" * 40], ids=repr)
def test_a_kind_may_be_a_generated_modules_name(kind: str) -> None:
    """``pnpm new:module`` names a module with up to 30 characters, underscores among them."""
    assert source(kind=kind).kind == kind


@pytest.mark.parametrize(
    "label",
    ["", " ", " Things", "Things ", "Two\nlines", "Two  spaces", "zero\u200bwidth", "x" * (MAX_LABEL_LENGTH + 1)],
    ids=repr,
)
def test_a_label_is_plain_text_on_one_line(label: str) -> None:
    with pytest.raises(ValueError, match="one line"):
        source(label=label)


def test_a_label_may_be_in_any_script() -> None:
    assert source(label="\u30d7\u30ed\u30b8\u30a7\u30af\u30c8").label == "\u30d7\u30ed\u30b8\u30a7\u30af\u30c8"


def test_a_source_needs_a_permission_and_a_function() -> None:
    with pytest.raises(ValueError, match="Permission"):
        source(permission="project:read")
    with pytest.raises(ValueError, match="function"):
        source(search=None)


# --------------------------------------------------------------------------------------- a path of this application

# Each with what it would be to a browser.
NO_PATHS = [
    ("", "nothing"),
    ("things", "relative to the page"),
    ("//evil.example/x", "another host"),
    ("/\\evil.example", "another host, to a browser that reads a backslash as a slash"),
    ("\\\\evil.example", "another host"),
    ("https://evil.example/x", "another address"),
    ("javascript:alert(1)", "a script"),
    ("/things\\x", "a backslash"),
    ("/things x", "a space"),
    ("/things\tx", "a control character"),
    ("/things\nx", "a control character"),
    ("/things\x00", "a NUL"),
    ("/th\u00efngs", "not ASCII: a path is written encoded"),
    ("/things/../x", "a step up"),
    ("/things/./x", "a step nowhere"),
    ("/things//x", "an empty step"),
    ("/.//evil.example", "another host once normalized"),
    ("/%2e%2e/x", "an encoded step up"),
    ("/%2E/x", "an encoded step nowhere"),
    ("/things/..", "a step up at the end"),
    ("/" + "x" * 500, "too long"),
]
PATHS = [
    "/",
    "/things",
    "/things/",
    "/things/00000000-0000-4000-8000-0000000000aa",
    "/things?open=1&x=%20y",
    "/things#part",
    "/a.b/c..d/.e",
    "/" + "x" * 499,
]


@pytest.mark.parametrize(("path", "why"), NO_PATHS, ids=[why for _, why in NO_PATHS])
def test_what_is_no_path_of_this_application(path: str, why: str) -> None:
    assert not is_app_path(path), why


@pytest.mark.parametrize("path", PATHS, ids=repr)
def test_what_is_a_path_of_this_application(path: str) -> None:
    assert is_app_path(path)


def test_the_rule_is_the_one_a_notices_link_keeps() -> None:
    """SEC-14 has one meaning in the application: what a notification may link to, a hit may open."""
    for path in [*PATHS, *(path for path, _ in NO_PATHS)]:
        assert is_app_path(path) == notices._is_path(path), repr(path)


@pytest.mark.parametrize(
    "path",
    [
        *(path for path, _ in NO_PATHS),
        "/things/{id}/{other}",
        "/things/{}",
        "/things/{id",
        "/things/id}",
        "/{id}{id}/..",
    ],
    ids=repr,
)
def test_a_source_whose_page_is_no_path_of_this_application_is_refused_when_it_is_declared(path: str) -> None:
    """FIND-01, SEC-14: at startup, before any search (a declaration is built while the application is composed)."""
    with pytest.raises(ValueError, match="path of this application"):
        source(path=path)


@pytest.mark.parametrize("path", ["/things/{id}", "/things?open={id}", "/things/{id}/edit#{id}"], ids=repr)
def test_a_page_may_name_the_row_it_opens(path: str) -> None:
    assert source(path=path).path == path


# ------------------------------------------------------------------------------------------------------------ a hit


def test_a_hit_has_the_kind_and_the_page_of_its_source() -> None:
    hit = source().hit(Found(ROW, "A thing", WHEN))

    assert hit == SearchHit("things", str(ROW), "A thing", "", "/things", WHEN)


def test_a_page_that_opens_one_row_gets_the_rows_id() -> None:
    hit = source(path="/things/{id}?from=search").hit(Found(ROW, "A thing", WHEN, "With words"))

    assert (hit.path, hit.snippet) == (f"/things/{ROW}?from=search", "With words")


@pytest.mark.parametrize(
    ("row_id", "path"),
    [
        ("a b", "/things/a%20b"),
        ("a/b", "/things/a%2Fb"),
        ("a?b#c", "/things/a%3Fb%23c"),
        ("//evil.example", "/things/%2F%2Fevil.example"),
        ("\\evil", "/things/%5Cevil"),
        ("caf\u00e9", "/things/caf%C3%A9"),
        ("a%2e", "/things/a%252e"),
        ("Az09-._~", "/things/Az09-._~"),
    ],
    ids=repr,
)
def test_an_id_is_written_into_the_path_encoded(row_id: str, path: str) -> None:
    """Whatever a module uses as an id, it stays one step of the path."""
    assert source(path="/things/{id}").hit(Found(row_id, "A thing", WHEN)).path == path


@pytest.mark.parametrize("row_id", ["..", ".", ""], ids=repr)
def test_a_hit_whose_path_is_no_path_of_this_application_cannot_be_built(row_id: str) -> None:
    """Checked again when a hit is built: an id that would step out of the page is no id of a row."""
    with pytest.raises(ValueError, match=r"application|id"):
        source(path="/things/{id}").hit(Found(row_id, "A thing", WHEN))


def test_a_hit_built_by_hand_is_checked_like_any_other() -> None:
    with pytest.raises(ValueError, match="path of this application"):
        SearchHit("things", "1", "A thing", "", "https://evil.example/", WHEN)
    with pytest.raises(ValueError, match="lower-case word"):
        SearchHit("Things", "1", "A thing", "", "/things", WHEN)
    with pytest.raises(ValueError, match="id"):
        SearchHit("things", "", "A thing", "", "/things", WHEN)


@pytest.mark.parametrize(
    ("written", "shown"),
    [
        ("  Two\n lines\t here ", "Two lines here"),
        ("invoice\u202egnp.exe", "invoicegnp.exe"),  # a right-to-left override, which shows "invoiceexe.png"
        ("pay\u200bments", "payments"),  # a zero-width space
        ("\u2066isolated\u2069", "isolated"),
        ("tag\U000e0041s", "tags"),  # a tag character
        ("soft\u00adhyphen", "softhyphen"),
        ("bell\x07", "bell"),
        (
            "\u0645\u0634\u0631\u0648\u0639 alpha",
            "\u0645\u0634\u0631\u0648\u0639 alpha",
        ),  # Arabic and Latin: as written
        ("e\u0301", "e\u0301"),  # a combining mark stays, and so does the form it was typed in
    ],
    ids=repr,
)
def test_a_title_and_a_snippet_are_plain_text_on_one_line_without_what_hides_or_reorders(
    written: str, shown: str
) -> None:
    """FIND-06: text somebody wrote. What reaches a page or a model is what a person checking it would see."""
    hit = source().hit(Found(ROW, written, WHEN, written))

    assert (hit.title, hit.snippet) == (shown, shown)


@pytest.mark.parametrize("written", ["", "  ", "\u200b\u2060"], ids=repr)
def test_a_title_that_shows_nothing_reads_untitled_and_a_snippet_stays_empty(written: str) -> None:
    """FIND-06: a hit is a link, and a link has a name."""
    hit = source().hit(Found(ROW, written, WHEN, written))

    assert (hit.title, hit.snippet) == ("Untitled", "")


def test_a_title_and_a_snippet_have_a_bound() -> None:
    hit = source().hit(Found(ROW, "t" * 1000, WHEN, "s" * 1000))

    assert (len(hit.title), len(hit.snippet)) == (MAX_TITLE_LENGTH, MAX_SNIPPET_LENGTH)
    assert hit.title.endswith("\u2026")
    assert hit.snippet.endswith("\u2026")


# ------------------------------------------------------------------------------------------------- the declarations


def test_the_sources_are_kept_in_the_order_they_are_declared() -> None:
    sources = SearchSources()
    first, second, third = source(kind="b"), source(kind="a"), source(kind="c")

    sources.register([first, second])
    sources.register([])
    sources.register([third])

    assert sources.all() == [first, second, third]


def test_no_source_at_all_is_an_empty_list() -> None:
    assert SearchSources().all() == []


def test_a_kind_declared_twice_is_refused() -> None:
    """FIND-01: two modules cannot both be asked for one kind."""
    sources = SearchSources()
    sources.register([source()])

    with pytest.raises(ValueError, match="search kind 'things' is declared twice"):
        sources.register([source(label="Other things", path="/other")])
    with pytest.raises(ValueError, match="declared twice"):
        SearchSources().register([source(), source()])


# --------------------------------------------------------------------------------------------------- matching titles


def test_one_word_is_one_predicate_and_the_order_puts_titles_that_begin_with_the_query_first() -> None:
    match = title_match("alpha", "name", newest="created_at")

    assert match.where == f"(name {ILIKE})"
    assert match.where_params == ("%alpha%",)
    assert match.order_by == f"(name {ILIKE}) DESC, created_at DESC, id DESC"
    assert match.order_params == ("alpha%",)


def test_every_word_must_be_in_the_title_and_the_query_as_a_whole_is_what_a_title_begins_with() -> None:
    match = title_match("alpha beta gamma", "title", newest="updated_at")

    assert match.where == f"(title {ILIKE} AND title {ILIKE} AND title {ILIKE})"
    assert match.where_params == ("%alpha%", "%beta%", "%gamma%")
    assert match.order_params == ("alpha beta gamma%",)


@pytest.mark.parametrize(
    ("query", "pattern"),
    [
        ("100%", "%100\\%%"),
        ("a_b", "%a\\_b%"),
        ("a\\b", "%a\\\\b%"),
        ("\\%_", "%\\\\\\%\\_%"),
        ("%", "%\\%%"),
        ("_", "%\\_%"),
        ("\\", "%\\\\%"),
    ],
    ids=repr,
)
def test_the_wildcards_of_like_and_its_escape_character_are_escaped(query: str, pattern: str) -> None:
    """FIND-04: ``%`` finds a percent sign, ``_`` an underscore, a backslash a backslash."""
    match = title_match(query, "name", newest="created_at")

    assert match.where_params == (pattern,)
    assert match.order_params == (pattern[1:],)


@pytest.mark.parametrize(
    ("query", "patterns"),
    [
        ("o'brien", ("%o'brien%",)),
        ('"quoted"', ('%"quoted"%',)),
        ("x;--", ("%x;--%",)),
        ("'; DROP TABLE app.projects;--", ("%';%", "%DROP%", "%TABLE%", "%app.projects;--%")),
        ("a%s", ("%a\\%s%",)),
        ("%(x)s", ("%\\%(x)s%",)),
        ("$1 :x ?", ("%$1%", "%:x%", "%?%")),
    ],
    ids=repr,
)
def test_nothing_of_a_query_is_written_into_the_sql(query: str, patterns: tuple[str, ...]) -> None:
    """Quotes, operators, a comment, a placeholder: each is part of a bound parameter, as it was typed. The SQL is
    the same text whatever was asked."""
    match = title_match(query, "name", newest="created_at")

    assert match.where_params == patterns
    assert match.where == "(" + " AND ".join([f"name {ILIKE}"] * len(patterns)) + ")"
    assert match.order_by == f"(name {ILIKE}) DESC, created_at DESC, id DESC"


def test_a_word_repeated_fifty_times_is_one_predicate() -> None:
    match = title_match(" ".join(["alpha"] * 50), "name", newest="created_at")

    assert match.where == f"(name {ILIKE})"
    assert match.where_params == ("%alpha%",)


def test_words_are_matched_in_the_order_they_first_appear() -> None:
    match = title_match("b a b c a", "name", newest="created_at")

    assert match.where_params == ("%b%", "%a%", "%c%")


def test_a_query_has_a_bounded_number_of_different_words() -> None:
    """Each word is one more pass over a title: a query cannot ask for a hundred."""
    words = [f"w{n}" for n in range(MAX_WORDS + 1)]

    assert len(title_match(" ".join(words[:MAX_WORDS]), "name", newest="created_at").where_params) == MAX_WORDS
    with pytest.raises(ValueError, match="words") as refused:
        title_match(" ".join(words), "name", newest="created_at")
    assert "w1" not in str(refused.value)  # the refusal does not repeat the query


@pytest.mark.parametrize("query", ["", "   ", "\n\t"], ids=repr)
def test_a_query_without_a_word_is_refused(query: str) -> None:
    with pytest.raises(ValueError, match="word"):
        title_match(query, "name", newest="created_at")


@pytest.mark.parametrize(
    "changed",
    [
        {"column": "name; DROP TABLE x"},
        {"column": "name)"},
        {"column": 'na"me'},
        {"column": "Name"},
        {"column": ""},
        {"column": "a.b.c"},
        {"newest": "created_at DESC"},
        {"tiebreak": "id, 1"},
        {"also": ("x y",)},
    ],
    ids=str,
)
def test_a_column_is_a_plain_identifier(changed: dict[str, Any]) -> None:
    """A column is named by the module's own code, never by a request: still, only an identifier is written."""
    given: dict[str, Any] = {"column": "name", "newest": "created_at", "tiebreak": "id", "also": (), **changed}

    with pytest.raises(ValueError, match="identifier"):
        title_match("alpha", given["column"], *given["also"], newest=given["newest"], tiebreak=given["tiebreak"])


def test_a_column_may_be_qualified_by_its_table() -> None:
    match = title_match("alpha", "d.title", newest="d.updated_at", tiebreak="d.id")

    assert match.where == f"(d.title {ILIKE})"
    assert match.order_by == f"(d.title {ILIKE}) DESC, d.updated_at DESC, d.id DESC"


def test_a_second_column_is_searched_too_and_the_first_one_decides_what_comes_first() -> None:
    """Each word must be in one of the columns; a title that begins with the query still comes first."""
    match = title_match("alpha beta", "name", "description", newest="updated_at")

    either = f"(name {ILIKE} OR description {ILIKE})"
    assert match.where == f"({either} AND {either})"
    assert match.where_params == ("%alpha%", "%alpha%", "%beta%", "%beta%")
    assert match.order_by == f"(name {ILIKE}) DESC, updated_at DESC, id DESC"
    assert match.order_params == ("alpha beta%",)


def test_a_word_is_matched_as_typed_composed_and_decomposed() -> None:
    """Titles are stored as they were typed: a file named on macOS holds ``e`` and a combining accent, where a
    keyboard elsewhere types one character. A word whose forms differ is looked for in each."""
    composed, decomposed = "caf\u00e9", "cafe\u0301"

    for typed in (composed, decomposed):
        match = title_match(typed, "name", newest="created_at")

        assert match.where == f"((name {ILIKE} OR name {ILIKE}))"
        assert set(match.where_params) == {f"%{composed}%", f"%{decomposed}%"}
        assert match.where_params[0] == f"%{typed}%"  # as typed first
        assert match.order_by == f"(name {ILIKE} OR name {ILIKE}) DESC, created_at DESC, id DESC"
        assert set(match.order_params) == {f"{composed}%", f"{decomposed}%"}


def test_a_compatibility_ideograph_is_looked_for_as_typed_too() -> None:
    """Normalizing rewrites U+F914 to U+6A02, which look the same. A title typed with the first is found by it."""
    match = title_match("\uf914", "name", newest="created_at")

    assert unicodedata.normalize("NFC", "\uf914") == "\u6a02"
    assert match.where_params == ("%\uf914%", "%\u6a02%")


def test_a_word_of_one_form_is_one_predicate() -> None:
    for word in ("alpha", "\u30ab\u30bf", "\u043f\u0440\u043e\u0435\u043a\u0442", "\u6a02", "\U0001f600"):
        assert title_match(word, "name", newest="created_at").where == f"(name {ILIKE})", word


def test_two_hundred_combining_marks_are_one_word_of_one_form() -> None:
    marks = "\u0301" * 200

    match = title_match(marks, "name", newest="created_at")

    assert match.where_params == (f"%{marks}%",)
