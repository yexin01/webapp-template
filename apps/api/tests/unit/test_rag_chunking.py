"""How a document is cut into passages (RAG-04): bounded, along its own structure, each with its place, and so that
nothing of the text is lost or said twice when the passages are put together again."""

from __future__ import annotations

import random
import unicodedata
from itertools import pairwise

import pytest

from app.kernel.text import one_line, shows_something
from app.modules.rag.domain import (
    CHUNK_CHARACTERS,
    MAX_CHUNKS,
    OVERLAP_CHARACTERS,
    Chunk,
    content_hash,
    embedded_text,
    split_into_passages,
)
from tests.cpu_budget import within


def rebuilt(chunks: list[Chunk]) -> str:
    """The text the passages of one part were cut from: each one without what it repeats of the one before."""
    return "".join(chunk.text[chunk.overlap :] for chunk in chunks)


def cut(text: str, label: str = "") -> list[Chunk]:
    return split_into_passages([(label, text)])


def checked(chunks: list[Chunk]) -> list[Chunk]:
    for chunk in chunks:
        assert chunk.text.strip()  # the embedding service refuses an empty text
        assert len(chunk.text) <= CHUNK_CHARACTERS
        assert 0 <= chunk.overlap <= OVERLAP_CHARACTERS
    for before, after in pairwise(chunks):
        assert before.text.endswith(after.text[: after.overlap])
    return chunks


def sentences(count: int, word: str = "word") -> str:
    return " ".join(f"Sentence {n} says {word} and {word} again." for n in range(count))


def test_a_short_text_is_one_passage_with_the_label_of_its_part() -> None:
    assert cut("Refunds take 14 days.", "Page 3") == [Chunk("Page 3", "Refunds take 14 days.", 0, starts_run=True)]


def test_a_text_with_nothing_to_read_has_no_passage() -> None:
    assert split_into_passages([("", "   \n\n \x00\u200b "), ("Page 2", "")]) == []


# What ``kernel.text.visible`` keeps one of, for the scripts and emoji that need it: alone, none of it is seen.
UNSEEN = ["\u200d", "\u200c", "\u200e", "\u200f", "\u061c", "\u2800", "\u0301", "\u20dd", "\ufe0f"]


@pytest.mark.parametrize(
    "text",
    [*UNSEEN, "\u200d\n\n\u0301 \u2800\n\u200f", "\u0301" * 5_000, "\u2800\n" * 4_000],
    ids=[*(f"U+{ord(char):04X}" for char in UNSEEN), "several", "long-accents", "long-blank-lines"],
)
def test_a_text_of_which_nothing_is_seen_has_no_passage(text: str) -> None:
    assert split_into_passages([("", text), ("Page 2", text)]) == []


def test_no_passage_is_made_of_what_nothing_is_seen_of() -> None:
    """A passage is embedded under its document's title, so one of which nothing is seen would be found by the title
    and show nothing: not as a part of its own, and not as a run of paragraphs between two that are seen."""
    blank = "\u200d\n\n" * 3_000
    text = f"Refunds take 14 days.\n\n{blank}Parcels arrive on Friday."

    parts = split_into_passages([("Page 1", sentences(40)), ("Page 2", "\u2800"), ("Page 3", sentences(40))])
    chunks = checked(cut(text))

    assert {chunk.label for chunk in parts} == {"Page 1", "Page 3"}
    assert [shows_something(chunk.text) for chunk in chunks] == [True, True]
    seen = [line for line in rebuilt(chunks).splitlines() if shows_something(line)]
    assert seen == ["Refunds take 14 days.", "Parcels arrive on Friday."]
    # After a passage that is not made there is nothing to repeat: the next one begins a run of its own.
    assert (chunks[1].overlap, chunks[1].starts_run) == (0, True)


@pytest.mark.parametrize(
    "after",
    ["\n\n" + "\u2800\n\n" * 3_000, "\n" + "\u2800\n" * 3_000, "\n" + "\u0301\n" * 3_000, " " + "\u2800" * 5_000],
    ids=["paragraphs", "lines", "accents-on-lines-of-their-own", "one-long-blank-word"],
)
def test_no_passage_is_made_of_a_repeat_and_nothing_seen_after_it(after: str) -> None:
    """The repeated end of the passage before can be seen; a passage that adds nothing to it is not one."""
    text = sentences(45) + after

    chunks = checked(cut(text))

    assert [shows_something(chunk.text[chunk.overlap :]) for chunk in chunks] == [True] * len(chunks)
    assert [word for word in rebuilt(chunks).split() if shows_something(word)] == sentences(45).split()


def test_hidden_characters_are_not_kept() -> None:
    assert cut("Refunds\x00 take\u200b 14\u202e days.") == [Chunk("", "Refunds take 14 days.", 0, starts_run=True)]


def test_paragraphs_fill_a_passage_and_the_next_one_repeats_its_end() -> None:
    paragraphs = [sentences(12, f"topic{n}") for n in range(8)]
    text = "\n\n".join(paragraphs)
    chunks = checked(cut(text))
    assert len(chunks) > 2
    assert chunks[1].overlap > 0
    assert rebuilt(chunks) == text


def test_one_huge_paragraph_is_cut_at_sentences() -> None:
    text = sentences(300)
    chunks = checked(cut(text))
    assert len(chunks) > 5
    assert rebuilt(chunks) == text
    for chunk in chunks[:-1]:
        assert chunk.text.rstrip().endswith(".")


def test_one_huge_word_is_cut_anywhere() -> None:
    text = "x" * 9_000
    chunks = checked(cut(text))
    assert len(chunks) > 4
    assert rebuilt(chunks) == text


def test_chinese_has_no_spaces_and_is_cut_at_its_full_stops() -> None:
    text = "退款需要十四天才能到账。" * 500
    chunks = checked(cut(text))
    assert len(chunks) > 3
    assert rebuilt(chunks) == text
    for chunk in chunks[:-1]:
        assert chunk.text.endswith("。")


def test_thai_is_cut_without_separating_a_mark_from_its_letter() -> None:
    """Thai writes no spaces between words and no full stop, and its vowels and tones are combining marks."""
    text = "คืนเงินภายในสิบสี่วันหลังจากที่ได้รับสินค้าแล้วเท่านั้น" * 120
    chunks = checked(cut(text))
    assert len(chunks) > 3
    assert rebuilt(chunks) == text
    for chunk in chunks:
        assert not unicodedata.category(chunk.text[0]).startswith("M")
        assert not unicodedata.category(chunk.text[chunk.overlap]).startswith("M")


def test_a_heading_names_the_passages_under_it_and_is_never_left_at_the_end_of_one() -> None:
    text = "\n\n".join(["## Shipping", sentences(30, "ship"), "## Refunds", sentences(30, "refund")])
    chunks = checked(cut(text))
    assert rebuilt(chunks) == text
    assert chunks[0].label == "Shipping"
    assert chunks[-1].label == "Refunds"
    for chunk in chunks:
        assert not chunk.text.rstrip().splitlines()[-1].startswith("#")
    starts_refunds = [c for c in chunks if c.text[c.overlap :].lstrip().startswith("## Refunds")]
    assert [c.label for c in starts_refunds] == ["Refunds"]


def test_headings_that_stand_together_go_on_together() -> None:
    text = "\n\n".join([sentences(40), "## Part Two", "### Refunds", sentences(40, "refund")])
    chunks = checked(cut(text))
    assert rebuilt(chunks) == text
    for chunk in chunks:
        assert not chunk.text.rstrip().splitlines()[-1].startswith("#")
    section = next(chunk for chunk in chunks if "## Part Two" in chunk.text[chunk.overlap :])
    assert section.text[section.overlap :].lstrip().startswith("## Part Two\n\n### Refunds\n\nSentence 0 ")


def test_a_text_of_headings_only_is_not_cut_into_one_passage_each() -> None:
    text = "\n".join(f"## Entry {n} of the contents" for n in range(400))
    chunks = checked(cut(text))
    assert rebuilt(chunks) == text
    assert len(chunks) < 20


def test_a_heading_that_leaves_no_room_stays_behind_rather_than_overfill_a_passage() -> None:
    heading = "#" + " " * 199 + "t" * 100  # as long a line as a heading of 100 characters can be
    text = "\n\n".join(["Intro. " * 100, heading, ("word " * 319).strip()])
    chunks = checked(cut(text))
    assert rebuilt(chunks) == text


def test_a_heading_longer_than_a_label_still_begins_its_section() -> None:
    long = "## How refunds are handled when " + "the goods come back late and " * 4 + "the box is gone"
    text = "\n\n".join(["## Shipping", sentences(40, "ship"), long, sentences(40, "refund")])
    chunks = checked(cut(text))
    assert rebuilt(chunks) == text
    assert chunks[-1].label == one_line(long.removeprefix("## "), 100)  # cut, with an ellipsis


@pytest.mark.parametrize(
    ("opening", "inner", "closing"),
    [("```bash", "~~~", "```"), ("~~~~", "```", "~~~~~"), ("   ````", "```", "````")],
    ids=["backticks", "tildes", "longer-and-indented"],
)
def test_a_comment_in_a_code_block_is_not_a_heading(opening: str, inner: str, closing: str) -> None:
    """Web pages and Markdown files show commands in fenced blocks: "# start the database" there names no section."""
    code = "\n".join([opening, "# start the database", inner, "", "# run the migrations", closing])
    text = "\n\n".join(["## Setup", sentences(20), code, sentences(60, "after")])
    chunks = checked(cut(text))
    assert rebuilt(chunks) == text
    assert {chunk.label for chunk in chunks} == {"Setup"}


def test_a_fence_that_holds_a_whole_text_hides_no_heading() -> None:
    """The web reader shows a plain text or Markdown file as one block of code (SCR-07): its headings still count."""
    inside = "\n\n".join(["## Shipping", sentences(90, "ship"), "```sh\n# a comment\n```", "## Refunds", sentences(90)])
    chunks = checked(cut(f"````\n{inside}\n````"))
    assert {chunk.label for chunk in chunks[1:]} == {"Shipping", "Refunds"}
    # A block that names its language is nobody's wrapper.
    assert [chunk.label for chunk in cut("```bash\n# start the database\npnpm db:up\n```")] == [""]


def test_the_label_of_a_part_wins_over_a_heading_in_it() -> None:
    assert cut("## Terms\n\nBe kind.", "Page 9") == [Chunk("Page 9", "## Terms\n\nBe kind.", 0, starts_run=True)]


def test_short_parts_with_different_labels_share_a_passage_that_names_them() -> None:
    chunks = split_into_passages([("Page 1", "One."), ("Page 2", "Two."), ("Page 3", "Three.")])
    assert chunks == [Chunk("Page 1, Page 2, Page 3", "One.\n\nTwo.\n\nThree.", 0, starts_run=True)]


def test_long_parts_with_different_labels_are_never_mixed() -> None:
    long = sentences(30)
    chunks = checked(split_into_passages([("Page 1", long), ("Page 2", "Short."), ("Page 3", long)]))
    assert {chunk.label for chunk in chunks} == {"Page 1", "Page 2", "Page 3"}
    for chunk in chunks:
        assert "," not in chunk.label
    assert all(chunk.overlap == 0 for chunk in chunks if chunk.label == "Page 2")
    # A passage never repeats the text of another label.
    first_of_page_3 = next(chunk for chunk in chunks if chunk.label == "Page 3")
    assert first_of_page_3.overlap == 0


def test_no_more_than_one_passage_past_the_limit_is_made() -> None:
    """The caller refuses a document past ``MAX_CHUNKS``: the cutting stops as soon as it is past it."""
    text = "x" * (CHUNK_CHARACTERS * (MAX_CHUNKS + 50))
    assert len(cut(text)) == MAX_CHUNKS + 1


def test_the_same_content_has_the_same_hash_however_its_lines_end() -> None:
    first = content_hash([("", "Refunds take 14 days.\r\n\r\nAlways.")])
    second = content_hash([("Page 1", "  Refunds take 14 days.\n\nAlways.\x00  ")])
    assert first == second
    assert first != content_hash([("", "Refunds take 30 days.\n\nAlways.")])


def test_a_run_of_blank_lines_is_one_paragraph_break() -> None:
    """Otherwise the blank lines between two pieces could be longer than a passage may be."""
    gap = "\n" * 3_000 + " \t\u3000\n" * 500 + "\n"
    assert cut(f"One.{gap}Two.") == [Chunk("", "One.\n\nTwo.", 0, starts_run=True)]
    assert content_hash([("", f"One.{gap}Two.")]) == content_hash([("", "One.\n\nTwo.")])


def test_a_long_run_of_spaces_is_one_space() -> None:
    assert cut("One." + " " * 5_000 + "Two.") == [Chunk("", "One. Two.", 0, starts_run=True)]


# What could stretch a passage past its length, or make the cutting slow, when mixed.
_WORST = [
    "a",
    "word ",
    " ",
    "\n",
    "\n\n",
    "\n \n\n",
    ".",
    "... ",
    "。",
    "# ",
    "## Title\n",
    "```\n",
    "~~~ sh\n",
    "\u0301",
    "\u200d",
    "ก",
    "\t",
    "\u3000",
    "- ",
]


@pytest.mark.parametrize("seed", range(40))
def test_no_passage_is_ever_longer_than_it_may_be(seed: int) -> None:
    """A property of every text: random mixes of the worst pieces, runs of them short and long."""
    chance = random.Random(seed)
    pieces = chance.sample(_WORST, chance.randint(2, 6))
    parts = [
        (
            chance.choice(["", "Page 1", "Page 2"]),
            "".join(chance.choice(pieces) * chance.choice([1, 2, 7, 300, 2_500]) for _ in range(chance.randint(1, 30))),
        )
        for _ in range(chance.randint(1, 4))
    ]
    chunks = split_into_passages(parts)
    for chunk in chunks:
        assert chunk.text.strip()  # the embedding service refuses an empty text
        assert len(chunk.text) <= CHUNK_CHARACTERS
        assert 0 <= chunk.overlap <= OVERLAP_CHARACTERS
        assert chunk.overlap < len(chunk.text)
        assert len(chunk.label) <= 200
    for before, after in pairwise(chunks):
        assert before.text.endswith(after.text[: after.overlap])


@pytest.mark.parametrize(
    "piece",
    [".", " ", "\n", "a", "\u0301", "。", "# ", "a\n\n\n\n", ". ", "…", "`", "[1 "],
    ids=[
        "dots",
        "spaces",
        "newlines",
        "letters",
        "marks",
        "stops",
        "headings",
        "blank-lines",
        "sentences",
        "ellipses",
        "ticks",
        "brackets",
    ],
)
def test_cutting_a_megabyte_takes_no_longer_than_its_length(piece: str) -> None:
    """A document's text is from outside: nothing in cutting it may grow faster than it (a quadratic step over a
    megabyte takes hours; this bound is far above what a linear one needs)."""
    text = "a" + piece * (1_000_000 // len(piece)) + "a"

    def cut_and_hashed() -> list[Chunk]:
        chunks = split_into_passages([("", text)])
        content_hash([("", text)])
        return chunks

    chunks = within(20, cut_and_hashed)
    for chunk in chunks:
        assert chunk.text.strip()  # the embedding service refuses an empty text
        assert len(chunk.text) <= CHUNK_CHARACTERS


def test_a_passage_is_embedded_under_one_line_of_what_it_is_about() -> None:
    assert embedded_text("Handbook", "", "Text.") == "Handbook\n\nText."
    assert embedded_text("Handbook", "Page 2", "Text.") == "Handbook (Page 2)\n\nText."
    line, blank, text = embedded_text("T" * 200, "L" * 200, "one\ntwo").split("\n", 2)
    assert (len(line), blank, text) == (200, "", "one\ntwo")  # the line is bounded, the text is not touched
