"""How the two candidate lists of a search become its passages (RAG-05): fused by reciprocal rank, so that what both
meaning and words found comes first, and neighbours of one document joined into one passage."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from uuid import UUID

from app.kernel.text import one_line

# The constant of reciprocal rank fusion: a place counts 1/(K + rank), so that the first few places of a list do not
# outweigh being in both.
RRF_K = 60
CANDIDATES = 50  # of each list
MAX_CHUNKS_IN_PASSAGE = 3
_MAX_LABEL = 200


@dataclass(frozen=True, slots=True)
class Candidate:
    document_id: UUID
    position: int  # of the chunk in its document, from 1
    title: str
    label: str
    text: str
    overlap: int  # its first characters repeat the end of the chunk before it
    starts_run: bool  # nothing of the chunk before it goes on into it
    similarity: float  # the inner product with the query's vector: 1 is the same direction
    lexical: bool  # whether the words of the query found it


@dataclass(frozen=True, slots=True)
class Passage:
    document_id: UUID
    title: str
    label: str
    text: str
    positions: tuple[int, ...]  # of its chunks
    score: float  # of the fusion: higher ranks first, and it compares only within one search
    similarity: float
    lexical: bool = False


def fused(by_meaning: Sequence[Candidate], by_words: Sequence[Candidate]) -> list[tuple[Candidate, float]]:
    """Every candidate of either list with its fused score, best first; ties broken the same way every time."""
    found: dict[tuple[UUID, int], Candidate] = {}
    scores: dict[tuple[UUID, int], float] = {}
    for ranked, lexical in ((by_meaning, False), (by_words, True)):
        for rank, candidate in enumerate(ranked, start=1):
            key = (candidate.document_id, candidate.position)
            kept = found.get(key, candidate)
            found[key] = replace(kept, lexical=True) if lexical else kept
            scores[key] = scores.get(key, 0.0) + 1 / (RRF_K + rank)
    order = sorted(found, key=lambda key: (-scores[key], -found[key].similarity, key))
    return [(found[key], scores[key]) for key in order]


def passages_of(scored: Sequence[tuple[Candidate, float]], limit: int) -> list[Passage]:
    """At most ``limit`` passages, best first. A candidate next to a passage of its document joins it, up to
    ``MAX_CHUNKS_IN_PASSAGE`` chunks, and takes no place of its own."""
    groups: list[list[tuple[Candidate, float]]] = []
    for candidate, score in scored:
        beside = [group for group in groups if _beside(group, candidate)]
        entry = (candidate, score)
        if len(beside) == 2 and len(beside[0]) + len(beside[1]) < MAX_CHUNKS_IN_PASSAGE:
            beside[0].extend([entry, *beside[1]])
            groups.remove(beside[1])
        elif joinable := next((group for group in beside if len(group) < MAX_CHUNKS_IN_PASSAGE), None):
            joinable.append(entry)
        elif len(groups) < limit:
            groups.append([entry])
    return [_passage(group) for group in groups]


def _beside(group: list[tuple[Candidate, float]], candidate: Candidate) -> bool:
    return group[0][0].document_id == candidate.document_id and any(
        abs(other.position - candidate.position) == 1 for other, _ in group
    )


def _passage(group: list[tuple[Candidate, float]]) -> Passage:
    chunks = sorted((candidate for candidate, _ in group), key=lambda candidate: candidate.position)
    first = chunks[0]
    text = first.text + "".join(
        ("\n\n" if chunk.starts_run else "") + chunk.text[chunk.overlap :] for chunk in chunks[1:]
    )
    labels = dict.fromkeys(chunk.label for chunk in chunks if chunk.label)
    return Passage(
        document_id=first.document_id,
        title=first.title,
        label=one_line(", ".join(labels), _MAX_LABEL),
        text=text,
        positions=tuple(chunk.position for chunk in chunks),
        score=max(score for _, score in group),
        similarity=max(chunk.similarity for chunk in chunks),
        lexical=any(chunk.lexical for chunk in chunks),
    )
