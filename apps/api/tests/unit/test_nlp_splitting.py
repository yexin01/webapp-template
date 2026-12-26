"""Cutting a text into parts and joining them again (TXT-02): where a part ends, that nothing is lost or added, that
translated parts go back between the same blank lines, and that the work grows with the text and no faster."""

from __future__ import annotations

import time
import unicodedata

import pytest

from app.modules.nlp.domain.splitting import Parts, split_into_parts


def test_a_text_shorter_than_a_part_is_one_part_without_the_whitespace_around_it() -> None:
    assert split_into_parts("  One paragraph.\nIts second line.\n", 100) == Parts(
        lead="  ", parts=("One paragraph.\nIts second line.",), gaps=(), trail="\n"
    )


@pytest.mark.parametrize("text", ["", " ", "\n\n\n", " \t\n \u00a0"])
def test_a_text_of_whitespace_has_no_part(text: str) -> None:
    cut = split_into_parts(text, 10)
    assert cut.parts == ()
    assert cut.joined([]) == text


def test_a_part_ends_where_a_paragraph_ends() -> None:
    text = "First one.\n\nSecond one.\n \n\nThird one.\n\nFourth."
    cut = split_into_parts(text, 25)
    assert cut.parts == ("First one.\n\nSecond one.", "Third one.\n\nFourth.")
    assert cut.gaps == ("\n \n\n",)


def test_a_paragraph_longer_than_a_part_is_cut_where_a_sentence_or_a_line_ends() -> None:
    text = 'Is it so? "It is!" Then on. A line\nand another (so.) The end'
    assert split_into_parts(text, 20).parts == (
        'Is it so? "It is!"',
        "Then on. A line",
        "and another (so.)",
        "The end",
    )


def test_sentences_that_no_space_follows_are_cut_after_their_full_width_marks() -> None:
    text = "\u8fd9\u662f\u7b2c\u4e00\u53e5\u3002\u8fd9\u662f\u7b2c\u4e8c\u53e5\uff01\u300c\u7b2c\u4e09\u53e5\uff1f\u300d\u6700\u540e\u4e00\u53e5"
    assert split_into_parts(text, 8).parts == (
        "\u8fd9\u662f\u7b2c\u4e00\u53e5\u3002",
        "\u8fd9\u662f\u7b2c\u4e8c\u53e5\uff01",
        "\u300c\u7b2c\u4e09\u53e5\uff1f\u300d",
        "\u6700\u540e\u4e00\u53e5",
    )


def test_a_sentence_longer_than_a_part_is_cut_between_two_words() -> None:
    cut = split_into_parts("alpha beta gamma delta epsilon zeta", 12)
    assert cut.parts == ("alpha beta", "gamma delta", "epsilon zeta")
    assert cut.gaps == (" ", " ")


def test_a_word_longer_than_a_part_is_cut_at_the_limit() -> None:
    assert split_into_parts("abcdefghij", 4).parts == ("abcd", "efgh", "ij")
    assert split_into_parts("abcdefgh ij", 4).parts == ("abcd", "efgh", "ij")


@pytest.mark.parametrize(
    "character",
    [
        "e\u0301",  # a letter and a combining accent
        "\u0915\u093f",  # a Devanagari letter and its vowel sign
        "\u2764\ufe0f",  # a heart and the selector that makes it an emoji
        "\U0001f44d\U0001f3fd",  # a thumb and a skin tone
        "\U0001f469\u200d\U0001f469\u200d\U0001f467",  # three people joined into a family
    ],
)
@pytest.mark.parametrize("limit", [5, 7, 11, 16])
def test_a_character_made_of_several_code_points_is_not_cut_in_two(character: str, limit: int) -> None:
    text = character * 40
    cut = split_into_parts(text, limit)
    assert "".join(cut.parts) == text
    for part in cut.parts:
        assert len(part) <= limit
        assert len(part) % len(character) == 0, part.encode("unicode_escape")


def test_a_run_of_marks_longer_than_a_part_is_cut_at_the_limit() -> None:
    """Nothing avoids it there: the search for a better place stops after 64 characters."""
    cut = split_into_parts("e" + "\u0301" * 999, 100)
    assert [len(part) for part in cut.parts] == [100] * 10


TEXTS = [
    "One.\n\nTwo two.\n\n\nThree three three.   \n\n  Four",
    "  lead and trail \n",
    "a\n\nb\n\nc\n\nd\n\ne\n\nf",
    "A sentence. Another one! A third? Yes\u2026 And so on. " * 20,
    "word " * 300,
    "x" * 500,
    "line\n" * 100,
    "tab\tand\u00a0no-break\u2003spaces  and   runs    of them",
    "\u8fd9\u662f\u4e00\u53e5\u8bdd\u3002" * 60,
    "e\u0301" * 200,
    "a." + "'" * 300 + " b",
    "a" + " " * 400 + "b",
    "\n\n".join(["p" * n for n in (1, 50, 99, 100, 101, 250)]),
]


@pytest.mark.parametrize("limit", [1, 2, 3, 7, 50, 100, 101, 6000])
@pytest.mark.parametrize("text", TEXTS, ids=range(len(TEXTS)))
def test_the_parts_and_what_stood_between_them_are_the_whole_text(text: str, limit: int) -> None:
    cut = split_into_parts(text, limit)
    assert cut.joined(cut.parts) == text
    assert len(cut.gaps) == len(cut.parts) - 1
    for part in cut.parts:
        assert 1 <= len(part) <= limit
        assert part == part.strip()
    assert split_into_parts(text, limit) == cut  # the same text, the same parts


def test_parts_that_were_translated_go_back_between_the_same_gaps() -> None:
    text = "\tEin Absatz.\n\nNoch einer.\n\n\n\nUnd der letzte.\n"
    cut = split_into_parts(text, 15)
    assert cut.parts == ("Ein Absatz.", "Noch einer.", "Und der letzte.")
    assert cut.joined(["A paragraph.", "One more.", "And the last one."]) == (
        "\tA paragraph.\n\nOne more.\n\n\n\nAnd the last one.\n"
    )
    with pytest.raises(ValueError, match="as many parts"):
        cut.joined(["too", "few"])


def test_a_part_holds_at_least_one_character() -> None:
    with pytest.raises(ValueError, match="at least one character"):
        split_into_parts("text", 0)


# -- The work grows with the text ------------------------------------------------------------------------------------

SIZE = 200_000


def spent(text: str, limit: int) -> tuple[float, Parts]:
    started = time.thread_time()
    cut = split_into_parts(text, limit)
    return time.thread_time() - started, cut


@pytest.mark.parametrize("limit", [6_000, 12_000])
@pytest.mark.parametrize(
    "text",
    [
        "a" * SIZE,  # one character, over and over
        "word " * (SIZE // 5) + "end",  # one paragraph without a full stop
        "e" + "\u0301" * (SIZE - 1),  # combining marks
        "\n" * SIZE,  # line breaks only
        "a" + "\n" * SIZE + "b",
        "a" + " " * SIZE + "b",
        "a\n\n" * (SIZE // 3),
        "a. " * (SIZE // 3),
        "a\n" * (SIZE // 2),
        ("\n" + " " * 999 + "x") * (SIZE // 1001),
        "a." + "'" * SIZE,
        ("?" + "'" * 999) * (SIZE // 1000),
        "\u3002" * SIZE,
        "\u200d" * SIZE,
        "a " * (SIZE // 2),
    ],
    ids=lambda text: f"{text[:5]!r}x{len(text)}" if isinstance(text, str) else str(text),
)
def test_a_text_built_to_be_slow_is_cut_in_linear_time(text: str, limit: int) -> None:
    """200,000 characters, the most an operation takes. A pattern that starts again at every space, or a search
    for a place to cut that walks back the whole part, takes minutes on these. Processor time of this thread."""
    seconds, cut = spent(text, limit)
    assert seconds < 2.0
    assert cut.joined(cut.parts) == text
    assert all(len(part) <= limit for part in cut.parts)


def test_combining_marks_are_what_the_test_above_says_they_are() -> None:
    assert unicodedata.category("\u0301") == "Mn"
