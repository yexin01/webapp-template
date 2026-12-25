"""Text of an index, made plain (SCH-04): a title, a name, a venue or an abstract without its markup.

Records carry the markup of their publishers: HTML in titles, JATS (``<jats:p>``, ``<jats:italic>``) in abstracts,
MathML in formulas, and entities in all of them. A page that shows text only would show the tags. They are removed in
one pass, and what reads like markup after that pass stays as it is written.

Every step is linear in what is read, and only a few times what is kept is read: a record's text is as long as a
stranger made it.
"""

from __future__ import annotations

import contextlib
import html
import re

from app.kernel.text import one_line

# What is read of a value, as a multiple of what is kept of it. The markup of one formula is many times its text.
TEXT_READ_FACTOR = 8
# No abstract has this many words: an index that names a place past it is not read.
MAX_INDEX_POSITIONS = 100_000

# Where a comment, a script or a style element starts.
_HIDDEN_START = re.compile(r"<!--|<(script|style)(?![a-z0-9-])", re.IGNORECASE)
_HIDDEN_END = {
    "": re.compile(r"-->"),
    "script": re.compile(r"</script(?![a-z0-9-])", re.IGNORECASE),
    "style": re.compile(r"</style(?![a-z0-9-])", re.IGNORECASE),
}
# How often the kernel's rule for a line is applied again to what it returned, until it changes nothing more. Once
# more settles a line under the rule as it is; the rest is for a rule that changes.
_SETTLING_PASSES = 4
# A tag that a cut splits: what follows it in the value closes it. And an entity that a cut splits.
_CUT_TAG = re.compile(r"<(?:[a-zA-Z/!?][^<>]*+)?+\Z")
_CUT_ENTITY = re.compile(r"&#?+[a-zA-Z0-9]{0,40}+\Z")
_ELLIPSIS = "\u2026"
# What has the shape of a tag: a name, with the prefix of a namespace or without one, and what stands before its end.
# Each quantifier keeps what it took, so a "<" that opens no tag is passed once.
_TAG = re.compile(r"</?+([a-zA-Z][a-zA-Z0-9_.-]*+(?::[a-zA-Z][a-zA-Z0-9_.-]*+)?+)(?:\s[^<>]*+)?+/?+>")

# The elements of HTML, of JATS, of MathML and of the face markup in Crossref's records. Only these are removed, so that
# "Vec<T>" or "a < b" stay as written. Where one of the first group stood, a space stands: they end a line or a block.
_BLOCK = frozenset(
    {"abstract", "address", "article", "aside", "blockquote", "body", "br", "break", "caption", "dd", "details"}
    | {"dialog", "disp-formula", "disp-quote", "div", "dl", "dt", "figcaption", "figure", "footer", "form", "h1"}
    | {"h2", "h3", "h4", "h5", "h6", "head", "header", "hr", "html", "label", "li", "list", "list-item", "main"}
    | {"menu", "nav", "ol", "p", "pre", "sec", "section", "summary", "table", "tbody", "td", "tfoot", "th", "thead"}
    | {"title", "tr", "ul"}
)
_INLINE = frozenset(
    {"a", "abbr", "acronym", "b", "bdi", "bdo", "big", "button", "center", "cite", "code", "col", "colgroup"}
    | {"data", "del", "dfn", "em", "embed", "font", "i", "iframe", "img", "input", "ins", "kbd", "legend", "link"}
    | {"mark", "meta", "meter", "noscript", "object", "optgroup", "option", "output", "param", "picture"}
    | {"progress", "q", "rp", "rt", "ruby", "s", "samp", "script", "select", "small", "source", "span", "strike"}
    | {"strong", "style", "sub", "sup", "svg", "template", "textarea", "time", "track", "tt", "u", "var", "video"}
    | {"wbr"}
    # The face markup of JATS and of Crossref's records.
    | {"alternatives", "bi", "bold", "ext-link", "inf", "inline-formula", "it", "italic", "monospace"}
    | {"named-content", "ovl", "overline", "roman", "sans-serif", "sc", "scp", "styled-content", "tex-math"}
    | {"underline", "xref"}
    # MathML.
    | {"annotation", "annotation-xml", "math", "menclose", "merror", "mfenced", "mfrac", "mi", "mmultiscripts"}
    | {"mn", "mo", "mover", "mpadded", "mphantom", "mroot", "mrow", "mspace", "msqrt", "mstyle", "msub", "msubsup"}
    | {"msup", "mtable", "mtd", "mtext", "mtr", "munder", "munderover", "semantics"}
)


def plain_text(value: object, limit: int) -> str:
    """``value`` as plain text on one line, of at most ``limit`` characters (ending in an ellipsis where it was cut).

    Tags, comments and scripts go, entities are read, and then what hides or reorders text goes
    (``kernel.text.one_line``), so that writing it as an entity does not keep it. What reads like an entity after that
    stays as it is: the pages show text only. What is not text is empty.

    Only the first ``TEXT_READ_FACTOR`` times ``limit`` characters of ``value`` are read.
    """
    if not isinstance(value, str):
        return ""
    read = limit * TEXT_READ_FACTOR
    cut = len(value) > read
    text = _without_hidden(value[:read], cut=cut)
    if cut:
        text = _CUT_ENTITY.sub("", _CUT_TAG.sub("", text))
    if "<![CDATA[" in text:  # the marks around a formula's source, whose content is text
        text = text.replace("<![CDATA[", "").replace("]]>", "")
    text = _TAG.sub(_without_tag, text)
    # An entity with a number of thousands of digits, which Python refuses to read, stays as text.
    with contextlib.suppress(ValueError):
        text = html.unescape(text)
    return _line(text, limit, cut=cut)


def as_text(value: object, limit: int) -> str:
    """``value`` on one line of at most ``limit`` characters, for text that is no markup: what a caller repeats of a
    work was made plain once already, and what reads like a tag in it is text. As much of it is read as of markup."""
    if not isinstance(value, str):
        return ""
    read = limit * TEXT_READ_FACTOR
    return _line(value[:read], limit, cut=len(value) > read)


def abstract_from_index(index: object, limit: int) -> str:
    """The abstract an inverted index spells, still with its markup: each word of the index stands at the places the
    index names, in their order. OpenAlex gives an abstract in no other form.

    Empty when the places are no sane sequence: one that is no whole number, below zero, past what an abstract can
    hold, or named twice. A place that no word stands at is not an error. Linear: the places are bounded, so they are
    walked in order without being sorted, and only the words that can be kept are joined. Of an abstract longer than
    what is read of a text, a little more than that is returned, so that its reader knows it was cut.
    """
    if not isinstance(index, dict):
        return ""
    words: dict[int, str] = {}
    for word, positions in index.items():
        if not isinstance(word, str) or not isinstance(positions, list):
            return ""
        for position in positions:
            if type(position) is not int or not 0 <= position < MAX_INDEX_POSITIONS or position in words:
                return ""
            words[position] = word
    read = limit * TEXT_READ_FACTOR
    kept: list[str] = []
    length = 0
    for position in range(max(words, default=-1) + 1):
        word = words.get(position)
        if word is None:
            continue
        kept.append(word[: read + 1])
        length += len(word) + 1
        if length > read + 1:  # the words and the spaces between them are longer than what is read
            break
    return " ".join(kept)


def settled(text: str, limit: int) -> str:
    """``text`` on one line of at most ``limit`` characters that the kernel's rule for such a line
    (``kernel.text.one_line``) leaves as it is: the rule, applied until it changes nothing more.

    ``Work`` and ``Author`` check their texts with that rule, and applied once it does not always return what it
    would leave alone: a character that shows nothing can lose its reason to stay when the space before it becomes a
    plain one. A text that does not settle is not kept: empty, and never one that a work would refuse.
    """
    line = one_line(text, limit)
    for _ in range(_SETTLING_PASSES):
        again = one_line(line, limit)
        if again == line:
            return line
        line = again
    return ""


def _line(text: str, limit: int, *, cut: bool) -> str:
    """``text`` on one line of at most ``limit`` characters (``settled``). Where it is only the start of a longer
    value (``cut``), it ends in an ellipsis, as a line that is cut at the limit does."""
    line = settled(text, limit)
    if cut and line and not line.endswith(_ELLIPSIS):
        line = settled(line[: limit - 1].rstrip() + _ELLIPSIS, limit)
    return line


def _without_tag(tag: re.Match[str]) -> str:
    """What stands in place of ``tag``: nothing or a space for an element that is known, the tag itself otherwise."""
    name = tag[1].lower()
    prefix, _, local = name.rpartition(":")
    if prefix:  # an element of JATS or MathML, under whatever prefix its record gives that namespace
        return " " if local in _BLOCK else ""
    if name in _BLOCK:
        return " "
    return "" if name in _INLINE else tag[0]


def _without_hidden(text: str, *, cut: bool) -> str:
    """``text`` without its comments, scripts and style elements, content included. One that never ends is left as
    text, unless ``text`` was ``cut`` from a longer value: then its end may lie past the cut, and all that follows its
    start goes. In one pass: an end that is missing is looked for once."""
    kept: list[str] = []
    done = position = 0  # what is copied, and where the next start is looked for
    missing: set[str] = set()
    while start := _HIDDEN_START.search(text, position):
        element = (start[1] or "").lower()
        position = start.end()
        if element in missing:
            continue
        end = _HIDDEN_END[element].search(text, position)
        close = -1 if end is None else (end.end() if not element else text.find(">", end.end()) + 1)
        if close <= 0:
            if cut:
                return " ".join([*kept, text[done : start.start()]])
            missing.add(element)
            continue
        kept.append(text[done : start.start()])
        done = position = close
    kept.append(text[done:])
    return " ".join(kept)
