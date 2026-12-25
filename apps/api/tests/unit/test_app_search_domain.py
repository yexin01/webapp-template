"""What a search over the application's rows may ask for (FIND-03): the query as it is searched, its bounds, the
kinds and the number of hits. No database."""

from __future__ import annotations

import unicodedata
import uuid

import pytest

from app.kernel.authorization import is_allowed
from app.kernel.errors import InvalidRequestError
from app.kernel.search_sources import MAX_WORDS
from app.kernel.tenancy import ContextKind, Role, TenantContext
from app.modules.app_search.domain import (
    DEFAULT_LIMIT,
    MAX_KINDS,
    MAX_LIMIT,
    MAX_QUERY_LENGTH,
    MAX_RAW_QUERY_LENGTH,
    MIN_QUERY_LENGTH,
    SEARCH_RUN,
    Group,
    Search,
    kinds_problem,
    normalize_query,
    query_problem,
)

ACUTE = "\u0301"  # a combining mark: with the letter before it, one character once composed


def personal_ctx() -> TenantContext:
    return TenantContext(user_id=uuid.uuid4(), external_user_id="user_a", kind=ContextKind.PERSONAL)


def org_ctx(role: Role) -> TenantContext:
    return TenantContext(uuid.uuid4(), "user_a", ContextKind.ORGANIZATION, uuid.uuid4(), "org_x", role)


def test_the_bounds_are_those_of_the_specification() -> None:
    """FIND-03, §15.3: 2 to 200 characters, 1 to 20 hits for each kind, five when none is asked."""
    assert (MIN_QUERY_LENGTH, MAX_QUERY_LENGTH, DEFAULT_LIMIT, MAX_LIMIT) == (2, 200, 5, 20)


def test_everyone_signed_in_may_search() -> None:
    """FIND-03: `search:run` in the personal context and for every role of an organization. What a search finds is
    decided by each source's own permission."""
    assert SEARCH_RUN.name == "search:run"
    assert is_allowed(personal_ctx(), SEARCH_RUN)
    assert all(is_allowed(org_ctx(role), SEARCH_RUN) for role in Role)


@pytest.mark.parametrize(
    ("typed", "searched"),
    [
        ("  two   words ", "two words"),
        ("two\twords\nthree", "two words three"),
        ("two\r\nwords\u2028three\u00a0four", "two words three four"),
        ("be\x07ll", "bell"),  # a control character
        ("zero\u200bwidth", "zerowidth"),  # shows nothing
        ("re\u202eversed", "reversed"),  # reorders what follows
        ("tag\U000e0041ged", "tagged"),  # a tag character, which can spell hidden text
        ('O\'Brien "quoted" 100% a_b c\\d ;--', 'O\'Brien "quoted" 100% a_b c\\d ;--'),  # only text, kept
        # Full-width letters stay; the ideographic space between them separates words.
        (
            "\uff26\uff35\uff2c\uff2c\u3000\uff57\uff49\uff44\uff54\uff48",
            "\uff26\uff35\uff2c\uff2c \uff57\uff49\uff44\uff54\uff48",
        ),
    ],
)
def test_a_query_is_searched_without_hidden_characters_and_with_single_spaces(typed: str, searched: str) -> None:
    """FIND-03: control characters and the characters that hide or reorder text are gone, each run of whitespace is
    one space. Quotes, operators and the wildcards of LIKE are text like any other."""
    assert normalize_query(typed) == searched


@pytest.mark.parametrize("typed", ["cafe" + ACUTE, "caf\u00e9", "\uf914", "\u212b"])
def test_the_spelling_of_a_query_stays_as_it_was_typed(typed: str) -> None:
    """A title is stored as typed, so the kernel's function matches a query as typed, composed and decomposed
    (``title_match``). Composing here would lose the typed form: of a compatibility ideograph, for one."""
    assert normalize_query(typed) == typed


@pytest.mark.parametrize("typed", ["", "   ", "\t\n", "\u200b\u2060", "\x00\x01", "\u202e\u202c"])
def test_a_query_of_nothing_visible_is_empty(typed: str) -> None:
    assert normalize_query(typed) == ""
    assert query_problem(normalize_query(typed)) is not None


@pytest.mark.parametrize(
    "query",
    [
        "ab",
        "猫猫",
        "a b",
        "x" * 200,
        ("e" + ACUTE) * 200,  # 400 code points, 200 characters once composed
        ACUTE * 200,  # 200 combining marks with no letter to stand on
        "\u05e9\u05dc\u05d5\u05dd",  # right to left
        "ab " * 50,  # one word, fifty times
        " ".join(f"w{n}" for n in range(MAX_WORDS)),
        "%_",
        "\\\\",
        "';--",
    ],
)
def test_a_query_within_the_bounds_is_searched(query: str) -> None:
    """FIND-03: the length is that of the composed query (NFC), and the words counted are the different ones."""
    assert query_problem(normalize_query(query)) is None


@pytest.mark.parametrize(
    "query",
    [
        "a",
        "猫",
        "e" + ACUTE,  # two code points, one character
        "x" * 201,
        ("e" + ACUTE) * 201,
        ACUTE * 201,
        " ".join(f"w{n}" for n in range(MAX_WORDS + 1)),
    ],
)
def test_a_query_outside_the_bounds_is_refused_in_words_that_never_repeat_it(query: str) -> None:
    """FIND-03: one character, 201, and more different words than one search matches. The refusal says the rule and
    nothing of what was typed."""
    assert query_problem(normalize_query(query)) in (
        f"A search has {MIN_QUERY_LENGTH} to {MAX_QUERY_LENGTH} characters.",
        f"A search has at most {MAX_WORDS} different words.",
    )


def test_the_length_of_a_query_is_counted_composed() -> None:
    """A person counts characters, not code points: 200 accented letters typed decomposed are 200."""
    decomposed = unicodedata.normalize("NFD", "é" * 200)
    assert len(decomposed) == 400
    assert query_problem(decomposed) is None
    assert query_problem(decomposed + "x") is not None


def test_a_search_is_valid_once_made() -> None:
    """The query is normalized, the kinds are each named once in the order given, and five hits are asked."""
    search = Search(query="  Road\u200bmap   2027 ", kinds=("projects", "files", "projects"))
    assert (search.query, search.kinds, search.limit) == ("Roadmap 2027", ("projects", "files"), 5)


def test_a_search_without_kinds_asks_every_kind() -> None:
    assert Search(query="ab").kinds == ()
    assert Search(query="ab").wants("anything")
    narrowed = Search(query="ab", kinds=("files",))
    assert narrowed.wants("files")
    assert not narrowed.wants("projects")


@pytest.mark.parametrize(
    "fields",
    [
        {"query": "a"},
        {"query": ""},
        {"query": "x" * 201},
        {"query": "x" * (MAX_RAW_QUERY_LENGTH + 1)},
        {"query": "ab " + " " * MAX_RAW_QUERY_LENGTH},  # two characters, and too much to normalize
        {"query": " ".join(f"w{n}" for n in range(MAX_WORDS + 1))},
        {"query": "ab", "limit": 0},
        {"query": "ab", "limit": MAX_LIMIT + 1},
        {"query": "ab", "kinds": tuple(f"k{n}" for n in range(MAX_KINDS + 1))},
        {"query": "ab", "kinds": ("Projects",)},
        {"query": "ab", "kinds": ("",)},
        {"query": "ab", "kinds": ("my projects",)},
        {"query": "ab", "kinds": ("x" * 41,)},
    ],
    ids=lambda fields: ", ".join(f"{k}={str(v)[:24]!r}" for k, v in fields.items()),
)
def test_a_search_outside_the_bounds_cannot_be_made(fields: dict[str, object]) -> None:
    """FIND-03: for the callers that do not come through the route, whose request model refuses the same with 422."""
    with pytest.raises(InvalidRequestError):
        Search(**fields)  # type: ignore[arg-type]


def test_as_many_kinds_as_the_bound_are_accepted() -> None:
    kinds = tuple(f"k{n}" for n in range(MAX_KINDS))
    assert kinds_problem(kinds) is None
    assert Search(query="ab", kinds=kinds, limit=MAX_LIMIT).kinds == kinds


def test_the_text_of_a_search_says_nothing_of_the_query() -> None:
    """FIND-03: a search that ends up in a log line or an error by its repr gives away nothing typed."""
    search = Search(query="salary review", kinds=("files",), limit=3)
    assert "salary" not in repr(search)
    assert "review" not in repr(search)
    assert "files" in repr(search)


def test_a_group_is_what_one_source_answered() -> None:
    answered = Group(kind="projects", label="Projects", hits=())
    assert (answered.more, answered.failed) == (False, False)
    failed = Group(kind="files", label="Files", hits=(), failed=True)
    assert failed.failed
    assert not failed.hits
