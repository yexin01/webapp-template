"""Reranking rules (RRK-02, RRK-04): what a call may hold, what of it is sent, and which answer is an order.

A call is bounded before it costs: a query of bounded length and at most ``MAX_DOCUMENTS`` documents, each cut to a
number of characters. Of those, a provider is sent each distinct text once and no empty one, so the list it ranks is
not the caller's list. ``prepare`` remembers where each text stood, and ``ordered`` turns the provider's ranking back
into an order of the caller's documents that names every one of them exactly once.

A provider's answer is checked before it is used (``checked``): one that is not an order of what was sent is the
provider's failure, never a wrong order. Standard library and kernel only.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from app.kernel.authorization import ALL_ROLES, Permission
from app.kernel.errors import InvalidRequestError
from app.kernel.text import shows_something, visible

# Anyone signed in may rerank: a call reads nothing of a tenant, and its cost is bounded by limits.
RERANK_RUN = Permission("rerank:run", personal=True, org_roles=ALL_ROLES)

MAX_QUERY_LENGTH = 1_000
MAX_DOCUMENTS = 100
# What may be sent as a query before it is cleaned: far more than one can hold, and little enough that cleaning it
# costs nothing.
MAX_RAW_QUERY_LENGTH = 4_000
# How many of another module's search results the reranker reads, from the first (ADR-0010 G5, item 3): one call per
# search, and what it costs has this ceiling.
SEARCH_CANDIDATES = 40


@dataclass(frozen=True, slots=True)
class Ranked:
    """One document of a call: its place in the list that was given, from 0, and its score.

    A score is the provider's own. It orders the documents of one call; it compares nothing across calls or providers
    (RRK-04).
    """

    index: int
    score: float


@dataclass(frozen=True, slots=True)
class Prepared:
    """What a provider is sent of a call's documents, and where each of the caller's stands in it.

    Its repr leaves out the texts: they are the caller's own, and belong in no log line or trace (RRK-05).
    """

    sent: tuple[str, ...] = field(repr=False)  # cleaned and cut; each distinct text once, none empty
    places: tuple[tuple[int, ...], ...]  # for each text sent, the caller's indexes that hold it, in their order
    empty: tuple[int, ...]  # the caller's indexes of the documents that show nothing, in their order


class NotAnOrderError(ValueError):
    """A ranking that is not an order of the documents that were sent (RRK-04). Its words name the kind of fault and
    nothing the provider said."""


def clean_query(text: str) -> str:
    """``text`` as a provider is sent it: without the characters that hide or reorder text (``kernel.text.visible``),
    on one line, each run of whitespace one space. Cleaning what this gives gives it back.

    ``InvalidRequestError`` unless 1 to ``MAX_QUERY_LENGTH`` characters are left, something of them that can be seen
    (``kernel.text.shows_something``). The error does not repeat the text.
    """
    # One space for each run of whitespace before ``visible`` reads the text too: a selector after a space that is not
    # ASCII is kept by it, and would be left alone once the space is one, so that a second cleaning removed it.
    query = " ".join(visible(" ".join(text.split())).split()) if len(text) <= MAX_RAW_QUERY_LENGTH else ""
    if not (shows_something(query) and len(query) <= MAX_QUERY_LENGTH):
        raise InvalidRequestError(f"A query has 1 to {MAX_QUERY_LENGTH} characters.")
    return query


def prepare(documents: Sequence[str], max_characters: int) -> Prepared:
    """What to send of ``documents`` (RRK-02), so that one call's cost has a ceiling whatever a caller gives.

    Each document is cleaned (``kernel.text.visible``, no whitespace around it) and cut to ``max_characters``. One that
    shows nothing is set aside: a provider is not paid to read it, and some refuse it. The same text twice is sent
    once, where its first copy stood; texts that differ only past the cut are the same text.

    ``InvalidRequestError`` unless there are 1 to ``MAX_DOCUMENTS`` documents.
    """
    if not 1 <= len(documents) <= MAX_DOCUMENTS:
        raise InvalidRequestError(f"Give 1 to {MAX_DOCUMENTS} documents.")
    places: dict[str, list[int]] = {}
    empty: list[int] = []
    for index, document in enumerate(documents):
        # The cut can end after a space: without it the text is the one that ends before the space.
        text = visible(document).strip()[:max_characters].rstrip()
        if shows_something(text):
            places.setdefault(text, []).append(index)
        else:
            empty.append(index)
    return Prepared(tuple(places), tuple(tuple(held) for held in places.values()), tuple(empty))


def checked(answer: Iterable[tuple[object, object]], count: int) -> tuple[Ranked, ...]:
    """A provider's answer for the ``count`` documents it was sent, as the ``(index, score)`` pairs its JSON held:
    one ``Ranked`` for each document, best first, equal scores in the provider's order.

    ``NotAnOrderError`` (RRK-04) for an index that is not a whole number of the list, one named twice, one missing, or
    a score that is not a finite number. Nothing is guessed: a string that looks like a number is not one, and neither
    is ``true``.
    """
    ranking: list[Ranked] = []
    for index, score in answer:
        if len(ranking) == count:  # before more of an answer that cannot be an order is read
            raise NotAnOrderError("more results than documents")
        # ``type`` and not ``isinstance``: ``True`` is an ``int`` to the latter.
        if type(index) is not int:
            raise NotAnOrderError("an index that is not a whole number")
        if not (type(score) is int or type(score) is float):
            raise NotAnOrderError("a score that is not a number")
        try:
            ranking.append(Ranked(index, float(score)))
        except OverflowError:  # a whole number larger than a float holds
            raise NotAnOrderError("a score that is not a finite number") from None
    return _best_first(ranking, count)


def ordered(prepared: Prepared, ranking: Sequence[Ranked]) -> tuple[Ranked, ...]:
    """The order of a call's documents (RRK-02), from the ``ranking`` of what was sent of them: every index of the
    caller's list exactly once, best first.

    Documents with the same text stand side by side, in the caller's order, with the one score their text got. The
    empty ones come last, in the caller's order, with the lowest score of the call, or 0 where that is higher: a score
    never rises along the order.

    ``NotAnOrderError`` when ``ranking`` is not an order of ``prepared.sent``, so that an adapter which builds one by
    hand cannot make a call lose a document.
    """
    best_first = _best_first(ranking, len(prepared.sent))
    full = [Ranked(index, ranked.score) for ranked in best_first for index in prepared.places[ranked.index]]
    lowest = min((ranked.score for ranked in best_first), default=0.0)
    full.extend(Ranked(index, min(0.0, lowest)) for index in prepared.empty)
    return tuple(full)


def _best_first(ranking: Sequence[Ranked], count: int) -> tuple[Ranked, ...]:
    """``ranking`` by score, highest first and equal ones as they came, once it is known to name each of ``count``
    documents exactly once with a finite score."""
    named = [False] * count
    for ranked in ranking:
        if not 0 <= ranked.index < count:
            raise NotAnOrderError("an index out of range")
        if named[ranked.index]:
            raise NotAnOrderError("an index named twice")
        if not math.isfinite(ranked.score):
            raise NotAnOrderError("a score that is not a finite number")
        named[ranked.index] = True
    if len(ranking) != count:
        raise NotAnOrderError("an index is missing")
    return tuple(sorted(ranking, key=lambda ranked: -ranked.score))
