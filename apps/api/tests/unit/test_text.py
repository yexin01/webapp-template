"""What text from outside loses before a person or a model reads it (``app.kernel.text``): what hides or reorders it,
and nothing that a script or an emoji needs."""

from __future__ import annotations

import random
from functools import partial

import pytest

from app.kernel.text import one_line, shown_line, shows_something, visible, without_hidden
from tests.cpu_budget import within


def flag(subdivision: str) -> str:
    """The flag of a part of a country: a black flag, its code in tag characters, and the tag that ends them."""
    return "\U0001f3f4" + "".join(chr(0xE0000 + ord(letter)) for letter in subdivision) + "\U000e007f"


# The only three that Unicode recommends for general interchange (UTS 51), and so the only ones that are emoji.
FLAGS = [flag("gbeng"), flag("gbsct"), flag("gbwls")]

# The first and the last character of each range that is removed, so that an edge cannot move unnoticed.
REMOVED = [
    *(0x00, 0x08, 0x0E, 0x1B, 0x1F, 0x7F, 0x80, 0x84, 0x86, 0x9F, 0xAD),
    *(0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x200B),
    *(0x202A, 0x202E, 0x2060, 0x2064, 0x2065, 0x2066, 0x2069, 0x206A, 0x206F),
    *(0x3164, 0xD800, 0xDFFF, 0xFEFF, 0xFFA0, 0xFFF0, 0xFFF8, 0xFFF9, 0xFFFB),
    *(0x1BCA0, 0x1BCA3, 0x1D173, 0x1D17A),
    *(0xE0000, 0xE0001, 0xE0041, 0xE007F, 0xE0080, 0xE00FF, 0xE01F0, 0xE0FFF),
]
# What borders those ranges, and is text.
KEPT = [
    *(0x09, 0x0A, 0x20, 0x7E, 0xA0, 0xAC, 0xAE, 0x034E, 0x0350, 0x115E, 0x1161, 0x17B3, 0x17B6, 0x200A, 0x2010),
    *(0x202F, 0x205F, 0x2070, 0x3163, 0x3165, 0xD7FF, 0xE000, 0xFEFE, 0xFF00, 0xFF9F, 0xFFA1, 0xFFEF, 0xFFFC),
    *(0x1BC9F, 0x1BCA4, 0x1D172, 0x1D17B, 0xE1000),
]
# One selector of each kind, and each joiner or mark.
SELECTORS = [0x180B, 0x180D, 0x180F, 0xFE00, 0xFE0F, 0xE0100, 0xE01EF]
JOINERS = [0x061C, 0x180E, 0x200C, 0x200D, 0x200E, 0x200F]


def points(codes: list[int]) -> list[object]:
    return [pytest.param(chr(code), id=f"U+{code:04X}") for code in codes]


@pytest.mark.parametrize("hidden", points(REMOVED))
def test_what_hides_or_reorders_text_is_removed(hidden: str) -> None:
    assert visible(f"pro{hidden}ject") == "project"
    assert visible(hidden * 3) == ""


def test_what_is_removed_is_never_what_a_reader_sees() -> None:
    """The two answers agree for every code point there is: a rule that asks ``shows_something`` of a name it has not
    cleaned first, as the rule for a project's name does, gets the answer that the cleaned name would give. The tag
    block holds code points that are no characters yet and so have no kind to go by."""
    removed = [code for code in range(0x110000) if visible(chr(code)) == ""]
    assert {0xE0000, 0xE0002, 0xE001F, 0xE0041, 0xE007F} <= set(removed)
    assert [f"U+{code:04X}" for code in removed if shows_something(chr(code))] == []


@pytest.mark.parametrize("kept", points(KEPT))
def test_what_borders_a_removed_range_stays(kept: str) -> None:
    assert visible(f"pro{kept}ject") == f"pro{kept}ject"


@pytest.mark.parametrize("end", ["\r\n", "\r", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"])
def test_every_line_end_becomes_a_newline_so_that_no_words_are_joined(end: str) -> None:
    assert visible(f"the last word{end}The first one") == "the last word\nThe first one"


@pytest.mark.parametrize(
    "needed",
    [
        "tab\tand\nnewline",
        "plain text, ünïcödé and 日本語",
        "\u2764\ufe0f",  # a heart shown as an emoji
        "\u2764\ufe0f\u200d\U0001f525",  # a heart on fire: a selector, then a joiner
        "\U0001f468\u200d\U0001f469\u200d\U0001f467",  # a family, joined
        "\U0001f3f3\ufe0f\u200d\u26a7\ufe0f",  # a flag with a selector on each side of its joiner
        "1\ufe0f\u20e3 #\ufe0f\u20e3 *\ufe0f\u20e3",  # keycaps, on ASCII characters
        "\u845b\U000e0100\u57ce",  # an ideograph in the form a person writes their name with
        "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645",  # Persian with a non-joiner
        "\u0915\u094d\u200d\u0937",  # Devanagari with a joiner
        "\u1820\u180b\u182d\u180e\u1820",  # Mongolian with a selector and its vowel separator
        "\u05e9\u05dc\u05d5\u05dd C++\u200e \u05e2\u05d5\u05dc\u05dd",  # Hebrew, a mark after ASCII
        "".join(FLAGS),  # England, Scotland, Wales
        f"Cup final {FLAGS[0]}\u200d and {FLAGS[1]}{FLAGS[2]}!",
    ],
)
def test_what_scripts_and_emoji_need_stays(needed: str) -> None:
    assert visible(needed) == needed


@pytest.mark.parametrize("selector", points(SELECTORS))
def test_a_selector_stays_only_where_it_can_select_a_form(selector: str) -> None:
    assert visible(f"\u2764{selector}") == f"\u2764{selector}"
    assert visible(f"{selector}a") == "a"
    assert visible(f"wo{selector}rd,{selector} {selector}\u2764") == "word, \u2764"


@pytest.mark.parametrize(
    ("hidden", "shown"),
    [
        (flag("send the keys"), "\U0001f3f4"),  # a message behind a black flag
        (flag("usca"), "\U0001f3f4"),  # a code that no emoji has
        (FLAGS[0][:-1], "\U0001f3f4"),  # a flag without its end
        (FLAGS[0][1:], ""),  # and one without its flag
        (FLAGS[0] + FLAGS[0][1:], FLAGS[0]),
        ("\U0001f3f4\ufe0f" + FLAGS[0][1:], "\U0001f3f4\ufe0f"),
        ("a\U000e007f", "a"),
    ],
)
def test_tags_that_are_not_one_of_the_three_flags_are_removed(hidden: str, shown: str) -> None:
    assert visible(hidden) == shown


@pytest.mark.parametrize("cut", range(2, 8))
def test_a_line_cut_inside_a_flag_leaves_none_of_its_tags(cut: int) -> None:
    assert one_line(f"{FLAGS[0]} and more", cut) == "\U0001f3f4…"


@pytest.mark.parametrize("space", points([0x20, 0x09, 0x0A, 0xA0, 0x1680, 0x2003, 0x202F, 0x205F, 0x3000]))
def test_a_selector_after_a_space_of_any_kind_selects_nothing(space: str) -> None:
    """A space that is not ASCII is one all the same: ``one_line`` writes it as a plain space, and what stood behind it
    would then stand behind that."""
    assert visible(f"wo{space}\ufe0frd") == f"wo{space}rd"


def test_data_spelled_out_in_selectors_does_not_pass() -> None:
    """Each of the 256 selectors can stand for a byte. A run of them behind an emoji is how such data travels; one
    behind each letter would do as well."""
    secret = [chr(0xFE00 + byte) if byte < 16 else chr(0xE0100 + byte - 16) for byte in b"send the keys"]
    assert visible("\U0001f600" + "".join(secret) + " hello") == f"\U0001f600{secret[0]} hello"
    assert visible("".join(letter + hidden for letter, hidden in zip("a plain text.", secret, strict=True))) == (
        "a plain text."
    )


@pytest.mark.parametrize("joiner", points(JOINERS))
def test_a_run_of_joiners_or_marks_is_cut_to_the_first(joiner: str) -> None:
    run = "".join(map(chr, JOINERS)) * 3
    assert visible(f"\u0645{joiner}{run}\u062e") == f"\u0645{joiner}\u062e"


def test_a_run_of_both_kinds_is_cut_to_one_of_each() -> None:
    assert visible("\u2764" + "\ufe0f\u200d" * 20 + "\U0001f525") == "\u2764\ufe0f\u200d\U0001f525"


def test_cleaning_twice_changes_nothing_more() -> None:
    """What the first pass takes out never brings together something that a second one would take out."""
    chance = random.Random(20261222)
    letters = [chr(code) for code in [*REMOVED, *SELECTORS, *JOINERS, 0x0D, 0x0A, 0x61, 0x31, 0x2764, 0x0645]]
    letters += [*FLAGS, FLAGS[0][:1], FLAGS[0][1:4], FLAGS[0][4:]]  # and flags, whole and in pieces
    for _ in range(2_000):
        once = visible("".join(chance.choices(letters, k=12)))
        assert visible(once) == once, ascii(once)


def test_a_long_text_takes_time_in_proportion_to_its_length() -> None:
    """A page or a file is up to millions of characters, all of one kind if its author wants: no run is read twice."""
    for text in ("\ufe0f" * 1_000_000, "\u200d" * 1_000_000, "\u2764\ufe0f" * 500_000, "\r" * 1_000_000):
        within(5, partial(visible, text))


UNSEEN = [
    "",
    "\u200d",
    "\u200e\u200f",
    "\u0301",
    "\ufe0f",
    "\u2800",
    " \u00a0\u2003 ",
    "\u200d \u0301 \u2800",
    "\u3164",
    "\U000e0061",
    "\U000e0002",  # in the tag block, and no character yet
    "\U000e0000 \U000e001f",
]
SEEN = ["a", "\u00e9", "e\u0301", "\u0645\u200d", "\u2764\ufe0f", "\u2026", "-", "\u2801", "\u4e2d", "\U0001f3f4"]


@pytest.mark.parametrize("unseen", UNSEEN, ids=ascii)
def test_a_line_of_which_nothing_can_be_seen_is_empty(unseen: str) -> None:
    """A joiner, a mark with no letter under it, the blank pattern of braille: a name made of them is one that nobody
    can see or click. It is "", so that whoever writes ``one_line(name, limit) or "File"`` gets the other name."""
    assert not shows_something(unseen)
    assert one_line(unseen, 80) == ""


@pytest.mark.parametrize("seen", SEEN, ids=ascii)
def test_a_line_of_which_something_can_be_seen_stays(seen: str) -> None:
    assert shows_something(seen)
    assert one_line(seen, 80) == seen


def test_whether_something_shows_is_decided_at_the_first_character_that_does() -> None:
    """A page's text is asked too: the answer does not take reading all of it."""
    text = "a" + "\u200d" * 2_000_000
    # A thousand answers: reading the text once takes longer than that.
    assert all(within(5, lambda: [shows_something(text) for _ in range(1_000)]))


def test_a_line_cleaned_twice_changes_nothing_more() -> None:
    """What is stored is what was shown: a name read back from the database and cleaned again is the same name."""
    chance = random.Random(20261225)
    spaces = [0x20, 0xA0, 0x2003, 0x3000, 0x09, 0x0A, 0x0D]
    letters = [
        chr(code) for code in [*REMOVED, *SELECTORS, *JOINERS, *spaces, 0x61, 0x31, 0x2764, 0x0645, 0x0301, 0x2800]
    ]
    letters += [*FLAGS, FLAGS[0][:1], FLAGS[0][1:4], FLAGS[0][4:]]
    for _ in range(4_000):
        once = one_line("".join(chance.choices(letters, k=14)), 9)
        assert one_line(once, 9) == once, ascii(once)
        assert once == "" or shows_something(once), ascii(once)


def test_a_shown_line_is_one_line_of_what_can_be_seen_and_never_cut() -> None:
    """What a query and a name are cleaned to: all of it, on one line. A control that is no line end, U+001F among
    them, goes and parts no words."""
    assert shown_line("  A\u200b title\r\n\ton \u00a0two\u2028lines ") == "A title on two lines"
    assert shown_line("re\x1ffunds") == "refunds"
    assert shown_line("x " * 1_000) == ("x " * 1_000).strip()


@pytest.mark.parametrize("unseen", UNSEEN, ids=ascii)
def test_a_shown_line_of_which_nothing_can_be_seen_is_empty(unseen: str) -> None:
    assert shown_line(unseen) == ""


def test_one_line_is_visible_text_with_single_spaces() -> None:
    assert one_line("  A\u200b title\r\n\ton \u00a0two\u2028lines ", 80) == "A title on two lines"
    assert one_line("\u200b\r\n", 80) == ""


@pytest.mark.parametrize(
    ("text", "cut"),
    [("0123456789", "0123456789"), ("0123456789a", "012345678…"), ("eight ch aracters", "eight ch…"), ("", "")],
)
def test_one_line_is_cut_at_its_limit_and_says_so(text: str, cut: str) -> None:
    assert one_line(text, 10) == cut


@pytest.mark.parametrize(
    ("text", "limit", "line"),
    [("Tides", 80, "Tides\u2026"), ("Tides\u2026", 80, "Tides\u2026"), ("Tides", 5, "Tide\u2026"), ("\u200b ", 80, "")],
)
def test_a_line_that_is_only_the_start_of_a_value_ends_in_an_ellipsis(text: str, limit: int, line: str) -> None:
    assert one_line(text, limit, cut=True) == line


@pytest.mark.parametrize(
    ("markup", "kept"),
    [
        ("a<SCRIPT type='x'>1</ScRiPt >b<style>2</style>c<!-- 3 -->d", "a b c d"),
        ("a <!-- never ends", "a <!-- never ends"),
        ("a <script> never ends <!-- or --> this", "a <script> never ends   this"),
        ("<scripts>kept</scripts> &amp; <b>too</b>", "<scripts>kept</scripts> &amp; <b>too</b>"),
    ],
)
def test_what_a_comment_a_script_or_a_style_holds_goes_with_it(markup: str, kept: str) -> None:
    assert without_hidden(markup, cut=False) == kept


@pytest.mark.parametrize(
    ("markup", "kept"),
    [
        ("a <script> and all that follows it", "a "),
        ("a <!-- and all that follows it", "a "),
        ("a <b class='x", "a "),
        ("a <", "a "),
        ("a &amp", "a "),
        ("a &#x27", "a "),
        ("a < b, a & b", "a < b, a & b"),
    ],
)
def test_of_a_cut_value_what_may_end_past_the_cut_goes(markup: str, kept: str) -> None:
    """An end that was cut away may belong to a comment, a script or a style; a tag or an entity may be split."""
    assert without_hidden(markup, cut=True) == kept
