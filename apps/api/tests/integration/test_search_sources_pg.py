"""What ``title_match`` (``app/kernel/search_sources.py``) finds in PostgreSQL (FIND-04): the wildcards of ``LIKE``
as themselves, every word, any letter case as the database folds it, the forms a title may be stored in, and the order.

A table of the test's own, so that the kernel's function is proved without any module. The sources of the modules
have their own tests, which prove whose rows they read.

Evidence: local (PostgreSQL).
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from app.kernel.search_sources import MAX_WORDS, title_match

pytestmark = pytest.mark.db

NEWEST = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)


@pytest.fixture
def conn(db: str) -> Iterator[psycopg.Connection]:
    with psycopg.connect(db) as connection, connection.transaction(force_rollback=True):
        connection.execute(
            "CREATE TEMP TABLE things (id int PRIMARY KEY, name text NOT NULL, description text, "
            "updated_at timestamptz NOT NULL) ON COMMIT DROP"
        )
        yield connection


def add(conn: psycopg.Connection, *names: str, description: str | None = None) -> None:
    """Each a row, the first the newest."""
    [(count,)] = conn.execute("SELECT count(*) FROM things").fetchall()
    for at, name in enumerate(names, start=count):
        conn.execute(
            "INSERT INTO things (id, name, description, updated_at) VALUES (%s, %s, %s, %s)",
            (at, name, description, NEWEST - timedelta(minutes=at)),
        )


def found(conn: psycopg.Connection, query: str, *also: str, limit: int = 50) -> list[str]:
    match = title_match(query, "name", *also, newest="updated_at")
    rows = conn.execute(
        f"SELECT name FROM things WHERE {match.where} ORDER BY {match.order_by} LIMIT %s",
        (*match.where_params, *match.order_params, limit),
    ).fetchall()
    return [name for (name,) in rows]


def test_the_escape_is_written_for_a_server_that_reads_a_backslash_as_itself(conn: psycopg.Connection) -> None:
    """``ESCAPE '\\'`` is one backslash where ``standard_conforming_strings`` is on, PostgreSQL's default."""
    assert conn.execute("SHOW standard_conforming_strings").fetchone() == ("on",)


@pytest.mark.parametrize(
    ("query", "only"),
    [
        ("100%", ["100% done", "100%s"]),
        ("%", ["100% done", "100%s"]),
        ("_", ["snake_case"]),
        ("e_c", ["snake_case"]),
        ("\\", ["back\\slash"]),
        ("k\\s", ["back\\slash"]),
        ("'", ["O'Brien's"]),
        ("o'brien", ["O'Brien's"]),
        ('"', ['say "hi"']),
        (";--", ["x;--y"]),
        ("%s", ["100%s"]),
        ("%%", []),
        ("__", []),
        ("\\\\", []),
        ("\\%", []),
        ("' OR '1'='1", []),
        ("%' OR 1=1 --", []),
    ],
    ids=repr,
)
def test_a_wildcard_a_quote_and_an_operator_are_looked_for_as_themselves(
    conn: psycopg.Connection, query: str, only: list[str]
) -> None:
    add(
        conn,
        "100% done",
        "100 done",
        "snake_case",
        "snakeXcase",
        "back\\slash",
        "backslash",
        "O'Brien's",
        'say "hi"',
        "x;--y",
        "100%s",
        "plain",
    )

    assert sorted(found(conn, query)) == sorted(only)


def test_every_word_must_be_in_the_title_in_any_order(conn: psycopg.Connection) -> None:
    add(conn, "Alpha Beta", "Beta then Alpha and Gamma", "Alpha", "Beta", "alphabet")

    assert sorted(found(conn, "beta alpha")) == ["Alpha Beta", "Beta then Alpha and Gamma"]
    assert found(conn, "gamma alpha beta") == ["Beta then Alpha and Gamma"]
    assert found(conn, "alpha delta") == []


def test_a_word_repeated_many_times_is_looked_for_once(conn: psycopg.Connection) -> None:
    add(conn, "Alpha", "Beta")

    assert found(conn, " ".join(["alpha"] * 50)) == ["Alpha"]
    assert found(conn, " ".join(["alpha"] * (MAX_WORDS + 5) + ["a"] * 30)) == ["Alpha"]


def test_titles_that_begin_with_the_query_come_first_then_the_newest(conn: psycopg.Connection) -> None:
    add(conn, "My alpha plan", "Alpha one", "The Alpha", "ALPHA two", "alpha", "Beta")

    assert found(conn, "alpha") == ["Alpha one", "ALPHA two", "alpha", "My alpha plan", "The Alpha"]
    assert found(conn, "alpha", limit=2) == ["Alpha one", "ALPHA two"]
    assert found(conn, "alpha t") == ["ALPHA two", "The Alpha"]  # begins with the whole query, then the newest


def test_rows_of_one_moment_come_in_one_order(conn: psycopg.Connection) -> None:
    """The id decides between rows changed at the same time, so that two searches give the same page."""
    for row in (3, 1, 2):
        conn.execute("INSERT INTO things VALUES (%s, %s, NULL, %s)", (row, f"same {row}", NEWEST))

    assert found(conn, "same") == ["same 3", "same 2", "same 1"]


def test_ascii_letters_match_in_any_case(conn: psycopg.Connection) -> None:
    add(conn, "Quarterly REPORT", "quarterly report", "QuArTeRlY rEpOrT")

    for query in ("quarterly report", "QUARTERLY", "Report qUARTERLY"):
        assert len(found(conn, query)) == 3, query


CASES = [
    ("\u00c4RGER \u00d6L", "\u00e4rger \u00f6l", "German"),
    ("\u041f\u0420\u041e\u0415\u041a\u0422", "\u043f\u0440\u043e\u0435\u043a\u0442", "Russian"),
    ("\u03a3\u039f\u03a6\u038a\u0391", "\u03c3\u03bf\u03c6\u03af\u03b1", "Greek"),
    ("\u0531\u0546\u0531\u0546\u0531\u054d", "\u0561\u0576\u0561\u0576\u0561\u057d", "Armenian"),
    ("\u00c9COLE", "\u00e9cole", "French"),
]


@pytest.mark.parametrize(("upper", "lower", "script"), CASES, ids=[script for *_, script in CASES])
def test_letters_of_other_scripts_match_in_any_case_as_the_database_folds_them(
    conn: psycopg.Connection, upper: str, lower: str, script: str
) -> None:
    """``ILIKE`` folds case by the database's locale: every script with a UTF-8 locale (what the template's image
    and Supabase create a database with), ASCII alone in a database of the ``C`` locale. The test says what is true
    of the database it runs on, and requires the folding where the locale has it."""
    add(conn, upper, lower)
    [(folds,)] = conn.execute("SELECT %s ILIKE %s", (upper, lower)).fetchall()
    [(ctype,)] = conn.execute("SELECT datctype FROM pg_database WHERE datname = current_database()").fetchall()

    assert found(conn, lower) == ([upper, lower] if folds else [lower])
    assert found(conn, upper) == ([upper, lower] if folds else [upper])
    if ctype not in ("C", "POSIX"):
        assert folds, f"{script}: the locale {ctype} folds its letters"


def test_scripts_without_letter_case_and_emoji_are_matched_as_written(conn: psycopg.Connection) -> None:
    add(
        conn,
        "\u4f1a\u8b70\u306e\u30e1\u30e2",  # Japanese
        "\u0645\u0634\u0631\u0648\u0639 \u062c\u062f\u064a\u062f",  # Arabic, written right to left
        "\u05e4\u05e8\u05d5\u05d9\u05e7\u05d8 alpha",  # Hebrew and Latin in one title
        "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645",  # Persian, with the zero-width non-joiner its spelling needs
        "launch \U0001f680 plan",
    )

    assert found(conn, "\u30e1\u30e2") == ["\u4f1a\u8b70\u306e\u30e1\u30e2"]
    assert found(conn, "\u062c\u062f\u064a\u062f \u0645\u0634\u0631\u0648\u0639") == [
        "\u0645\u0634\u0631\u0648\u0639 \u062c\u062f\u064a\u062f"
    ]
    assert found(conn, "alpha \u05e4\u05e8\u05d5\u05d9\u05e7\u05d8") == ["\u05e4\u05e8\u05d5\u05d9\u05e7\u05d8 alpha"]
    assert found(conn, "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645") == [
        "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645"
    ]
    assert found(conn, "\U0001f680") == ["launch \U0001f680 plan"]


def test_a_title_is_found_whichever_form_it_and_the_query_were_typed_in(conn: psycopg.Connection) -> None:
    """A file named on macOS holds decomposed characters (NFD); most keyboards type composed ones (NFC)."""
    composed, decomposed = (
        "R\u00e9sum\u00e9 \ud55c\uae00",
        unicodedata.normalize("NFD", "R\u00e9sum\u00e9 \ud55c\uae00"),
    )
    assert composed != decomposed
    add(conn, composed, decomposed, "Resume")

    for query in (
        "r\u00e9sum\u00e9",
        "re\u0301sume\u0301",
        "\ud55c\uae00",
        unicodedata.normalize("NFD", "\ud55c\uae00"),
    ):
        assert sorted(found(conn, query)) == sorted([composed, decomposed]), repr(query)
    assert found(conn, "resume") == ["Resume"]  # an accent is a different letter: no folding of accents


def test_a_title_typed_with_a_compatibility_ideograph_is_found_by_it(conn: psycopg.Connection) -> None:
    """U+F914 and U+6A02 look the same, and composing rewrites the first to the second. A title is found by the
    character it was typed with, and one typed with the second by either."""
    add(conn, "\uf914 notes", "\u6a02 notes")

    assert found(conn, "\uf914") == ["\uf914 notes", "\u6a02 notes"]
    assert found(conn, "\u6a02") == ["\u6a02 notes"]


def test_two_hundred_combining_marks_are_a_word_like_any_other(conn: psycopg.Connection) -> None:
    marks = "\u0301" * 200
    add(conn, f"a{marks}", "a\u0301", "plain")

    assert found(conn, marks) == [f"a{marks}"]
    assert found(conn, "\u0301") == [f"a{marks}", "a\u0301"]


def test_a_character_that_hides_or_reorders_text_is_only_a_character_to_the_database(conn: psycopg.Connection) -> None:
    """The search module takes such characters out of a query. One that reached the database would find only a
    title that holds it, and break nothing."""
    add(conn, "invoice\u202egnp.exe", "pay\u200bments", "payments")

    assert found(conn, "\u202e") == ["invoice\u202egnp.exe"]
    assert found(conn, "pay\u200bments") == ["pay\u200bments"]
    assert found(conn, "payments") == ["payments"]


def test_a_second_column_is_searched_too(conn: psycopg.Connection) -> None:
    add(conn, "Alpha", description="about beta")
    add(conn, "Beta plan", description=None)
    add(conn, "Gamma", description="alpha and beta together")
    add(conn, "Delta")

    assert found(conn, "beta") == ["Beta plan"]
    assert found(conn, "beta", "description") == ["Beta plan", "Alpha", "Gamma"]  # the title that begins with it first
    assert found(conn, "alpha beta", "description") == ["Alpha", "Gamma"]
    assert found(conn, "delta beta", "description") == []


def test_a_nul_cannot_be_sent_to_postgresql(conn: psycopg.Connection) -> None:
    """Why the search module's normalization drops control characters, and the API refuses a NUL in any body."""
    with pytest.raises(psycopg.DataError):
        found(conn, "a\x00b")
