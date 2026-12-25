"""Text from outside the application, before a person or a model reads it: a web page, a search result, the text of a
file, a name somebody typed.

Some characters show nothing, or reorder what stands around them. With them, a text holds more than the person who
checks it sees: instructions for the model that reads it next, or data on its way out. ``visible`` takes them out.

It does not make a text safe to follow. Instructions in plain words are still there: such a text is data to the model
that reads it, never an order, and what the model may do is limited where it is called.
"""

from __future__ import annotations

import re
import unicodedata

# C0 controls but tab and newline, DEL, C1 controls; the soft hyphen (U+00AD); U+200B and U+2060 to U+2064 (zero-width
# space, word joiner, invisible operators) and U+FEFF; the bidi embeddings and overrides (U+202A to U+202E) and
# isolates (U+2066 to U+2069); the deprecated format characters (U+206A to U+206F), which switch shaping and digit
# forms; the interlinear annotation characters (U+FFF9 to U+FFFB), which mark text to be shown apart or not at all; the
# tag characters (U+E0000 to U+E007F); and lone surrogates, which are no characters and cannot be encoded.
# For ``str.translate``.
HIDING: dict[int, None] = dict.fromkeys(
    [
        *range(0x00, 0x09),
        0x0B,
        0x0C,
        *range(0x0D, 0x20),
        0x7F,
        *range(0x80, 0xA0),
        0xAD,
        0x200B,
        *range(0x2060, 0x2065),
        0xFEFF,
        *range(0x202A, 0x202F),
        *range(0x2066, 0x206A),
        *range(0x206A, 0x2070),
        *range(0xFFF9, 0xFFFC),
        *range(0xE0000, 0xE0080),
        *range(0xD800, 0xE000),
    ]
)
# The rest of what Unicode says to show nothing for (Default_Ignorable_Code_Point), without the two kinds below: the
# combining grapheme joiner, the Hangul fillers, the Khmer inherent vowels, the format characters of shorthand and of
# music, and the reserved ones.
_BLANK: dict[int, None] = dict.fromkeys(
    [
        0x034F,
        0x115F,
        0x1160,
        0x17B4,
        0x17B5,
        0x2065,
        0x3164,
        0xFFA0,
        *range(0xFFF0, 0xFFF9),
        *range(0x1BCA0, 0x1BCA4),
        *range(0x1D173, 0x1D17B),
        *range(0xE0080, 0xE0100),
        *range(0xE01F0, 0xE1000),
    ]
)
# The tag characters spell out ASCII that shows nothing: a whole message can travel behind one letter. Emoji has one use
# for them, after a black flag, and of those flags three are recommended (UTS 51): England, Scotland and Wales. These
# stay, whole; every other tag goes. So the tags are not left to ``str.translate``.
_REMOVED = {code: None for code in HIDING | _BLANK if not 0xE0000 <= code <= 0xE007F}
_TAGS = re.compile(
    "(\U0001f3f4\U000e0067\U000e0062"  # a black flag, then the tags "gb"
    "(?:\U000e0065\U000e006e\U000e0067|\U000e0073\U000e0063\U000e0074|\U000e0077\U000e006c\U000e0073)"  # eng, sct, wls
    "\U000e007f)"  # and the tag that ends them
    "|[\U000e0000-\U000e007f]+"
)

# What ends a line besides a newline, controls among them: taken out, it would join two words.
_LINE_END = re.compile("\r\n|[\r\x0b\x0c\x1c-\x1e\x85\u2028\u2029]")

# Two kinds that show nothing themselves and that emoji and living scripts need, one at a time: the variation
# selectors, which choose a form of the character before them, and the joiners and directional marks. A run of them
# means nothing and can spell out hidden data, a byte or so in each.
_SELECTORS = "\u180b-\u180d\u180f\ufe00-\ufe0f\U000e0100-\U000e01ef"
_JOINERS = "\u061c\u180e\u200c-\u200f"
# A selector that selects nothing: at the start, after another one or a joiner, after a space of any kind, or after an
# ASCII character, but for those a keycap emoji starts with (0 to 9, # and *).
_IDLE_SELECTORS = re.compile(rf"(?<![^\x00-\x22\x24-\x29\x2b-\x2f\x3a-\x7f\s{_SELECTORS}{_JOINERS}])[{_SELECTORS}]+")
_MORE_JOINERS = re.compile(rf"(?<=[{_JOINERS}])[{_JOINERS}]+")


def visible(text: str) -> str:
    """``text`` without the characters that hide or reorder text, its lines ended by ``\\n`` alone.

    What emoji and scripts need of them stays: a selector or a joiner, one at a time, and the tags of three flags.
    Nothing else changes: not the whitespace, not the spelling. A text made only of such characters becomes empty.
    """
    text = _without_stray_tags(_LINE_END.sub("\n", text).translate(_REMOVED))
    return _MORE_JOINERS.sub("", _IDLE_SELECTORS.sub("", text))


# Where a comment, a script or a style element starts, and where each ends.
_HIDDEN_START = re.compile(r"<!--|<(script|style)(?![a-z0-9-])", re.IGNORECASE)
_HIDDEN_END = {
    "": re.compile(r"-->"),
    "script": re.compile(r"</script(?![a-z0-9-])", re.IGNORECASE),
    "style": re.compile(r"</style(?![a-z0-9-])", re.IGNORECASE),
}
# A tag or an entity that a cut splits: what follows it in the value would close it.
_CUT_TAG = re.compile(r"<(?:[a-zA-Z/!?][^<>]*+)?+\Z")
_CUT_ENTITY = re.compile(r"&#?+[a-zA-Z0-9]{0,40}+\Z")


def without_hidden(markup: str, *, cut: bool) -> str:
    """``markup`` (HTML or XML) without its comments, scripts and style elements, their content included; one that
    never ends is left as text. Where ``markup`` is only the start of a longer value (``cut``), such an end may lie past
    the cut, so all that follows its start goes, and so does a tag or an entity that the cut splits. The other tags and
    the entities stay, for the caller to read."""
    text = _outside_hidden(markup, cut=cut)
    return _CUT_ENTITY.sub("", _CUT_TAG.sub("", text)) if cut else text


def _outside_hidden(markup: str, *, cut: bool) -> str:
    """What stands outside the comments, scripts and styles. In one pass: an end that is missing is looked for once."""
    kept: list[str] = []
    done = position = 0  # what is copied, and where the next start is looked for
    missing: set[str] = set()
    while start := _HIDDEN_START.search(markup, position):
        element = (start[1] or "").lower()
        position = start.end()
        if element in missing:
            continue
        end = _HIDDEN_END[element].search(markup, position)
        close = -1 if end is None else (end.end() if not element else markup.find(">", end.end()) + 1)
        if close <= 0:
            if cut:
                return " ".join([*kept, markup[done : start.start()]])
            missing.add(element)
            continue
        kept.append(markup[done : start.start()])
        done = position = close
    kept.append(markup[done:])
    return " ".join(kept)


def shown_line(text: str) -> str:
    """``visible(text)`` on one line, each run of whitespace one space, and "" where nothing of it can be seen
    (``shows_something``). Cleaning what this gives gives it back, so a text that is cleaned once stays so."""
    line = " ".join(visible(text).split())
    return line if shows_something(line) else ""


def one_line(text: str, limit: int, *, cut: bool = False) -> str:
    """``shown_line(text)`` for a title, a name or an extract: what is longer than ``limit`` characters is cut there and
    ends in an ellipsis, and so does one that is only the start of a longer value (``cut``). A line of which nothing can
    be seen is "": a name nobody can read or click is no name, and ``one_line(name, limit) or "File"`` then gives the
    other one."""
    line = shown_line(text)
    if not line or (len(line) <= limit and (not cut or line.endswith("…"))):
        return line
    # A cut inside a flag leaves a black flag and tags that no longer make one.
    return _without_stray_tags(line[: limit - 1]).rstrip() + "…"


def _without_stray_tags(text: str) -> str:
    return _TAGS.sub(lambda found: found[1] or "", text)


# The kinds of characters of which nothing is seen when they stand alone: controls, format characters (the joiners and
# the marks of direction among them), marks that go on a letter (the selectors among them) and spaces. The braille
# pattern without a dot is a symbol that is blank.
_SHOWS_NOTHING = frozenset({"Cc", "Cf", "Mn", "Me", "Zs", "Zl", "Zp"})
_BLANK_PATTERN = "\u2800"
# What ``visible`` takes out, the tags among it: of a flag that keeps its tags, the black flag before them is what is
# seen. Some of it has no kind to go by, being no character yet.
_NEVER_SEEN = frozenset(HIDING) | frozenset(_BLANK)


def shows_something(text: str) -> bool:
    """Whether a reader sees anything of ``text``: a letter, a digit, a sign. A text of spaces, of what ``visible``
    takes out, and of what it keeps for the letters that need it (a joiner, a selector, an accent) shows nothing."""
    return any(
        char != _BLANK_PATTERN and ord(char) not in _NEVER_SEEN and unicodedata.category(char) not in _SHOWS_NOTHING
        for char in text
    )
