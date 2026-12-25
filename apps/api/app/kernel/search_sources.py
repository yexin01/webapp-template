"""Finding the application's own rows (FIND-01, FIND-04): how a module says its rows are found, and the one way a
title is matched.

A module declares a ``SearchSource`` in ``Contribution.search_sources``: a kind, a label, the permission that reads the
rows, a function that finds them with the caller's context, and the page that shows them. The search module asks each
source the caller may read, and makes a ``SearchHit`` of every row the source found (``SearchSource.hit``), so that a
hit's kind and page are the declared ones.

The function reads through its module's own service and repository, with the tenant predicates of the module's list,
and builds its SQL with ``title_match``. No module escapes a query or orders hits by rules of its own.

The rules of a declaration and of a hit are here, not in the module that searches, so that a module that breaks one
fails in every app, when it is composed.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.kernel.authorization import Permission
from app.kernel.tenancy import TenantContext
from app.kernel.text import one_line

MAX_KIND_LENGTH = 40
MAX_LABEL_LENGTH = 40
MAX_ID_LENGTH = 200
MAX_TITLE_LENGTH = 200
# The title of a hit whose own shows nothing: a hit is a link, and a link has a name.
UNTITLED = "Untitled"
MAX_SNIPPET_LENGTH = 300
MAX_PATH_LENGTH = 500
# The most different words of one query: each is one more pass over every title read.
MAX_WORDS = 10
# Where a page that opens one row takes the row's id: "/things/{id}".
ID = "{id}"

_KIND = re.compile(rf"[a-z][a-z0-9_]{{0,{MAX_KIND_LENGTH - 1}}}")
# A path of this application: one "/" first, never two (that names another host), and visible ASCII without "\",
# which browsers read as "/". The rule a notice's link keeps (``app.kernel.notices``).
_PATH = re.compile(r"/(?!/)[!-\[\]-~]*")
_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
# A column, as a module's own code names it: "name", or "d.title".
_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]*(?:\.[a-z_][a-z0-9_]*)?")
# The escape character is named, so that the pattern means the same whatever the server's default is. The literal
# is one backslash to a server whose standard_conforming_strings is on, PostgreSQL's default since 9.1.
_ILIKE = "ILIKE %s ESCAPE '\\'"


def is_app_path(path: str) -> bool:
    """Whether ``path`` is a path of this application, never another address (SEC-14).

    It begins with one ``/``, holds only visible ASCII without a backslash (so no scheme, no host, no space and no
    control character: anything else is written percent-encoded), is at most 500 characters, and has no empty,
    ``.`` or ``..`` step, encoded ones included: a browser that normalizes ``/.//host`` is left with ``//host``.
    """
    if len(path) > MAX_PATH_LENGTH or not _PATH.fullmatch(path):
        return False
    steps = path.split("?")[0].split("#")[0].lower().replace("%2e", ".").split("/")[1:]
    return all(step not in ("", ".", "..") for step in steps[:-1]) and steps[-1] not in (".", "..")


def is_kind(kind: object) -> bool:
    """Whether ``kind`` can name the rows of a source: a lower-case word, as ``projects`` or ``blog_posts``."""
    return isinstance(kind, str) and _KIND.fullmatch(kind) is not None


def _check_kind(kind: str) -> None:
    if not is_kind(kind):
        raise ValueError(f"a search kind is a lower-case word of at most {MAX_KIND_LENGTH} characters: {kind!r}")


def _encoded(text: str) -> str:
    """``text`` as one step of a path: all but letters, digits and ``-._~`` percent-encoded (RFC 3986)."""
    return "".join(
        char if char in _UNRESERVED else "".join(f"%{byte:02X}" for byte in char.encode("utf-8", "surrogatepass"))
        for char in text
    )


@dataclass(frozen=True, slots=True)
class Found:
    """One row a source found: what its search function returns. ``snippet`` may say more about the row, in the
    words of whoever wrote it; a source that has nothing to add leaves it empty."""

    id: UUID | str
    title: str
    updated_at: datetime
    snippet: str = ""


@dataclass(frozen=True, slots=True)
class SearchHit:
    """One row of the application, as a search answers it (FIND-01, FIND-06).

    ``title`` and ``snippet`` are text somebody wrote: each becomes one line without the characters that hide or
    reorder text, and what is too long is cut. ``path`` is a path of this application: the page that shows the row.
    A hit that breaks a rule cannot be built (``ValueError``).
    """

    kind: str
    id: str
    title: str
    snippet: str
    path: str
    updated_at: datetime

    def __post_init__(self) -> None:
        _check_kind(self.kind)
        if not isinstance(self.id, str) or not self.id or one_line(self.id, MAX_ID_LENGTH) != self.id:
            raise ValueError(f"the id of a hit of {self.kind!r} is not 1 to {MAX_ID_LENGTH} characters on one line")
        object.__setattr__(self, "title", one_line(self.title, MAX_TITLE_LENGTH) or UNTITLED)
        object.__setattr__(self, "snippet", one_line(self.snippet, MAX_SNIPPET_LENGTH))
        if not is_app_path(self.path):
            raise ValueError(f"the path of a hit of {self.kind!r} is not a path of this application")


@dataclass(frozen=True, slots=True)
class SearchSource:
    """How the rows of one kind are found (FIND-01).

    ``kind`` names them in a request and an answer: a lower-case word, declared once in the application. ``label``
    says it to a person. ``permission`` is the one that reads the rows: a caller who does not hold it is not asked,
    and gets no group of that kind. ``search(ctx, query, limit)`` returns at most ``limit`` rows, the best first,
    read with the caller's context through the module's own service (FIND-02). ``path`` is the page that shows the
    rows; where that page can open one row by its address, it names the row with ``{id}``.
    """

    kind: str
    label: str
    permission: Permission
    search: Callable[[TenantContext, str, int], Sequence[Found]]
    path: str

    def __post_init__(self) -> None:
        _check_kind(self.kind)
        if not isinstance(self.label, str) or not self.label or one_line(self.label, MAX_LABEL_LENGTH) != self.label:
            raise ValueError(f"the label of {self.kind!r} is not 1 to {MAX_LABEL_LENGTH} characters on one line")
        if not isinstance(self.permission, Permission):
            raise ValueError(f"the permission of {self.kind!r} is not a Permission")
        if not callable(self.search):
            raise ValueError(f"the search of {self.kind!r} is not a function")
        # With any id in place it is a path, and nothing else of it is left for a row to fill in.
        named = self.path.replace(ID, "0") if isinstance(self.path, str) else ""
        if "{" in named or "}" in named or not is_app_path(named):
            raise ValueError(f"the path of {self.kind!r} is not a path of this application")

    def hit(self, found: Found) -> SearchHit:
        """The hit of one row this source found: of its kind, on its page. ``ValueError`` for a row whose id leaves
        no path of this application, which is checked again here, for every hit."""
        row_id = str(found.id)
        return SearchHit(
            self.kind, row_id, found.title, found.snippet, self.path.replace(ID, _encoded(row_id)), found.updated_at
        )


class SearchSources:
    """The sources the modules declare (``Contribution.search_sources``), in the order they declare them."""

    def __init__(self) -> None:
        self._sources: dict[str, SearchSource] = {}

    def register(self, sources: Iterable[SearchSource]) -> None:
        for source in sources:
            if source.kind in self._sources:
                raise ValueError(f"search kind {source.kind!r} is declared twice")
            self._sources[source.kind] = source

    def all(self) -> list[SearchSource]:
        return list(self._sources.values())


@dataclass(frozen=True, slots=True)
class TitleMatch:
    """The SQL of one search by title: a predicate and an order, each with its parameters in the order its
    placeholders (``%s``) stand. Nothing of the query is in the SQL."""

    where: str
    where_params: tuple[str, ...]
    order_by: str
    order_params: tuple[str, ...]


def _escaped(text: str) -> str:
    """``text`` as a ``LIKE`` pattern that means itself: the escape character first, then the two wildcards."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _forms(text: str) -> tuple[str, ...]:
    """``text`` as typed, composed (NFC) and decomposed (NFD), each once.

    A title is stored as it was typed, so no single form of a query finds every title: a file named on macOS holds
    ``e`` and a combining accent where another keyboard types one character, and composing rewrites the CJK
    compatibility ideographs. Text of one form (ASCII, most scripts) gives one.
    """
    return tuple(dict.fromkeys((text, unicodedata.normalize("NFC", text), unicodedata.normalize("NFD", text))))


def _any(columns: Sequence[str], patterns: Sequence[str]) -> tuple[str, list[str]]:
    """The test that one of ``columns`` matches one of ``patterns``, in parentheses, and its parameters."""
    tests = [(f"{column} {_ILIKE}", pattern) for column in columns for pattern in patterns]
    return f"({' OR '.join(test for test, _ in tests)})", [pattern for _, pattern in tests]


def title_match(query: str, column: str, *also: str, newest: str, tiebreak: str = "id") -> TitleMatch:
    """How rows are matched by title, and ordered (FIND-04): the one function every source uses.

    ``query`` is the search module's normalized query: what a person typed, without hidden characters, its words
    separated by one space. Every different word must be in ``column``, or in one of the columns of ``also``, in
    any letter case (``ILIKE``, which folds case as the database's locale does). The wildcards of ``LIKE`` and its
    escape character are escaped, so ``%`` finds a percent sign. Rows whose ``column`` begins with the query come
    first, then the newest by the column ``newest``, then by ``tiebreak``, so that the order is one order.

    The columns are named by the module's code. They are still checked to be plain identifiers, since they are
    written into the SQL; everything of the query is a parameter. ``ValueError`` for a column that is none, for a
    query without a word, and for one with more than ``MAX_WORDS`` different words.

    A repository joins the predicate to its own tenant predicate::

        match = title_match(query, "name", newest="created_at")
        where, params = tenant_filter(ctx)
        sql = f"SELECT ... WHERE {where} AND {match.where} ORDER BY {match.order_by} LIMIT %s"
        rows = execute(sql, (*params, *match.where_params, *match.order_params, limit))
    """
    columns = (column, *also)
    for name in (*columns, newest, tiebreak):
        if not isinstance(name, str) or not _IDENTIFIER.fullmatch(name):
            raise ValueError("a column of a search is a plain identifier, such as name or d.title")
    words = list(dict.fromkeys(query.split()))
    if not words:
        raise ValueError("a search needs a word")
    if len(words) > MAX_WORDS:
        raise ValueError(f"a search has at most {MAX_WORDS} different words")
    clauses: list[str] = []
    where_params: list[str] = []
    for word in words:
        clause, patterns = _any(columns, [f"%{_escaped(form)}%" for form in _forms(word)])
        # One test needs no parentheses of its own: the predicate as a whole has them.
        clauses.append(clause[1:-1] if len(patterns) == 1 else clause)
        where_params += patterns
    begins, order_params = _any((column,), [f"{_escaped(form)}%" for form in _forms(" ".join(query.split()))])
    return TitleMatch(
        where=f"({' AND '.join(clauses)})",
        where_params=tuple(where_params),
        order_by=f"{begins} DESC, {newest} DESC, {tiebreak} DESC",
        order_params=tuple(order_params),
    )
