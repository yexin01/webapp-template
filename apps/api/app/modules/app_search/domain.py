"""What a search over the application's rows may ask for, and what it answers (FIND-03, FIND-05).

The rules of a source and of a hit, and the one way a title is matched, are the kernel's
(``app.kernel.search_sources``): every module that declares a source uses them. Standard library and kernel only.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.kernel.authorization import ALL_ROLES, Permission
from app.kernel.errors import InvalidRequestError
from app.kernel.search_sources import MAX_WORDS, SearchHit, is_kind
from app.kernel.text import visible

# Anyone signed in may search. What a search finds is decided source by source, by the permission that reads the
# rows of each (``SearchSource.permission``) and by the tenant predicates of its module.
SEARCH_RUN = Permission("search:run", personal=True, org_roles=ALL_ROLES)

MIN_QUERY_LENGTH = 2
MAX_QUERY_LENGTH = 200
DEFAULT_LIMIT = 5
MAX_LIMIT = 20
MAX_KINDS = 20
# What may be sent as a query before it is normalized: 200 characters typed decomposed, with room for spaces, and
# little enough that normalizing it costs nothing.
MAX_RAW_QUERY_LENGTH = 1_000


def normalize_query(text: str) -> str:
    """``text`` as it is searched: without control characters and the characters that hide or reorder text
    (``kernel.text.visible``), each run of whitespace one space, none at either end.

    The spelling stays as typed. Titles are stored as typed, so no one form finds them all, and the kernel's
    function matches the query as typed, composed (NFC) and decomposed (``title_match``). Only the length is
    counted composed (``query_problem``).
    """
    return " ".join(visible(text).split())


def query_problem(query: str) -> str | None:
    """Why the normalized ``query`` is not searched, in words that never repeat it (FIND-03); None when it is.

    The length is the composed one (NFC): what a person counts, however the keyboard wrote an accent.
    """
    if not MIN_QUERY_LENGTH <= len(unicodedata.normalize("NFC", query)) <= MAX_QUERY_LENGTH:
        return f"A search has {MIN_QUERY_LENGTH} to {MAX_QUERY_LENGTH} characters."
    if len(set(query.split())) > MAX_WORDS:
        return f"A search has at most {MAX_WORDS} different words."
    return None


def kinds_problem(kinds: Sequence[str]) -> str | None:
    """Why ``kinds`` cannot narrow a search, or None. A kind that no module declares is no problem: it has no
    group in the answer, like one the caller may not read."""
    if len(kinds) > MAX_KINDS:
        return f"Name at most {MAX_KINDS} kinds."
    if not all(is_kind(kind) for kind in kinds):
        return "A kind is a lower-case word, such as projects."
    return None


@dataclass(frozen=True, slots=True)
class Search:
    """What to search for. Once made it is valid: the query is normalized and within its bounds.

    ``kinds`` narrows the search to those kinds; without any, every kind is asked. ``limit`` is the most hits of
    each kind. Its repr leaves out the query, which says what a person is looking for (FIND-03).
    """

    query: str = field(repr=False)
    kinds: tuple[str, ...] = ()
    limit: int = DEFAULT_LIMIT

    def __post_init__(self) -> None:
        query = normalize_query(self.query) if len(self.query) <= MAX_RAW_QUERY_LENGTH else ""
        if (problem := query_problem(query) or kinds_problem(self.kinds)) is not None:
            raise InvalidRequestError(problem)
        if not 1 <= self.limit <= MAX_LIMIT:
            raise InvalidRequestError(f"Ask for 1 to {MAX_LIMIT} hits of each kind.")
        object.__setattr__(self, "query", query)
        object.__setattr__(self, "kinds", tuple(dict.fromkeys(self.kinds)))

    def wants(self, kind: str) -> bool:
        return not self.kinds or kind in self.kinds


@dataclass(frozen=True, slots=True)
class Group:
    """What one source answered: the hits of one kind, the best first (FIND-04).

    ``more`` says the source found more than the hits asked for. ``failed`` says the source raised or took too
    long: the group has no hits then, and the other kinds answered (FIND-05).
    """

    kind: str
    label: str
    hits: tuple[SearchHit, ...]
    more: bool = False
    failed: bool = False
