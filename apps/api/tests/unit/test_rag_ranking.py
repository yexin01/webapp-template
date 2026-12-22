"""How two lists of candidates become passages (RAG-05): fused by reciprocal rank, neighbours of one document joined
into one passage, without the text they share."""

from __future__ import annotations

from uuid import UUID

from app.modules.rag.domain import (
    MAX_CHUNKS_IN_PASSAGE,
    RRF_K,
    Candidate,
    Chunk,
    fused,
    passages_of,
    split_into_passages,
)

FIRST = UUID(int=1)
SECOND = UUID(int=2)


def candidate(
    document: UUID = FIRST,
    position: int = 1,
    text: str = "",
    *,
    overlap: int = 0,
    starts_run: bool = False,
    label: str = "",
    similarity: float = 0.5,
) -> Candidate:
    return Candidate(
        document_id=document,
        position=position,
        title=f"Document {document.int}",
        label=label,
        text=text or f"text {position}",
        overlap=overlap,
        starts_run=starts_run,
        similarity=similarity,
        lexical=False,
    )


def places(scored: list[tuple[Candidate, float]]) -> list[tuple[int, int]]:
    return [(c.document_id.int, c.position) for c, _ in scored]


def test_what_both_lists_found_comes_first() -> None:
    a, b, c = candidate(position=1), candidate(position=5), candidate(position=9)
    scored = fused([a, b], [c, b])
    assert places(scored) == [(1, 5), (1, 1), (1, 9)]
    scores = [score for _, score in scored]
    assert scores[0] == 1 / (RRF_K + 2) + 1 / (RRF_K + 2)
    assert scores[1] == 1 / (RRF_K + 1)


def test_a_candidate_the_words_found_says_so_and_keeps_its_similarity() -> None:
    only_meaning, both = candidate(position=1, similarity=0.4), candidate(position=5, similarity=0.9)
    by_words = [candidate(position=5, similarity=0.9)]
    scored = {c.position: c for c, _ in fused([only_meaning, both], by_words)}
    assert not scored[1].lexical
    assert scored[5].lexical
    assert scored[5].similarity == 0.9


def test_equal_scores_are_ordered_the_same_way_every_time() -> None:
    scored = fused([candidate(SECOND, 1, similarity=0.2)], [candidate(FIRST, 1, similarity=0.2)])
    assert places(scored) == [(1, 1), (2, 1)]


def test_neighbours_of_one_document_are_one_passage_without_the_repeated_text() -> None:
    first = candidate(position=1, text="alpha beta", label="Page 1")
    second = candidate(position=2, text="beta\n\ngamma", overlap=4, label="Page 2", similarity=0.9)
    other = candidate(SECOND, 2, text="delta")
    passages = passages_of(fused([second, other, first], []), limit=8)
    assert [(p.document_id, p.positions) for p in passages] == [(FIRST, (1, 2)), (SECOND, (2,))]
    assert passages[0].text == "alpha beta\n\ngamma"
    assert passages[0].label == "Page 1, Page 2"
    assert passages[0].similarity == 0.9
    assert passages[0].score == 1 / (RRF_K + 1)


def test_a_passage_holds_at_most_three_chunks() -> None:
    chunks = [candidate(position=n) for n in range(1, 8)]
    passages = passages_of(fused(chunks, []), limit=8)
    assert [p.positions for p in passages] == [(1, 2, 3), (4, 5, 6), (7,)]
    assert all(len(p.positions) <= MAX_CHUNKS_IN_PASSAGE for p in passages)


def test_a_chunk_between_two_passages_joins_them_when_they_fit() -> None:
    passages = passages_of(fused([candidate(position=3), candidate(position=5), candidate(position=4)], []), limit=8)
    assert [p.positions for p in passages] == [(3, 4, 5)]


def test_chunks_that_are_apart_or_of_two_documents_stay_apart() -> None:
    passages = passages_of(fused([candidate(position=1), candidate(position=3), candidate(SECOND, 2)], []), limit=8)
    assert [p.positions for p in passages] == [(1,), (3,), (2,)]


def test_the_limit_counts_passages_and_a_neighbour_still_joins_one() -> None:
    ranked = [candidate(position=1), candidate(position=10), candidate(position=20), candidate(position=2)]
    passages = passages_of(fused(ranked, []), limit=2)
    assert [p.positions for p in passages] == [(1, 2), (10,)]


def joined(chunks: list[Chunk]) -> str:
    """The text of the one passage a search makes of all of a document's ``chunks``."""
    found = [
        candidate(position=n, text=c.text, overlap=c.overlap, starts_run=c.starts_run, label=c.label)
        for n, c in enumerate(chunks, start=1)
    ]
    assert len(found) <= MAX_CHUNKS_IN_PASSAGE
    [passage] = passages_of(fused(found, []), limit=1)
    return passage.text


def test_neighbours_of_two_parts_are_joined_with_a_blank_line_between_them() -> None:
    first, second = "alpha " * 150 + "omega", "beta " * 150 + "end."
    chunks = split_into_passages([("Page 1", first), ("Page 2", second)])
    assert [c.label for c in chunks] == ["Page 1", "Page 2"]

    assert joined(chunks) == f"{first}\n\n{second}"


def test_a_long_part_and_a_short_one_after_it_are_not_glued() -> None:
    long = "word " * 200 + "omega"
    chunks = split_into_passages([("Page 1", long), ("Page 2", "Short.")])

    assert joined(chunks) == f"{long}\n\nShort."


def test_a_cut_inside_a_run_of_text_adds_nothing() -> None:
    chinese = "\u6f22\u5b57\u5199\u6cd5\u3002" * 600  # no space, a full stop every five characters
    chunks = split_into_passages([("", chinese)])
    assert len(chunks) == 2

    assert joined(chunks) == chinese


def test_a_cut_inside_a_run_of_text_with_no_overlap_adds_nothing() -> None:
    marks = "x" + "\u0301" * 3000  # one letter with its marks: no passage can begin inside it
    chunks = split_into_passages([("", marks)])
    assert [c.overlap for c in chunks] == [0, 0]

    assert joined(chunks) == marks
