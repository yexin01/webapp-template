"""The rules of reranking (RRK-02, RRK-04): what a call may hold, what of it is sent, and the order that comes back.

A caller's list and the list a provider is sent are not the same list: empty documents are set aside and equal ones
are sent once. The order contract, held here over generated lists, is that every document of the call comes back
exactly once whatever the provider says of those it was sent, and that an answer which is no order of them is refused
instead of becoming a wrong one.
"""

from __future__ import annotations

import contextlib
import itertools
import random
import time
from collections.abc import Callable
from itertools import pairwise

import pytest

from app.kernel.errors import InvalidRequestError
from app.kernel.text import visible
from app.modules.rerank.domain import (
    MAX_DOCUMENTS,
    MAX_QUERY_LENGTH,
    MAX_RAW_QUERY_LENGTH,
    NotAnOrderError,
    Ranked,
    checked,
    clean_query,
    ordered,
    prepare,
)

CUT = 4_000  # RERANK_MAX_DOCUMENT_CHARACTERS as it is by default


class TestAQuery:
    def test_is_read_on_one_line_without_what_hides_text(self) -> None:
        """RRK-02: the provider is sent what a person sees of the question."""
        assert clean_query("  how\u200b do\n\trefunds   work\u202e ") == "how do refunds work"
        # U+001F is a control: it goes, as every other one but a line end does, and as a search's query loses it.
        assert clean_query("re\x1ffunds") == "refunds"

    def test_has_1_to_1000_characters_once_it_is_cleaned(self) -> None:
        """RRK-02: the bound is on what is sent, so spaces around a query of 1,000 characters do not refuse it."""
        assert MAX_QUERY_LENGTH == 1_000
        longest = "x" * MAX_QUERY_LENGTH
        assert clean_query(f"  {longest}\n") == longest
        for query in ("", "   ", "\n\t", "\u200b\u2060\ufeff", "\u3000\ufe0f", longest + "x"):
            with pytest.raises(InvalidRequestError):
                clean_query(query)

    @pytest.mark.parametrize("query", ["\u200d", "\u200e \u200f", "\u0301", "\u2800"])
    def test_of_which_nothing_can_be_seen_is_refused(self, query: str) -> None:
        """RRK-02: a call is paid for, so what nobody can see is not sent."""
        with pytest.raises(InvalidRequestError):
            clean_query(query)

    def test_cleaned_twice_is_cleaned_once(self) -> None:
        """RRK-02: a route cleans a query and the service cleans it again. What the first reading leaves the second
        leaves too, so a query that shows nothing is refused at the first: it is never sent, nor counted."""
        # The hostile units of the largest inputs, spaces that are not ASCII, and a letter that is not.
        units = [*_HOSTILE_UNITS.values(), "\u3000", "\xa0", "\u00e9"]
        for parts in itertools.product(units, repeat=3):
            text = "".join(parts)
            try:
                once = clean_query(text)
            except InvalidRequestError:
                continue
            assert clean_query(once) == once, ascii(text)

    def test_longer_than_what_is_read_is_refused_unread(self) -> None:
        """Far more than a query can hold is not cleaned to see what is left of it."""
        with pytest.raises(InvalidRequestError):
            clean_query(" " * MAX_RAW_QUERY_LENGTH + "x")

    def test_a_refusal_does_not_repeat_it(self) -> None:
        """RRK-05: the query is in no error."""
        with pytest.raises(InvalidRequestError) as refused:
            clean_query("CANARYQUERY " * 200)
        assert "CANARYQUERY" not in refused.value.public_message
        assert "CANARYQUERY" not in str(refused.value)


class TestWhatIsSent:
    def test_a_document_is_cleaned_and_cut(self) -> None:
        """RRK-02: the cut is what gives one call's cost a ceiling, whatever a caller sends."""
        prepared = prepare(["  " + "a" * 5_000 + "\u200b  "], CUT)
        assert prepared.sent == ("a" * CUT,)
        assert prepared.places == ((0,),)
        assert prepared.empty == ()

    def test_the_cut_leaves_no_space_at_its_end(self) -> None:
        """So that a text cut after a space is the same text as one that ends before it."""
        assert prepare(["a" * 9 + " b", "a" * 9], 10).sent == ("a" * 9,)

    def test_an_empty_document_is_not_sent(self) -> None:
        """RRK-02: empty is what shows nothing: no characters, only whitespace, only characters that hide."""
        prepared = prepare(["", "alpha", "  \n", "\u200b\u2060", "beta"], CUT)
        assert prepared.sent == ("alpha", "beta")
        assert prepared.places == ((1,), (4,))
        assert prepared.empty == (0, 2, 3)

    def test_a_document_of_which_nothing_can_be_seen_is_not_sent(self) -> None:
        """RRK-02: joiners, marks that go on no letter, a braille pattern without a dot, and a document whose start,
        which is what would be sent, is only such characters."""
        nothing = ["\u200d", "\u0301\u0301", "\u2800", "\u200e \u200f", "\u0301" * CUT + "x"]
        prepared = prepare([*nothing, "a\u200db"], CUT)
        assert (prepared.sent, prepared.empty) == (("a\u200db",), (0, 1, 2, 3, 4))

    def test_the_same_text_is_sent_once(self) -> None:
        """RRK-02: the same once it is cleaned, in the place of its first copy."""
        prepared = prepare(["beta", "alpha", "beta ", "\u200bbeta", "Beta"], CUT)
        assert prepared.sent == ("beta", "alpha", "Beta")
        assert prepared.places == ((0, 2, 3), (1,), (4,))

    def test_texts_that_differ_only_past_the_cut_are_the_same_text(self) -> None:
        """What the provider would read of them is equal, so it reads it once."""
        prepared = prepare(["a" * 100 + "one", "a" * 100 + "two", "a" * 99 + "b"], 100)
        assert prepared.sent == ("a" * 100, "a" * 99 + "b")
        assert prepared.places == ((0, 1), (2,))

    def test_only_empty_documents_leave_nothing_to_send(self) -> None:
        prepared = prepare(["", " ", "\u200b"], CUT)
        assert (prepared.sent, prepared.places, prepared.empty) == ((), (), (0, 1, 2))

    def test_a_call_has_1_to_100_documents(self) -> None:
        """RRK-02."""
        assert MAX_DOCUMENTS == 100
        assert len(prepare(["x"], CUT).sent) == 1
        assert len(prepare([f"document {n}" for n in range(MAX_DOCUMENTS)], CUT).sent) == MAX_DOCUMENTS
        for documents in ([], ["x"] * (MAX_DOCUMENTS + 1)):
            with pytest.raises(InvalidRequestError):
                prepare(documents, CUT)

    def test_what_is_sent_is_not_in_its_repr(self) -> None:
        """RRK-05: a traceback or a log line that shows the value shows no document."""
        assert "CANARYDOCUMENT" not in repr(prepare(["CANARYDOCUMENT of a person"], CUT))


LIES = {
    "an index past the last": [(0, 0.9), (1, 0.8), (3, 0.1)],
    "an index before the first": [(0, 0.9), (1, 0.8), (-1, 0.1)],
    "one index twice": [(0, 0.9), (1, 0.8), (1, 0.1)],
    "one index twice and all there": [(0, 0.9), (1, 0.8), (2, 0.1), (2, 0.1)],
    "one missing": [(0, 0.9), (2, 0.8)],
    "nothing": [],
    "more than were sent": [(0, 0.9), (1, 0.8), (2, 0.7), (3, 0.6)],
    "an index that is a string": [(0, 0.9), (1, 0.8), ("2", 0.1)],
    "an index that is a fraction": [(0, 0.9), (1, 0.8), (2.0, 0.1)],
    "an index that is true": [(0, 0.9), (True, 0.8), (2, 0.1)],
    "no index": [(0, 0.9), (1, 0.8), (None, 0.1)],
    "a score that is not a number": [(0, 0.9), (1, 0.8), (2, float("nan"))],
    "an endless score": [(0, float("inf")), (1, 0.8), (2, 0.1)],
    "an endless score below": [(0, 0.9), (1, 0.8), (2, float("-inf"))],
    "a score that is a string": [(0, 0.9), (1, "0.8"), (2, 0.1)],
    "no score": [(0, 0.9), (1, None), (2, 0.1)],
    "a score that is true": [(0, True), (1, 0.8), (2, 0.1)],
    "a score that is a list": [(0, 0.9), (1, [0.8]), (2, 0.1)],
    "a whole number no float holds": [(0, 10**400), (1, 0.8), (2, 0.1)],
}


class TestAProvidersAnswer:
    def test_is_put_in_the_order_of_its_scores_best_first(self) -> None:
        """RRK-04: a score orders the documents of one call, so the order is the scores', whatever order the answer
        came in."""
        assert checked([(0, 0.1), (2, 0.9), (1, 0.5)], 3) == (Ranked(2, 0.9), Ranked(1, 0.5), Ranked(0, 0.1))

    def test_equal_scores_stay_in_the_providers_order(self) -> None:
        assert [ranked.index for ranked in checked([(1, 0.5), (2, 0.9), (0, 0.5), (3, 0.5)], 4)] == [2, 1, 0, 3]

    def test_a_score_is_any_finite_number(self) -> None:
        """No range is promised that a provider's documentation does not promise: a whole number, one below zero and
        one above one are scores, and each is kept as a float."""
        ranking = checked([(0, 1), (1, -3.5), (2, 12.25), (3, 0)], 4)
        assert ranking == (Ranked(2, 12.25), Ranked(0, 1.0), Ranked(3, 0.0), Ranked(1, -3.5))
        assert all(type(ranked.score) is float for ranked in ranking)

    def test_nothing_sent_is_nothing_ranked(self) -> None:
        assert checked([], 0) == ()

    @pytest.mark.parametrize("answer", LIES.values(), ids=LIES)
    def test_that_is_no_order_of_what_was_sent_is_refused(self, answer: list[tuple[object, object]]) -> None:
        """RRK-04: an index out of range, twice or missing, or a score that is not a finite number, is the provider's
        failure and never a wrong order."""
        with pytest.raises(NotAnOrderError):
            checked(answer, 3)

    def test_is_read_once(self) -> None:
        """An answer is a stream of what an adapter reads: it is not gone through twice."""
        assert checked(iter([(1, 0.5), (0, 0.7)]), 2) == (Ranked(0, 0.7), Ranked(1, 0.5))


class TestTheOrderOfACall:
    def test_names_every_document_once_with_equal_ones_side_by_side_and_empty_ones_last(self) -> None:
        """RRK-02, in one example: "beta" is sent once and both of its places come back together; the empty documents
        come last, in their own order."""
        documents = ["", "beta", "alpha", " ", "beta", "gamma"]
        prepared = prepare(documents, CUT)
        assert prepared.sent == ("beta", "alpha", "gamma")
        ranking = checked([(2, 0.9), (0, 0.4), (1, 0.1)], 3)  # gamma, beta, alpha
        assert ordered(prepared, ranking) == (
            Ranked(5, 0.9),
            Ranked(1, 0.4),
            Ranked(4, 0.4),
            Ranked(2, 0.1),
            Ranked(0, 0.0),
            Ranked(3, 0.0),
        )

    def test_an_empty_document_scores_no_more_than_any_other(self) -> None:
        """Scores never rise along the order, also where a provider's scores go below zero: an empty document has the
        lowest score of the call, and 0 where that is higher."""
        prepared = prepare(["alpha", "", "beta"], CUT)
        assert ordered(prepared, checked([(0, -1.5), (1, -4.0)], 2))[-1] == Ranked(1, -4.0)
        assert ordered(prepared, checked([(0, 0.7), (1, 0.2)], 2))[-1] == Ranked(1, 0.0)

    def test_only_empty_documents_come_back_in_their_own_order(self) -> None:
        """Design §5: nothing was sent, so there is no ranking to merge."""
        assert ordered(prepare(["", " ", "\n"], CUT), ()) == (Ranked(0, 0.0), Ranked(1, 0.0), Ranked(2, 0.0))

    def test_holds_for_generated_lists(self) -> None:
        """RRK-02, the property: for any list of documents and any order a provider gives of those it was sent, every
        index of the call appears exactly once, the empty ones last in their own order, equal ones side by side, the
        rest in the provider's order, and no score rises along the way."""
        for seed in range(400):
            rng = random.Random(seed)
            documents, cut = _generated(rng)
            prepared = prepare(documents, cut)
            answer = [(index, rng.choice(_SCORES)) for index in range(len(prepared.sent))]
            rng.shuffle(answer)

            full = ordered(prepared, checked(answer, len(prepared.sent)))

            said = f"seed {seed}"
            cleaned = [_cleaned(document, cut) for document in documents]
            assert sorted(ranked.index for ranked in full) == list(range(len(documents))), said
            empty = [index for index, text in enumerate(cleaned) if not text]
            assert [ranked.index for ranked in full[len(full) - len(empty) :]] == empty, said
            assert all(first.score >= second.score for first, second in pairwise(full)), said
            # What was sent: each text once, none empty, none longer than the cut.
            assert len(set(prepared.sent)) == len(prepared.sent), said
            assert set(prepared.sent) == {text for text in cleaned if text}, said
            assert all(1 <= len(text) <= cut for text in prepared.sent), said
            # Equal ones side by side, in the caller's order, with one score; and the texts in the provider's order.
            texts_in_order = [cleaned[ranked.index] for ranked in full[: len(full) - len(empty)]]
            runs = _runs(texts_in_order)
            assert len(runs) == len(prepared.sent), said
            by_provider = sorted(answer, key=lambda pair: -pair[1])  # stable: ties as the provider gave them
            assert runs == [prepared.sent[index] for index, _ in by_provider], said
            for text in runs:
                group = [ranked for ranked in full if cleaned[ranked.index] == text]
                assert [ranked.index for ranked in group] == sorted(ranked.index for ranked in group), said
                assert len({ranked.score for ranked in group}) == 1, said

    def test_a_ranking_that_is_no_order_of_what_was_sent_is_refused(self) -> None:
        """Whoever builds a ranking by hand (an adapter of one's own) cannot make the order lose a document."""
        prepared = prepare(["alpha", "beta"], CUT)
        for ranking in ((Ranked(0, 0.5),), (Ranked(0, 0.5), Ranked(0, 0.4)), (Ranked(0, 0.5), Ranked(2, 0.4))):
            with pytest.raises(NotAnOrderError):
                ordered(prepared, ranking)


_POOL = (
    "",
    " ",
    "\n\t",
    "\u200b",
    "alpha",
    "alpha ",
    " alpha",
    "\u200balpha",
    "Alpha",
    "beta",
    "gamma delta",
    "gamma  delta",
    "x" * 30,
    "x" * 31,
    "x" * 29 + " y",
    "e\u0301" * 20,
)
_SCORES = (-2.5, 0.0, 0.25, 0.25, 0.5, 0.5, 1.0, 7)


def _generated(rng: random.Random) -> tuple[list[str], int]:
    """A call's documents and the length they are cut to: short enough that some texts become equal by the cut."""
    return [rng.choice(_POOL) for _ in range(rng.randint(1, 40))], rng.choice((5, 30, CUT))


def _cleaned(document: str, cut: int) -> str:
    return visible(document).strip()[:cut].rstrip()


def _runs(texts: list[str]) -> list[str]:
    """Each run of equal neighbours once."""
    return [text for position, text in enumerate(texts) if position == 0 or texts[position - 1] != text]


_HOSTILE_UNITS = {
    "one character": "a",
    "a space": " ",
    "a line end": "\r\n",
    "a character that shows nothing": "\u200b",
    "a combining mark": "\u0301",
    "a letter and its marks": "e\u0301\u0323",
    "a joiner": "\u200d",
    "a variation selector": "\ufe0f",
    "an emoji of several characters": "\U0001f468\u200d\U0001f469\u200d\U0001f467",
}
# What one request can hold: the request body's bound is 1,000,000 bytes by default.
_BODY = 1_000_000


def _largest(unit: str, length: int) -> str:
    return (unit * (length // len(unit) + 1))[:length]


def _cpu_seconds(run: Callable[[], object]) -> float:
    """The CPU time this thread spends in ``run``, which the machine's other work does not add to."""
    started = time.thread_time()
    run()
    return time.thread_time() - started


@pytest.mark.parametrize("unit", _HOSTILE_UNITS.values(), ids=_HOSTILE_UNITS)
class TestTheLargestInputs:
    """No deadline is checked inside one call, so the work on a caller's text grows no faster than the text."""

    def test_cutting_comparing_and_setting_aside_the_documents_of_a_call(self, unit: str) -> None:
        """RRK-02: 100 documents of 4,000 characters, the same 100 with a different start and with a different end
        (so that none equals another and each comparison reads far), and one request's worth of text in 100 documents
        and in one."""
        same = [_largest(unit, CUT)] * MAX_DOCUMENTS
        other_starts = [f"{n:03d}{_largest(unit, CUT)}" for n in range(MAX_DOCUMENTS)]
        other_ends = [f"{_largest(unit, CUT - 3)}{n:03d}" for n in range(MAX_DOCUMENTS)]
        whole_body = [_largest(unit, _BODY // MAX_DOCUMENTS)] * MAX_DOCUMENTS
        one_document = [_largest(unit, _BODY)]

        def read() -> None:
            for documents in (same, other_starts, other_ends, whole_body, one_document):
                prepared = prepare(documents, CUT)
                ranking = checked(((index, 0.5) for index in range(len(prepared.sent))), len(prepared.sent))
                ordered(prepared, ranking)

        assert _cpu_seconds(read) < 2.0

    def test_reading_the_longest_query_the_route_takes(self, unit: str) -> None:
        """RRK-02: it is cleaned before it is counted."""

        def read() -> None:
            with contextlib.suppress(InvalidRequestError):
                clean_query(_largest(unit, MAX_RAW_QUERY_LENGTH))

        assert _cpu_seconds(read) < 0.5
