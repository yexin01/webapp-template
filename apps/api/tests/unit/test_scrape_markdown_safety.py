"""What a hostile page cannot do to the converter: write markup of its own, or make the work grow faster than the page.

SCR-07, SCR-02, T-30. The first is checked by reading the result back with a small reader of CommonMark and of the
tables of GitHub's Markdown: every link and image it finds must be one the page's elements made. The reader is
deliberately simple, and reads more as markup than a full one would, never less, for what this converter writes.
"""

from __future__ import annotations

import random
import re
import string
from html import escape
from itertools import count

import pytest

from app.kernel.web_address import web_address
from app.modules.scrape.adapters import page_tree
from app.modules.scrape.adapters.markdown import fenced_text, read_html
from app.modules.scrape.domain import MAX_MARKDOWN, cut_markdown
from tests.cpu_budget import within

URL = "https://site.test/docs/page"

# ------------------------------------------------------------------------------------------------------- the reader

_QUOTE = re.compile(r" {0,3}> ?")
# A list mark: up to three spaces, a bullet or a number, then a space or the end of the line.
_ITEM = re.compile(r"( {0,3})([-+*]|(\d{1,9})[.)])(?= |$)( *)")
_THEMATIC = re.compile(r" {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*")
_UNDERLINE = re.compile(r"(-+|=+)[ \t]*")
_HEADING = re.compile(r"#{1,6}( |$)")
_FENCE = re.compile(r"(`{3,})[^`]*$|(~{3,})")
_DELIMITER_ROW = re.compile(r"\|?[ \t]*:?-+:?[ \t]*(\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*")
_DESTINATION = re.compile(r"""\]\(\s*<?((?:\\.|\([^()\s]*\)|[^()\s\\])*)>?(?:\s+(?:"[^"]*"|'[^']*'))?\s*\)""")
_TAG = re.compile(r"<[A-Za-z!/?]")

Found = tuple[str, str]  # "link", "image" or "html", and where to


def _inline(text: str) -> list[Found]:
    found: list[Found] = []
    open_brackets: list[str] = []
    at = 0
    while at < len(text):
        character = text[at]
        if character == "\\" and at + 1 < len(text) and text[at + 1] in string.punctuation:
            at += 2
        elif character == "`":
            run = len(re.compile("`+").match(text, at)[0])  # type: ignore[index]
            close = re.compile(rf"(?<!`)`{{{run}}}(?!`)").search(text, at + run)
            at = close.end() if close else at + run
        elif _TAG.match(text, at):
            found.append(("html", text[at : at + 20]))
            at += 1
        elif text.startswith("![", at):
            open_brackets.append("image")
            at += 2
        elif character == "[":
            open_brackets.append("link")
            at += 1
        elif character == "]" and open_brackets:
            kind = open_brackets.pop()
            if destination := _DESTINATION.match(text, at):
                found.append((kind, destination[1]))
                at = destination.end()
            else:
                at += 1
        else:
            at += 1
    return found


def _cells(row: str) -> list[str]:
    """A table row split as GitHub splits it: at each pipe that no backslash escapes, before anything else is read."""
    cells = [""]
    for token in re.findall(r"\\.|\||[^\\|]+|\\$", row):
        if token == "|":
            cells.append("")
        else:
            cells[-1] += "|" if token == "\\|" else token
    if not cells[0].strip():
        cells = cells[1:]
    if cells and not cells[-1].strip():
        cells = cells[:-1]
    return cells


def _held(line: str, containers: list[int]) -> tuple[int, str]:
    """How many of the open containers, outermost first, ``line`` stands in, and what of it stands in the innermost."""
    for held, width in enumerate(containers):
        if not width and (quote := _QUOTE.match(line)):
            line = line[quote.end() :]
        elif width and (not line.strip() or len(line) - len(line.lstrip(" ")) >= width):
            line = line[width:]
        else:
            return held, line
    return len(containers), line


def _opened(line: str, *, under_text: bool) -> tuple[list[int], str]:
    """The quotes and list items that start at the head of ``line``, and what stands in them.

    Right under a line of text, only a bullet or the number 1, with something after it, starts a list: any other number
    there is more of the text. Nothing starts a list from four spaces in.
    """
    opened: list[int] = []
    while not _THEMATIC.fullmatch(line):
        if quote := _QUOTE.match(line):
            opened.append(0)
            line = line[quote.end() :]
            continue
        item = _ITEM.match(line)
        if item is None:
            break
        empty = not line[item.end() :]
        if under_text and not opened and (empty or int(item[3] or 1) != 1):
            break
        gap = len(item[4]) if 1 <= len(item[4]) <= 4 and not empty else 1
        opened.append(len(item[1]) + len(item[2]) + gap)
        line = line[opened[-1] :]
    return opened, line


def reading(markdown: str) -> list[Found]:
    """Every link, image and piece of HTML a reader finds in ``markdown``."""
    found: list[Found] = []
    paragraph: list[str] = []
    containers: list[int] = []  # the open ones: 0 for a quote, else how far the lines of a list item are set in
    in_table, fence = False, ""

    def end_paragraph() -> None:
        found.extend(_inline("\n".join(paragraph)))
        paragraph.clear()

    for line in markdown.split("\n"):
        held, rest = _held(line, containers)
        all_held = held == len(containers)
        if fence and all_held:
            if re.fullmatch(rf" {{0,3}}{fence[0]}{{{len(fence)},}}[ \t]*", rest):
                fence = ""
            continue
        fence = ""  # what held it has ended
        opened, rest = _opened(rest, under_text=bool(paragraph) and all_held)
        text = rest.lstrip(" ")
        set_in = len(rest) - len(text) >= 4  # too far to start a block of any kind but one of code
        opening = None if set_in else _FENCE.match(text)
        heading = not set_in and _HEADING.match(text)
        rule = not set_in and _THEMATIC.fullmatch(text)
        if paragraph and text and not (all_held or opened or opening or heading or rule):
            paragraph.append(text)  # the paragraph goes on, though the line is not set in as far as it
            continue
        if opened or not all_held:
            end_paragraph()
            in_table = False
            containers[held:] = opened
        if opening or not text:
            end_paragraph()
            in_table, fence = False, (opening[1] or opening[2]) if opening else ""
        elif set_in and not paragraph:
            found.extend(_inline(text))  # a block of code that is only set in: read all the same, to err that way
        elif heading:
            end_paragraph()
            found.extend(_inline(text))
        elif paragraph and not set_in and _UNDERLINE.fullmatch(text):
            end_paragraph()  # the underline of a heading, which comes before a table
        elif rule:
            end_paragraph()
            in_table = False
        elif in_table:
            found.extend(item for cell in _cells(text) for item in _inline(cell))
        elif paragraph and _DELIMITER_ROW.fullmatch(text) and len(_cells(paragraph[-1])) == len(_cells(text)):
            header = paragraph.pop()
            end_paragraph()
            found.extend(item for cell in _cells(header) for item in _inline(cell))
            in_table = True
        else:
            paragraph.append(text)
    end_paragraph()
    return found


@pytest.mark.parametrize(
    ("written", "found"),
    [
        ("`![x](u)`", []),
        ("\\``![x](u)`", []),
        ("``![x](u)`", [("image", "u")]),
        ("\\`![x](u)`", [("image", "u")]),
        ("\\![x](u)", [("link", "u")]),
        ("[a](u) <b> \\<c>", [("link", "u"), ("html", "<b> \\<c>")]),
        ("```\n![x](u)\n```", []),
        ("> ```\n> ![x](u)\n> ```", []),
        ("| `![x](u)\\|z` |\n| --- |", []),
        ("h\n:-:\n`![x](u)|z`", [("image", "u")]),
        ("h\n---\n`a|![x](u)`", []),
        ("| h | i |\n| --- | --- |\n| `a|![x](u)` |", [("image", "u")]),
        # Under a line of text only a bullet or the number 1 starts a list, and nothing starts one four spaces in.
        ("x\n9. ```\n<b>", [("html", "<b>")]),
        ("x\n0. ```\n<b>", [("html", "<b>")]),
        ("x\n1. ```\n   <b>\n   ```", []),
        ("x\n    - ```\n<b>", [("html", "<b>")]),
        ("   x\n9. ```\n   <b>\n   ```", [("html", "<b>")]),
        ("- a\n  9. ```\n<b>", [("html", "<b>")]),
        # Anywhere else any number does: after an empty line, or to end the list item whose text stands above.
        ("x\n\n9. ```\n   <b>\n   ```", []),
        ("- a\n9. ```\n   <b>\n   ```", []),
        ("> a\n9. ```\n   <b>\n   ```", []),
    ],
)
def test_the_reader_of_these_tests_reads_as_markdown_does(written: str, found: list[Found]) -> None:
    assert reading(written) == found


# ----------------------------------------------------------------------------------------- nothing of the page's own

_EVIL = "https://evil.test/i.png"
HOSTILE = [f"![x]({_EVIL})", f"[x]({_EVIL})", "<img src=x onerror=alert(1)>"]
AROUND = {
    "a backtick before": "<p>`{code}</p>",
    "a backtick after": "<p>{code}`</p>",
    "backticks around": "<p>``{code}``</p>",
    "a backtick in code before": "<p><code>`</code>{code}</p>",
    "another code before": "<p><code>a`b</code>{code}<code>c</code></p>",
    "in a link's text": "<p><a href='/x'>`{code}</a></p>",
    "in a heading": "<h2>`{code}</h2>",
    "in a table cell": "<table><tr><td>`{code}</td><td>b</td></tr></table>",
    "a pipe in a table cell": "<table><tr><td><code>\\|</code>{code}</td><td>b</td></tr></table>",
    "as a row of a table the text draws": "<p>h<br>:-:<br>{code}|z</p>",
    "after a table in a list item": "<ul><li><table><tr><td>a</td><td>b</td></tr></table><p>{code}|z</p></li></ul>",
    "behind a fence the text draws": "<ul><span>~~~</span></ul><ul><li><pre>~~~\n{code}</pre></li></ul>",
    "after a long run at the start of a line": "<p><code>a `` b {code}</code></p>",
    "a link inside a link": "<p><a href='/x'>!<a href='/x'>{code}</a></a></p>",
}


@pytest.mark.parametrize("hostile", HOSTILE, ids=["image", "link", "html"])
@pytest.mark.parametrize("around", AROUND.values(), ids=AROUND.keys())
def test_code_that_holds_markup_stays_code_wherever_it_stands(around: str, hostile: str) -> None:
    """SCR-07: an image would be loaded from the other site by whatever shows the Markdown."""
    written = read_html(around.format(code=f"<code>{escape(hostile)}</code>"), URL).markdown

    assert [item for item in reading(written) if item != ("link", "https://site.test/x")] == []


@pytest.mark.parametrize(
    ("body", "written"),
    [
        ("<p>a ` b</p>", "a \\` b"),
        ("<p>`<code>x</code>`</p>", "\\``x`\\`"),
        ("<p><code>a</code><code>b</code></p>", "`a` `b`"),
        ("<p><code>a</code><span></span><code>`b</code></p>", "`a` `` `b ``"),
        ("<p><code>a``b</code></p>", "``` a``b ```"),
        ("<p><a href='/x'>!<a href='/y'>in</a></a></p>", "[!in](https://site.test/x)"),
        ("<p>head<br>:-:<br>row</p>", "head\n\\:-:\nrow"),
        ("<p>a | b</p>", "a \\| b"),
        ("<p><a href='http://a`b.test/'>x</a></p>", "x"),
    ],
)
def test_how_markup_of_the_pages_text_is_written(body: str, written: str) -> None:
    assert read_html(body, URL).markdown == written


TEXTS = [
    f"![x]({_EVIL})",
    "<img src=x onerror=alert(1)>",
    "[x](javascript:alert(1))",
    f"```\n![x]({_EVIL})",
    f"````\n``` \n![x]({_EVIL})\n`````",
    f"~~~\n![x]({_EVIL})\n~~~",
    f"    ![x]({_EVIL})",
    f"a`b![x]({_EVIL})`",
    f"> ```\n![x]({_EVIL})",
    f"\r\n```\r![x]({_EVIL})\r\n\u2028```\u2029![x]({_EVIL})",
    f"`\x00``\n![x]({_EVIL})",
]


@pytest.mark.parametrize("text", TEXTS, ids=ascii)
def test_text_that_is_not_html_writes_no_markup(text: str) -> None:
    """SCR-07: a CSV or a Markdown file is shown as what it says, not as what it would draw."""
    written, truncated = fenced_text(text)

    assert reading(written) == []
    assert truncated is False
    assert "![x]" in written or "<img" in written or "[x]" in written  # nothing of what it says is lost


@pytest.mark.parametrize(
    "text",
    [
        "x" * (2 * MAX_MARKDOWN),
        "`" * (2 * MAX_MARKDOWN),
        "a ``` b\n" * 30_000,
        "`" * 60_000 + f"\n![x]({_EVIL})",
        f"![x]({_EVIL})\n" + "`" * MAX_MARKDOWN,
    ],
    ids=["long", "backticks", "many fences", "a long run", "a long run at the end"],
)
def test_a_text_too_long_is_cut_inside_its_block(text: str) -> None:
    written, truncated = fenced_text(text)

    assert truncated is True
    assert len(written) <= MAX_MARKDOWN
    lines = written.split("\n")
    assert lines[0] == lines[-1]
    assert set(lines[0]) == {"`"}
    assert max(map(len, re.findall("`+", "\n".join(lines[1:-1]))), default=0) < len(lines[0])
    assert reading(written) == []


def test_a_text_that_says_nothing_is_nothing() -> None:
    assert fenced_text(" \n\n\u200b") == ("", False)


def test_a_cut_of_a_block_of_text_leaves_no_markup_behind() -> None:
    """The model's tool cuts what it shows: a block whose end is cut off stays a block."""
    written, _truncated = fenced_text(f"``` ![x]({_EVIL})\n" * 2_000)

    for limit in (10, 100, 20_000, len(written) - 2):
        assert reading(cut_markdown(written, limit)) == []


_ALPHABET = [
    *["`", "``", "```", "\\", "[", "]", "(", ")", "!", "|", "<", ">", "~~~", ":-", "-:", "---", "===", "#", "&"],
    *[f"![i]({_EVIL})", "[l](https://evil.test/l)", "<b>x</b>", "<https://evil.test/a>"],
    *[" ", " ", "a", "b", "1.", "- "],
]
_HREFS = ["/a", "b?x=`1`", "https://other.test/(x)", "http://a`b.test/", "c|d", "javascript:alert(1)", "", "//h.test/x"]
_STARTS = ["0", "1", "2", "9", "100", "9999999", "x"]
_TAGS = [
    *["p", "div", "span", "em", "h2", "ul", "ol", "li", "blockquote", "table", "pre", "br", "img", "hr"],
    *["code", "code", "a", "a"],  # twice as often: they are what could make a link
]


def _random_page(rng: random.Random, depth: int = 0) -> str:
    if depth > 5 or rng.random() < 0.3:
        return escape("".join(rng.choice(_ALPHABET) for _ in range(rng.randint(1, 4))), quote=False)
    tag = rng.choice(_TAGS)

    def inner() -> str:
        return "".join(_random_page(rng, depth + 1) for _ in range(rng.randint(1, 3)))

    if tag == "a":
        return f'<a href="{escape(rng.choice(_HREFS))}">{inner()}</a>'
    if tag == "img":
        return f'<img alt="{escape(rng.choice(_ALPHABET))}">'
    if tag in ("br", "hr"):
        return f"<{tag}>"
    if tag == "ol" and rng.random() < 0.7:
        return f'<ol start="{rng.choice(_STARTS)}">{inner()}</ol>'
    if tag == "table":
        columns = rng.randint(1, 3)
        rows = ("".join(f"<td>{inner()}</td>" for _ in range(columns)) for _ in range(rng.randint(1, 3)))
        return f"<table>{''.join(f'<tr>{row}</tr>' for row in rows)}</table>"
    return f"<{tag}>{inner()}</{tag}>"


def test_no_generated_page_writes_a_link_or_an_image_of_its_own() -> None:
    """SCR-07, over pages made of the characters Markdown gives a meaning, whole and cut at any place."""
    own = {address.replace("(", "%28").replace(")", "%29") for href in _HREFS if (address := web_address(href, URL))}
    links = 0
    for seed in range(1_500):
        rng = random.Random(seed)
        page = "".join(_random_page(rng) for _ in range(rng.randint(1, 5)))
        written = read_html(page, URL).markdown
        cuts = [written, *(cut_markdown(written, rng.randrange(len(written) + 1)) for _ in range(12 if written else 0))]
        for markdown in cuts:
            found = reading(markdown)
            assert [item for item in found if item[0] != "link" or item[1] not in own] == [], (seed, page, markdown)
            links += len(found)

    assert links > 1_000  # the pages do make links: the check is of something


@pytest.mark.parametrize(
    ("markdown", "limit", "kept"),
    [
        ("plain words", 7, "plain w"),
        ("see `![x](u)` now", 9, "see "),
        ("see ``a`b`` now", 10, "see "),
        ("see `code` now", 10, "see `code`"),
        ("a ` lone backtick", 8, "a ` lone"),
        ("go [there](https://a.test/) now", 8, "go "),
        ("go [there](https://a.test/) now", 20, "go "),
        ("go [`x`](https://a.test/) now", 6, "go "),
        ("a\\`b", 2, "a"),
        ("first `one`\nsecond `two` end", 22, "first `one`\nsecond "),
        ("short", 50, "short"),
        # The run that ends the code starts past the cut.
        ("see `aaaaaaaa` x", 8, "see "),
        ("see `a``b` x", 8, "see "),
        # Runs without an end are plain text.
        ("a ` b `` c ``` d", 14, "a ` b `` c ```"),
        ("\\``xx` y", 5, "\\`"),
    ],
)
def test_text_is_never_cut_inside_code_or_a_link(markdown: str, limit: int, kept: str) -> None:
    """SCR-02, SCR-07: half a piece of code is an opening mark without its end, and what it held is markup again."""
    assert cut_markdown(markdown, limit) == kept


def test_a_page_cut_at_the_limit_is_not_cut_inside_code() -> None:
    document = read_html(f"<p>{'w ' * 49_990}<code>{escape(HOSTILE[0])}{' x' * 40}</code></p>", URL)

    assert document.truncated is True
    assert reading(document.markdown) == []


@pytest.mark.parametrize(
    "page",
    [
        '<ol start="9"><ul>x</ul><li><pre>{code}</pre></li></ol>',
        '<ol start="2"><li><ul><ul>x</ul></ul><p>y</p></li><li><pre>{code}</pre></li></ol>',
    ],
    ids=["after a list that starts with text", "after an item that starts set in"],
)
def test_code_below_a_line_of_text_in_a_list_stays_code(page: str) -> None:
    """SCR-07: under a line of text, "9. ```" opens no list and so no code: the code would be the page's own markup."""
    code = f"<img src=x onerror=alert(1)> [x](javascript:alert(1)) ![x]({_EVIL})"

    written = read_html(page.format(code=escape(code)), URL).markdown

    assert code in written
    assert reading(written) == []


# ------------------------------------------------------------------------------------------------------- linear work

_LEAVES = "<b>word</b> " * 40_000  # 80,000 of the 100,000 nodes a page may have


def _nested(start: str, end: str, times: int, inside: str = _LEAVES) -> str:
    return start * times + inside + end * times


NESTED = {
    "pre": _nested("<pre>", "</pre>", 100),
    "a": _nested("<a href=/x>", "</a>", 100),
    "pre around a": _nested("<pre>", "</pre>", 50, _nested("<a href=/x>", "</a>", 49)),
    "form": _nested("<form>", "</form>", 100),
    "table": _nested("<table><tr><td>", "</td></tr></table>", 33),
    "table of two cells": _nested("<table><tr><td>x</td><td>", "</td></tr></table>", 33),
    "main": _nested("<main>", "</main>", 100),
    "empty main": _nested("<main>", "</main>", 98, "<i></i>") * 500 + "<p>text</p>",
    "ul": _nested("<ul><li>", "</li></ul>", 50),
    "blockquote": _nested("<blockquote>", "</blockquote>", 100),
    "span around blocks": _nested("<span>", "</span>", 98, "<div>word</div>" * 30_000),
    "many deep links": "".join(_nested(f"<a href=/{n}>", "</a>", 97, "x") for n in range(500)),
    "one long link": "<a href=/x>" + "<b>word </b>" * 40_000 + "</a>",
}


@pytest.mark.parametrize("page", NESTED.values(), ids=NESTED.keys())
def test_deeply_nested_pages_are_read_in_time_that_grows_with_their_size(page: str) -> None:
    """SCR-02, T-30: no page may keep the interpreter busy for long, and with it every other request.

    Processor time, measured against this machine's own speed (``tests.cpu_budget``), so that a slow or busy machine
    does not decide. A walk within a walk takes minutes for some of these.
    """
    within(20, lambda: read_html(page, URL))


def _ticking(monkeypatch: pytest.MonkeyPatch) -> None:
    """A clock that moves one second each time the converter looks at it."""
    ticks = count()
    monkeypatch.setattr(page_tree, "monotonic", lambda: float(next(ticks)))


@pytest.mark.parametrize(
    "page",
    ["<p>" + "x" * 1_000_000 + "</p>", "<b>a</b>" * 30_000],
    ids=["while parsing", "while measuring"],
)
def test_past_the_deadline_the_work_stops(monkeypatch: pytest.MonkeyPatch, page: str) -> None:
    """SCR-02: the read's deadline holds for the reading of the page too."""
    _ticking(monkeypatch)

    document = read_html(f"<title>T</title>{page}", URL, deadline=3)

    assert (document.markdown, document.links, document.truncated) == ("", (), True)
    assert document.title == "T"


@pytest.mark.parametrize(
    ("body", "written"),
    [
        ("".join(f"<p>Number {n}.</p>" for n in range(200)), "Number"),
        ("<ul>" + "".join(f"<li>Number {n}</li>" for n in range(200)) + "</ul>", "- Number"),
        ("<table>" + "".join(f"<tr><td>Number {n}</td><td>x</td></tr>" for n in range(200)) + "</table>", "| Number"),
    ],
    ids=["paragraphs", "list", "table"],
)
def test_past_the_deadline_what_was_written_is_returned_as_cut(
    monkeypatch: pytest.MonkeyPatch, body: str, written: str
) -> None:
    _ticking(monkeypatch)

    document = read_html(body, URL, deadline=40)

    assert document.truncated is True
    assert 0 < document.markdown.count(written) < 200


def test_without_a_deadline_the_clock_is_not_looked_at(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(page_tree, "monotonic", lambda: pytest.fail("no deadline, no clock"))

    assert read_html("<p>a</p>", URL).markdown == "a"
