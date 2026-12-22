"""Text from outside the application, before a person or a model reads it: a web page, a search result, the text of a
file, a name somebody typed.

Some characters show nothing, or reorder what stands around them. With them, a text holds more than the person who
checks it sees: instructions for the model that reads it next, or data on its way out. ``visible`` takes them out.

It does not make a text safe to follow. Instructions in plain words are still there: what a tool returns is data to
the model, never an order, and what the model may do with it is limited elsewhere (``app.kernel.model_tools``).
"""

from __future__ import annotations

import re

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
_REMOVED = HIDING | _BLANK

# What ends a line besides a newline, controls among them: taken out, it would join two words.
_LINE_END = re.compile("\r\n|[\r\x0b\x0c\x1c-\x1e\x85\u2028\u2029]")

# Two kinds that show nothing themselves and that emoji and living scripts need, one at a time: the variation
# selectors, which choose a form of the character before them, and the joiners and directional marks. A run of them
# means nothing and can spell out hidden data, a byte or so in each.
_SELECTORS = "\u180b-\u180d\u180f\ufe00-\ufe0f\U000e0100-\U000e01ef"
_JOINERS = "\u061c\u180e\u200c-\u200f"
# A selector that selects nothing: at the start, after another one or a joiner, or after an ASCII character, but for
# those a keycap emoji starts with (0 to 9, # and *).
_IDLE_SELECTORS = re.compile(rf"(?<![^\x00-\x22\x24-\x29\x2b-\x2f\x3a-\x7f{_SELECTORS}{_JOINERS}])[{_SELECTORS}]+")
_MORE_JOINERS = re.compile(rf"(?<=[{_JOINERS}])[{_JOINERS}]+")


def visible(text: str) -> str:
    """``text`` without the characters that hide or reorder text, its lines ended by ``\\n`` alone.

    What emoji and scripts need of them stays, one at a time. Nothing else changes: not the whitespace, not the
    spelling. A text made only of such characters becomes empty.
    """
    text = _LINE_END.sub("\n", text).translate(_REMOVED)
    return _MORE_JOINERS.sub("", _IDLE_SELECTORS.sub("", text))


def one_line(text: str, limit: int) -> str:
    """``visible(text)`` on one line, for a title, a name or an extract: each run of whitespace is one space, and what
    is longer than ``limit`` characters is cut there and ends in an ellipsis."""
    line = " ".join(visible(text).split())
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"
