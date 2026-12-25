"""HTML to Markdown (SCR-04): the main text of a page, with its headings, lists, tables, code, quotes and links.

The half of the converter that writes; ``page_tree.py`` reads the page into a bounded tree. Everything here is text
from outside, and this module is the only writer of the pack's Markdown. What it writes holds no HTML of the page's, no
image, and no link but those the page's own elements made, each to ``http`` or ``https`` (SCR-07): the text is escaped,
code is fenced so that nothing in it can end the fence, and marks that would read otherwise when they meet are kept
apart. The read's deadline holds here too.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field

from app.kernel.text import one_line, visible
from app.kernel.web_address import web_address
from app.modules.scrape.adapters.page_tree import (
    BLOCKS,
    HEADINGS,
    LISTS,
    SPACE,
    Clock,
    Node,
    Tree,
    measure,
    names,
    walk,
)
from app.modules.scrape.domain import (
    MAX_LINKS,
    MAX_MARKDOWN,
    Link,
    cut_markdown,
    destination,
    page_form,
)

MAX_MARKS = 6  # levels of quote and list marks written: every level repeats its mark on every line
_MAX_COLUMNS = 50
# Both count the characters that are not spaces. A page that holds scripts and less text than the first draws itself:
# "Loading…" is not the text. Below the second, no block within the body is looked for as the page's content.
_ALMOST_NO_TEXT = 25
_DENSE_TEXT = 160
_MAX_TITLE, _MAX_DESCRIPTION, _MAX_LINK_TEXT = 300, 1_000, 300
_LINK_TEXT_READ = 4 * _MAX_LINK_TEXT  # characters of a link's content looked at, its spaces included
# Around the text of a page rather than of it. Their links are still listed.
_CHROME_ROLES = names("banner complementary contentinfo menu menubar navigation search")
_LANGUAGE = re.compile(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{1,8}){0,3}")
_CODE_LANGUAGE = re.compile(r"(?:^|\s)(?:language|lang)-([A-Za-z0-9+#.-]{1,30})(?:\s|$)")
# The characters of the page's text that could write a link, an image, HTML, code or a table's cell.
_MARKUP = str.maketrans({character: f"\\{character}" for character in "\\[]<`|"})
# What at the start of a line would make Markdown read the page's words as a heading, a list, a quote, a rule, a fence
# or the line under a table's header. A backtick needs no place here: the text's are escaped already, and a backslash
# before a piece of code would break it open.
_LINE_START = re.compile(r"(?m)^(?=#{1,6}(?: |$)|>|[-+*](?: |$)|=+ *$|:?-+:? *$|[-*_]{3}|={3}|~{3})")
_NUMBERED = re.compile(r"(?m)^(\d{1,9})([.)])(?= |$)")
# A pipe and the backslashes before it: in a table it parts two cells unless their number is odd, in code too. A match
# begins only where the backslashes begin: tried from each of them, a long run with no pipe would be read over and over.
_PIPE = re.compile(r"(?<!\\)(\\*)\|")
# Two marks that are taken out again at the end. One stands where a link begins, so that a "!" of the page's text
# before it cannot turn it into an image; the other at both ends of a piece of code, so that two that meet are kept
# apart: their backticks would join. ``visible`` takes control characters out of all of the page's text, so no page can
# write either.
_LINK_MARK = "\x00"
_CODE_EDGE = "\x01"
_BACKTICKS = re.compile("`+")
# A list that Markdown lets stand right under a line of text: a bullet, or a number that is 1.
_LIST_UNDER_TEXT = re.compile(r"(?:- |1\. )")
# One thing a list is made of: the mark it stands under, "" where none is written, and the blocks under that mark.
_Entry = tuple[str, list[str]]


@dataclass(frozen=True, slots=True)
class Document:
    title: str
    description: str
    language: str
    markdown: str
    links: tuple[Link, ...]
    truncated: bool
    needs_javascript: bool


def _fence(code: str) -> str:
    """A fence of backticks longer than any run of them in ``code``, so that no line of the code can end it."""
    return "`" * max(3, max(map(len, _BACKTICKS.findall(code)), default=0) + 1)


def fenced_text(text: str) -> tuple[str, bool]:
    """A text that is not HTML (plain text, Markdown, CSV) as one block of code, and whether it was cut.

    Nothing in it is markup then: a text file is shown as what it says, not as what it would draw (SCR-07). What hides
    or reorders text is taken out; a text too long is cut inside the block.
    """
    kept = visible(text).strip("\n")
    if not kept.strip():
        return "", False
    cut = len(kept) > MAX_MARKDOWN
    kept = kept[:MAX_MARKDOWN]
    while (over := len(kept) + 2 * len(fence := _fence(kept)) + 2 - MAX_MARKDOWN) > 0:
        # Never below half at once: a text of little but backticks has a fence about as long as what is left of it.
        kept, cut = kept[: max(len(kept) - over, len(kept) // 2)], True
    return f"{fence}\n{kept}\n{fence}", cut


def read_html(html: str, url: str, *, asked: str | None = None, deadline: float | None = None) -> Document:
    """The page at ``url``, read. A link to itself, to ``url`` or to the address that was ``asked`` for and led there,
    is written as its text. Past ``deadline`` (``time.monotonic``), what was written by then, as a cut page."""
    clock = Clock(deadline)
    tree = Tree()
    tree.read(html, clock)
    meta = _metadata(tree)
    measure(tree.root, clock)
    if clock.late():
        return Document(*meta, "", (), truncated=True, needs_javascript=False)
    itself = frozenset(map(page_form, (url, asked or url)))
    writer = _Writer(_base(tree, url), itself, clock)
    body = next((node for node in walk(tree.root) if node.tag == "body"), tree.root)
    # Not said of a page that was cut: what was never read is not known to be drawn by scripts.
    needs_javascript = tree.has_script and not tree.truncated and body.size < _ALMOST_NO_TEXT
    # Once more over the whole text: what hides in two pieces of it shows nothing wrong in either (app.kernel.text).
    markdown = "" if needs_javascript else visible(writer.page(body, tree.streamed))
    links = writer.links(tree.root)
    truncated = tree.truncated or writer.cut or len(markdown) > MAX_MARKDOWN
    # A page of scripts with nothing to write but what surrounds its text, a menu say, draws its text itself too.
    needs_javascript = needs_javascript or (tree.has_script and not markdown and not truncated)
    return Document(*meta, cut_markdown(markdown, MAX_MARKDOWN), links, truncated, needs_javascript)


def _metadata(tree: Tree) -> tuple[str, str, str]:
    title, description, language, og_title, og_description = "", "", "", "", ""
    for node in tree.metadata:
        if node.tag == "title":
            title = title or one_line("".join(child for child in node.children if isinstance(child, str)), _MAX_TITLE)
        elif node.tag == "html":
            declared = node.attrs.get("lang", "").strip()
            language = language or language_tag(declared)
        elif node.tag == "meta":
            key = (node.attrs.get("property") or node.attrs.get("name") or "").lower()
            content = node.attrs.get("content", "")
            if key == "description":
                description = description or one_line(content, _MAX_DESCRIPTION)
            elif key == "og:title":
                og_title = og_title or one_line(content, _MAX_TITLE)
            elif key == "og:description":
                og_description = og_description or one_line(content, _MAX_DESCRIPTION)
    return title or og_title, description or og_description, language


def language_tag(declared: str) -> str:
    """A declared language as it is, if it looks like one (``en``, ``pt-BR``); else nothing."""
    return declared if _LANGUAGE.fullmatch(declared) else ""


def _base(tree: Tree, url: str) -> str:
    for node in tree.metadata:
        if node.tag == "base" and "href" in node.attrs:
            return web_address(node.attrs["href"], url) or url
    return url


def _plain(node: Node) -> str:
    """The text that can be seen in an element, images by their alternative text."""
    parts: list[str] = []
    waiting: list[Node | str] = [node]
    while waiting:
        item = waiting.pop()
        if isinstance(item, str):
            parts.append(item)
        elif not item.hidden:
            if item.tag == "img":
                parts.append(item.attrs.get("alt", ""))
            elif item.tag == "br" or item.tag in BLOCKS:
                parts.append(" ")
            waiting.extend(reversed(item.children))
    return "".join(parts)


def _one_line(text: str) -> str:
    return SPACE.sub(" ", text).strip(" ")


def _text(text: str) -> str:
    """A run of the page's text as Markdown: no link, image, HTML, code or cell is written by it (SCR-07)."""
    return SPACE.sub(" ", text.translate(_MARKUP))


def _cell(inline: str) -> str:
    """What stands in one cell of a table, so that the table is not parted within it."""
    return _PIPE.sub(lambda found: found[1] + ("|" if len(found[1]) % 2 else "\\|"), inline.replace("\n", " "))


def _joined(blocks: list[str]) -> str:
    """The blocks of one list item, one under the other.

    An empty line keeps each what it is: a rule under a line of text would make a heading of it, and text after a quote,
    a list or a table would be read as part of it. Only a list that Markdown lets stand under a line of text goes right
    under it.
    """
    parts: list[str] = []
    for block in filter(None, blocks):
        if parts:
            parts.append("\n" if _LIST_UNDER_TEXT.match(block) else "\n\n")
        parts.append(block)
    return "".join(parts)


def _as_list(entries: list[_Entry]) -> str:
    """The items of a list, each under its mark.

    An item stands right under the one before it: all of that one is set in by its mark, so a mark at the margin ends
    it, whatever the number. Anything else gets an empty line. Under a line of text Markdown takes only ``- `` or
    ``1. `` for the start of a list, and reads "9. ```" as more of the text, with what was code after it (SCR-07).
    Nothing written starts with a space, so the lines of an item are set in by just the width of its mark.
    """
    written: list[str] = []
    marked = False
    for mark, blocks in entries:
        if written:
            written.append("\n" if marked and mark else "\n\n")
        first, *rest = _joined(blocks).split("\n")
        indent = " " * len(mark)
        written.append("\n".join([f"{mark}{first}", *(f"{indent}{line}" if line else "" for line in rest)]))
        marked = bool(mark)
    return "".join(written)


def _tidy(inline: str) -> str:
    """Lines as a browser would show them: spaces collapsed, none at the ends."""
    lines = (re.sub(" {2,}", " ", line).strip(" ") for line in inline.split("\n"))
    return "\n".join(lines).strip("\n")


def _paragraph(inline: str) -> str:
    return _NUMBERED.sub(r"\1\\\2", _LINE_START.sub(r"\\", _tidy(inline)))


def _is_chrome(node: Node, within_content: bool) -> bool:
    if node.tag in ("nav", "aside") or node.attrs.get("role", "").strip().lower() in _CHROME_ROLES:
        return True
    return node.tag == "footer" and not within_content


@dataclass(eq=False, slots=True)  # two links with the same text are still two
class _LinkText:
    """The content of one link, as far as it is looked at."""

    parts: list[str] = field(default_factory=list)
    room: int = _LINK_TEXT_READ

    def add(self, piece: str) -> None:
        self.parts.append(piece[: self.room])
        self.room -= len(piece)


class _Writer:
    def __init__(self, base: str, itself: frozenset[str], clock: Clock) -> None:
        self._base = base
        self._itself = itself  # the addresses of the page, as ``page_form`` gives them
        self._clock = clock
        self._written = 0
        self._done: set[int] = set()  # the elements already written, by identity
        self._form_limit = 0
        self._linking = False
        self.cut = False  # something of the page was left unwritten

    def _full(self) -> bool:
        """Whether nothing more is to be written: it would be cut away, or the time is up."""
        if self._written > MAX_MARKDOWN or self._clock.late():
            self.cut = True
        return self.cut

    # -- which part of the page ------------------------------------------------------------------------------------

    def page(self, body: Node, streamed: Sequence[Node]) -> str:
        """The main content of the page: its ``main``, else its one ``article``, else its densest block; then what was
        streamed late and is not in it, which its script would have put where the page waited for it."""
        self._form_limit = body.size // 2
        root = self._main(body)
        blocks = self._block(root, 0, within_content=root is not body)
        written = set(map(id, walk(root)))  # every element of what is written
        self._done.add(id(root))  # and the tops of it, not to be written again from within a block around them
        headings = [node for node in walk(body) if node.tag == "h1"]
        if root is not body and len(headings) == 1 and id(headings[0]) not in written:
            blocks = self._block(headings[0], 0, within_content=True) + blocks
            written.update(map(id, walk(headings[0])))
            self._done.add(id(headings[0]))
        seen = set(map(id, walk(body))) if streamed else set()  # not inside something hidden
        for node in streamed:  # an outer block comes before what it holds
            if id(node) in seen and id(node) not in written:
                blocks += self._block(node, 0, within_content=True)
                written.update(map(id, walk(node)))
                self._done.add(id(node))
        text = "\n\n".join(blocks).replace(_CODE_EDGE * 2, " ").replace(_CODE_EDGE, "")
        return text.replace(f"!{_LINK_MARK}", f"\\!{_LINK_MARK}").replace(_LINK_MARK, "")

    def _main(self, body: Node) -> Node:
        content = [node for node in walk(body) if node is not body]
        for node in content:
            if (node.tag == "main" or node.attrs.get("role", "").lower() == "main") and node.size:
                return node
        articles = [node for node in content if node.tag == "article"]
        if len(articles) == 1 and articles[0].size:
            return articles[0]
        if body.weight < _DENSE_TEXT:
            return body
        node = body
        while True:
            best = max(node.elements(), key=lambda child: child.weight, default=None)
            if best is None or best.tag in ("p", "pre", "ul", "ol", "table", "blockquote"):
                return node
            if best.weight < 0.7 * node.weight:
                return node
            node = best

    # -- blocks ----------------------------------------------------------------------------------------------------

    def _skips(self, node: Node, within_content: bool) -> bool:
        if node.hidden or id(node) in self._done or _is_chrome(node, within_content):
            return True
        # A search box or a sign-up form is not text; a form around the whole page is only a wrapper.
        return node.tag == "form" and node.size <= self._form_limit and not node.holds_content

    def _blocks(self, node: Node, marks: int, within_content: bool) -> list[str]:
        """The children of an element: runs of inline content become paragraphs, block elements their own blocks."""
        within_content = within_content or node.tag in ("main", "article")
        written: list[str] = []
        line: list[str] = []

        def end_line() -> None:
            paragraph = _paragraph("".join(line))
            line.clear()
            if paragraph:
                written.append(paragraph)
                self._written += len(paragraph)

        for child in node.children:
            if self._full():
                break
            if isinstance(child, str):
                line.append(_text(child))
            elif self._skips(child, within_content):
                continue
            elif child.tag in BLOCKS:
                end_line()
                written.extend(self._block(child, marks, within_content))
            elif child.holds_block and (child.tag != "a" or self._target(child)[1]):
                end_line()
                written.extend(self._blocks(child, marks, within_content))
            else:
                line.append(self._inline(child))
        end_line()
        return written

    def _block(self, node: Node, marks: int, within_content: bool) -> list[str]:
        tag = node.tag
        if tag in HEADINGS:
            heading = _tidy(self._children_inline(node)).replace("\n", " ")
            return [f"{'#' * int(tag[1])} {heading}"] if heading else []
        if tag in LISTS:
            written = _as_list(self._entries(node, marks, within_content))
            return [written] if written else []
        if tag == "blockquote":
            inner = "\n\n".join(self._blocks(node, marks + 1, within_content))
            if not inner or marks >= MAX_MARKS:
                return [inner] if inner else []
            return ["\n".join(f"> {line}" if line else ">" for line in inner.split("\n"))]
        if tag == "pre":
            return self._code_block(node)
        if tag == "hr":
            return ["***"]  # "- ---" would be a rule, and not an item of a list that holds one
        if tag == "table":
            return self._table(node, marks, within_content)
        return self._blocks(node, marks, within_content)

    def _entries(self, node: Node, marks: int, within_content: bool) -> list[_Entry]:
        """What a list is made of, in order: its items, and without a mark the text that stands directly in it."""
        ordered = node.tag == "ol"
        start = node.attrs.get("start", "").strip()
        # The site writes it, and ``int`` refuses some of what ``isdigit`` accepts: a superscript, 5,000 digits.
        number = int(start) if len(start) <= 7 and start.isascii() and start.isdigit() else 1
        entries: list[_Entry] = []
        own = False  # whether the last entry is an item of this list: no stray text, nor taken over from a list in it
        for child in self._in_list(node, within_content):
            if self._full():
                break
            if isinstance(child, str):
                if text := _paragraph(_text(child)):
                    entries.append(("", [text]))
                    own = False
                continue
            if self._skips(child, within_content):
                continue
            if child.tag in LISTS:
                # A list directly in a list stands under the item before it, as if that item held it. With no item
                # before it there is nothing to stand under, and what it is made of is this list's own.
                inner = self._entries(child, marks + 1, within_content)
                if own and entries[-1][0]:
                    entries[-1][1].append(_as_list(inner))
                else:
                    entries.extend(inner)
                continue
            if child.tag in BLOCKS:
                content = _joined(self._block(child, marks + 1, within_content))
            else:
                content = _paragraph(self._inline(child))
            if not content:
                continue
            mark = f"{number}. " if ordered else "- "
            number += 1
            entries.append((mark if marks < MAX_MARKS else "", [content]))
            own = True
        return entries

    def _in_list(self, node: Node, within_content: bool) -> Iterator[Node | str]:
        """The children of a list, with those of an element that only stands around its items in that element's place:
        a browser draws the items as the list's own."""
        waiting = node.children[::-1]
        while waiting:
            child = waiting.pop()
            wraps = (
                not isinstance(child, str)
                and child.holds_item
                and child.tag != "li"
                and child.tag not in LISTS
                and (child.tag != "a" or self._target(child)[1])
            )
            if not wraps:
                yield child
            elif not self._skips(child, within_content):
                waiting.extend(child.children[::-1])

    def _code_block(self, node: Node) -> list[str]:
        parts: list[str] = []
        waiting: list[Node | str] = [node]
        classes = [node.attrs.get("class", "")]
        while waiting:
            item = waiting.pop()
            if isinstance(item, str):
                parts.append(item)
            elif not item.hidden:
                if item.tag == "br":
                    parts.append("\n")
                elif item.tag == "code":
                    classes.append(item.attrs.get("class", ""))
                waiting.extend(reversed(item.children))
        code = "".join(parts).strip("\n")[:MAX_MARKDOWN]
        if not code.strip():
            return []
        language = next((found[1] for name in classes if (found := _CODE_LANGUAGE.search(name))), "")
        fence = _fence(code)
        self._written += len(code)
        return [f"{fence}{language}\n{code}\n{fence}"]

    def _table(self, node: Node, marks: int, within_content: bool) -> list[str]:
        rows: list[list[Node]] = []
        caption: list[str] = []
        for child in node.elements():
            if child.tag == "caption":
                caption = self._blocks(child, marks, within_content)
            elif child.tag in ("thead", "tbody", "tfoot"):
                rows.extend([list(row.elements()) for row in child.elements() if row.tag == "tr"])
            elif child.tag == "tr":
                rows.append(list(child.elements()))
        rows = [[cell for cell in row if cell.tag in ("td", "th")] for row in rows]
        rows = [row for row in rows if row]
        columns = min(max(map(len, rows), default=0), _MAX_COLUMNS)
        lays_out = (
            columns < 2
            or node.attrs.get("role", "").lower() in ("none", "presentation")
            or any(cell.holds_table for row in rows for cell in row)
        )
        if lays_out:
            in_order = (cell for row in rows for cell in row)
            return [*caption, *(block for cell in in_order for block in self._block(cell, marks, within_content))]
        lines: list[str] = []
        for index, row in enumerate(rows):
            if self._full():
                break
            cells = [_cell(_tidy(self._children_inline(cell))) for cell in row]
            cells = cells[:columns] + [""] * (columns - len(cells))
            lines.append(f"| {' | '.join(cells)} |")
            self._written += len(lines[-1])
            if index == 0:
                lines.append(f"|{' --- |' * columns}")
        return [*caption, "\n".join(lines)] if lines else caption

    # -- inline ----------------------------------------------------------------------------------------------------

    def _children_inline(self, node: Node) -> str:
        parts = (
            _text(child) if isinstance(child, str) else self._inline(child)
            for child in node.children
            if isinstance(child, str) or not child.hidden
        )
        return "".join(parts)

    def _inline(self, node: Node) -> str:
        tag = node.tag
        if tag == "br":
            return "\n"
        if tag == "img":
            return _text(node.attrs.get("alt", ""))
        if tag in ("code", "kbd", "samp", "tt"):
            return self._code_span(node)
        if tag == "a":
            return self._link(node)
        inner = self._children_inline(node)
        return f" {inner} " if tag in BLOCKS else inner

    def _code_span(self, node: Node) -> str:
        code = _one_line(_plain(node))
        if not code:
            return ""
        fence = "`" * (max(map(len, re.findall("`+", code)), default=0) + 1)
        pad = " " if "`" in code else ""
        return f"{_CODE_EDGE}{fence}{pad}{code}{pad}{fence}{_CODE_EDGE}"

    def _target(self, node: Node) -> tuple[str | None, bool]:
        """The web address an ``a`` names, and whether it is only a wrapper: it names none, or the page itself."""
        href = node.attrs.get("href")
        url = None if href is None else web_address(href, self._base)
        return url, url is None or destination(url.partition("#")[0]) in self._itself

    def _link(self, node: Node) -> str:
        # A link holds no link: the inner one of two is its text.
        url, itself = (None, True) if self._linking else self._target(node)
        if url is None:
            return self._children_inline(node)
        # Where the text is the page's own address too, neither is written: a result never tells it back.
        if itself and page_form(_one_line(_plain(node))) in self._itself:
            return ""
        self._linking = True
        text = self._children_inline(node)
        self._linking = False
        if itself:
            return text
        text = _tidy(text).replace("\n", " ")
        return f"{_LINK_MARK}[{text}]({destination(url)})" if text else ""

    def links(self, root: Node) -> tuple[Link, ...]:
        """Every web address the page links to, once, navigation included: what a reader could follow from here.

        One walk of the page: while it is inside a link, what it passes is added to that link's text.
        """
        found: dict[str, _LinkText] = {}
        reading: list[_LinkText] = []  # of the links the walk is inside, those whose text has room
        waiting: list[Node | str | _LinkText] = [root]

        def say(piece: str) -> None:
            if reading and piece:
                for link in reading:
                    link.add(piece)
                reading[:] = [link for link in reading if link.room > 0]

        while waiting and (len(found) < MAX_LINKS or reading) and not self._clock.late():
            item = waiting.pop()
            if isinstance(item, str):
                say(item)
            elif isinstance(item, _LinkText):  # the end of that link
                if item in reading:
                    reading.remove(item)
            elif not item.hidden:
                if item.tag == "a" and "href" in item.attrs and len(found) < MAX_LINKS:
                    url = web_address(item.attrs["href"], self._base)
                    if url is not None and (url := url.partition("#")[0]) not in found:
                        found[url] = _LinkText()
                        reading.append(found[url])
                        waiting.append(found[url])
                if item.tag == "img":
                    say(item.attrs.get("alt", ""))
                elif item.tag == "br" or item.tag in BLOCKS:
                    say(" ")
                waiting.extend(reversed(item.children))
        return tuple(Link(url, one_line("".join(link.parts), _MAX_LINK_TEXT)) for url, link in found.items())
