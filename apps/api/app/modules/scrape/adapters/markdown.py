"""HTML to Markdown (SCR-04): the main text of a page, with its headings, lists, tables, code, quotes and links.

One pass of the standard library's parser builds a tree whose depth and size are bounded, and one pass back over it
notes for every element what the writer asks about it, so that the work grows with the size of the page and no faster,
however it is nested (SCR-02). No function walks an element's content from inside a walk. The read's deadline holds
here too.

Everything here is text from outside. What is written holds no HTML of the page's, no image, and no link but those the
page's own elements made, each to ``http`` or ``https`` (SCR-07): the text is escaped, code is fenced so that nothing
in it can end the fence, and marks that would read otherwise when they meet are kept apart.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from html.parser import HTMLParser
from time import monotonic

from app.kernel.text import one_line, visible
from app.kernel.web_address import web_address
from app.modules.scrape.domain import MAX_LINKS, MAX_MARKDOWN, Link, cut_markdown

MAX_NODES = 100_000  # elements and runs of text
MAX_DEPTH = 100
MAX_MARKS = 6  # levels of quote and list marks written: every level repeats its mark on every line
_MAX_COLUMNS = 50
# The parser is given the page in pieces, so that what it holds back as unfinished can be seen: a tag that does not
# end within this many characters is not one a site wrote, and reading it whole takes hundreds of megabytes.
_PIECE = 65_536
_MAX_UNFINISHED = 500_000
_MEASURES_PER_LOOK = 4_096  # elements measured between two looks at the clock
# Both count the characters that are not spaces. A page that holds scripts and less text than the first draws itself:
# "Loading…" is not the text. Below the second, no block within the body is looked for as the page's content.
_ALMOST_NO_TEXT = 25
_DENSE_TEXT = 160
_MAX_TITLE, _MAX_DESCRIPTION, _MAX_LINK_TEXT = 300, 1_000, 300
_LINK_TEXT_READ = 4 * _MAX_LINK_TEXT  # characters of a link's content looked at, its spaces included


def _names(line: str) -> frozenset[str]:
    return frozenset(line.split())


_VOID = _names("area base br col embed hr img input keygen link meta param source track wbr")
# Never text: not built at all, so that a large drawing or script uses none of the node budget.
_OPAQUE = _names("iframe math noscript script select style svg template textarea")
# Built, and left out: what a browser shows only as a control, or not at all.
_UNREAD = _names("audio button canvas datalist head object video")
# Around the text of a page rather than of it. Their links are still listed.
_CHROME_ROLES = _names("banner complementary contentinfo menu menubar navigation search")
_HEADINGS = _names("h1 h2 h3 h4 h5 h6")
_BLOCKS = _HEADINGS | _names(
    "address article aside blockquote body caption center dd details dialog dir div dl dt fieldset figcaption figure "
    "footer form header hgroup hr html li main menu nav ol p pre section summary table tbody td tfoot th thead tr ul"
)
_AROUND_PARAGRAPH = _BLOCKS - {"p"}
# The start of one of these ends a paragraph that is still open.
_ENDS_PARAGRAPH = _HEADINGS | _names(
    "address article aside blockquote details div dl fieldset figcaption figure footer form header hr main menu nav "
    "ol p pre section table ul"
)
# A start tag ends an open element of the first set, unless one of the second comes first on the way up.
_IMPLIED_END: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "li": (frozenset({"li"}), frozenset({"ul", "ol", "menu"})),
    "dt": (frozenset({"dt", "dd"}), frozenset({"dl"})),
    "dd": (frozenset({"dt", "dd"}), frozenset({"dl"})),
    "tr": (frozenset({"tr"}), frozenset({"table", "thead", "tbody", "tfoot"})),
    "td": (frozenset({"td", "th"}), frozenset({"tr", "table"})),
    "th": (frozenset({"td", "th"}), frozenset({"tr", "table"})),
    "tbody": (frozenset({"thead", "tbody"}), frozenset({"table"})),
    "tfoot": (frozenset({"thead", "tbody"}), frozenset({"table"})),
}
_KEPT_ATTRIBUTES = _names(
    "alt aria-hidden charset class content hidden href lang name open property role start style type"
)
_DATA_SCRIPTS = frozenset({"application/json", "application/ld+json", "speculationrules"})
_SPACE = re.compile(r"[ \t\n\r\f\v]+")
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


@dataclass(frozen=True, slots=True)
class Document:
    title: str
    description: str
    language: str
    markdown: str
    links: tuple[Link, ...]
    truncated: bool
    needs_javascript: bool


def plain_text(text: str) -> tuple[str, bool]:
    """A text file as it is, but for what hides or reorders text; and whether it was cut."""
    cleaned = visible(text).strip("\n")
    return cut_markdown(cleaned, MAX_MARKDOWN), len(cleaned) > MAX_MARKDOWN


class _Node:
    __slots__ = (
        "attrs",
        "children",
        "hidden",
        "holds_block",
        "holds_content",
        "holds_table",
        "linked",
        "size",
        "tag",
        "weight",
    )

    def __init__(self, tag: str, attrs: dict[str, str], hidden: bool) -> None:
        self.tag = tag
        self.attrs = attrs
        self.hidden = hidden
        self.children: list[_Node | str] = []
        # What ``_measure`` notes about the content that can be seen.
        self.size = 0  # characters of text, spaces not counted
        self.linked = 0  # of those, the ones in a link
        self.weight = 0  # of the others, those in paragraphs and code: where the text of a page is dense
        self.holds_block = self.holds_content = self.holds_table = False  # content: a "main" or an "article"

    def elements(self) -> Iterator[_Node]:
        """The element children that can be seen."""
        return (child for child in self.children if isinstance(child, _Node) and not child.hidden)


def _is_hidden(tag: str, attrs: dict[str, str]) -> bool:
    if "hidden" in attrs or attrs.get("aria-hidden", "").strip().lower() == "true":
        return True
    if tag == "dialog" and "open" not in attrs:
        return True
    style = _SPACE.sub("", attrs.get("style", "")).lower()
    return "display:none" in style or "visibility:hidden" in style


class _Clock:
    """Whether the read's deadline (``time.monotonic``) has passed. Once it has, it stays passed."""

    def __init__(self, deadline: float | None) -> None:
        self._deadline = deadline
        self._passed = False

    def late(self) -> bool:
        if not self._passed and self._deadline is not None:
            self._passed = monotonic() >= self._deadline
        return self._passed


class _FullError(Exception):
    """The tree has as many nodes as it may."""


class _Tree(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("#root", {}, hidden=False)
        self.metadata: list[_Node] = []  # meta, base, title and html, wherever they stand
        self.has_script = False
        self.truncated = False
        self._stack = [self.root]
        self._nodes = 0
        self._beyond: dict[str, int] = {}  # elements past the depth limit that are open, by tag
        self._opaque: str | None = None  # the element whose content is being passed over
        self._opaque_depth = 0

    def read(self, html: str, clock: _Clock) -> None:
        html = html.replace("\r\n", "\n").replace("\r", "\n")
        try:
            for start in range(0, len(html), _PIECE):
                if clock.late():
                    self.truncated = True
                    return
                self.feed(html[start : start + _PIECE])
                # The content of a script or a style is held back whole until it ends, which costs nothing.
                if self.cdata_elem is None and len(self.rawdata) > _MAX_UNFINISHED:
                    raise _FullError
            self.close()
        except _FullError:
            self.truncated = True
        except (AssertionError, ValueError):  # what the parser raises on some broken declarations
            self.truncated = True

    def _add(self, child: _Node | str) -> None:
        self._nodes += 1
        if self._nodes > MAX_NODES:
            raise _FullError
        self._stack[-1].children.append(child)

    def _end(self, tags: frozenset[str] | set[str], boundaries: frozenset[str]) -> None:
        for index in range(len(self._stack) - 1, 0, -1):
            tag = self._stack[index].tag
            if tag in tags:
                del self._stack[index:]
                return
            if tag in boundaries:
                return

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "script" and (dict(attrs).get("type") or "").strip().lower() not in _DATA_SCRIPTS:
            self.has_script = True
        if self._opaque is not None:
            # A drawing ends where the page's own blocks begin again, as in a browser.
            if self._opaque in ("svg", "math") and tag in _ENDS_PARAGRAPH:
                self._opaque = None
            else:
                self._opaque_depth += tag == self._opaque
                return
        if tag in _OPAQUE:
            self._opaque, self._opaque_depth = tag, 1
            return
        kept = {name: visible(value or "") for name, value in attrs if name in _KEPT_ATTRIBUTES}
        if tag == "body":
            del self._stack[1:]
        if tag in _ENDS_PARAGRAPH:
            self._end({"p"}, _AROUND_PARAGRAPH)
        if tag in _IMPLIED_END:
            self._end(*_IMPLIED_END[tag])
        node = _Node(tag, kept, _is_hidden(tag, kept) or tag in _UNREAD)
        if tag in ("meta", "base", "title", "html"):
            self.metadata.append(node)
        if tag in _VOID:
            self._add(node)
            return
        if len(self._stack) > MAX_DEPTH:
            if node.hidden:
                self._opaque, self._opaque_depth = tag, 1  # too deep to be built: still not to be read
            else:
                self._beyond[tag] = self._beyond.get(tag, 0) + 1
            return
        self._add(node)
        self._stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        if self._opaque is not None:
            if tag == self._opaque:
                self._opaque_depth -= 1
                if self._opaque_depth == 0:
                    self._opaque = None
            return
        if self._beyond.get(tag):
            self._beyond[tag] -= 1
            return
        for index in range(len(self._stack) - 1, 0, -1):
            if self._stack[index].tag == tag:
                del self._stack[index:]
                return

    def handle_data(self, data: str) -> None:
        if self._opaque is None and (cleaned := visible(data)):
            self._add(cleaned)


def read_html(html: str, url: str, *, deadline: float | None = None) -> Document:
    """The page at ``url``, read. Past ``deadline`` (``time.monotonic``), what was written by then, as a cut page."""
    clock = _Clock(deadline)
    tree = _Tree()
    tree.read(html, clock)
    meta = _metadata(tree)
    _measure(tree.root, clock)
    if clock.late():
        return Document(*meta, "", (), truncated=True, needs_javascript=False)
    writer = _Writer(_base(tree, url), clock)
    body = next((node for node in _walk(tree.root) if node.tag == "body"), tree.root)
    needs_javascript = tree.has_script and body.size < _ALMOST_NO_TEXT
    # Once more over the whole text: what hides in two pieces of it shows nothing wrong in either (app.kernel.text).
    markdown = "" if needs_javascript else visible(writer.page(body))
    links = writer.links(tree.root)
    truncated = tree.truncated or writer.cut or len(markdown) > MAX_MARKDOWN
    return Document(*meta, cut_markdown(markdown, MAX_MARKDOWN), links, truncated, needs_javascript)


def _metadata(tree: _Tree) -> tuple[str, str, str]:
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


def _base(tree: _Tree, url: str) -> str:
    for node in tree.metadata:
        if node.tag == "base" and "href" in node.attrs:
            return web_address(node.attrs["href"], url) or url
    return url


def _walk(root: _Node) -> Iterator[_Node]:
    """Every element that can be seen, in the order of the page."""
    waiting = [root]
    while waiting:
        node = waiting.pop()
        yield node
        waiting.extend(reversed(list(node.elements())))


def _plain(node: _Node) -> str:
    """The text that can be seen in an element, images by their alternative text."""
    parts: list[str] = []
    waiting: list[_Node | str] = [node]
    while waiting:
        item = waiting.pop()
        if isinstance(item, str):
            parts.append(item)
        elif not item.hidden:
            if item.tag == "img":
                parts.append(item.attrs.get("alt", ""))
            elif item.tag == "br" or item.tag in _BLOCKS:
                parts.append(" ")
            waiting.extend(reversed(item.children))
    return "".join(parts)


def _length(text: str) -> int:
    return len("".join(text.split()))


def _measure(root: _Node, clock: _Clock) -> None:
    """Note for every element what the writer asks about it, from what its children noted: from the leaves up."""
    # In the order of the page a child comes after its parent, so backwards every child is measured first.
    for count, node in enumerate(reversed(list(_walk(root)))):
        if count % _MEASURES_PER_LOOK == 0 and clock.late():
            return
        for child in node.children:
            if isinstance(child, str):
                node.size += _length(child)
            elif not child.hidden:
                node.size += child.size
                node.linked += child.linked
                node.weight += child.weight
                node.holds_block |= child.holds_block or child.tag in _BLOCKS
                node.holds_table |= child.holds_table or child.tag == "table"
                node.holds_content |= child.holds_content or child.tag in ("main", "article")
        if node.tag == "img":
            node.size = _length(node.attrs.get("alt", ""))
        elif node.tag == "a":
            node.linked = node.size
        elif node.tag in ("p", "pre"):
            node.weight = max(node.size - node.linked, 0)


def _one_line(text: str) -> str:
    return _SPACE.sub(" ", text).strip(" ")


def _text(text: str) -> str:
    """A run of the page's text as Markdown: no link, image, HTML, code or cell is written by it (SCR-07)."""
    return _SPACE.sub(" ", text.translate(_MARKUP))


def _cell(inline: str) -> str:
    """What stands in one cell of a table, so that the table is not parted within it."""
    return _PIPE.sub(lambda found: found[1] + ("|" if len(found[1]) % 2 else "\\|"), inline.replace("\n", " "))


def _destination(url: str) -> str:
    """A web address as the destination of a link, where a parenthesis could end it."""
    return url.replace("(", "%28").replace(")", "%29")


def _joined(blocks: list[str]) -> str:
    """The blocks of one list item, one under the other. A table gets an empty line after it, so that it does not take
    the next line for one of its rows."""
    parts: list[str] = []
    for block in filter(None, blocks):
        if parts:
            parts.append("\n\n" if parts[-1].rsplit("\n", 1)[-1].lstrip().startswith("|") else "\n")
        parts.append(block)
    return "".join(parts)


def _tidy(inline: str) -> str:
    """Lines as a browser would show them: spaces collapsed, none at the ends."""
    lines = (re.sub(" {2,}", " ", line).strip(" ") for line in inline.split("\n"))
    return "\n".join(lines).strip("\n")


def _paragraph(inline: str) -> str:
    return _NUMBERED.sub(r"\1\\\2", _LINE_START.sub(r"\\", _tidy(inline)))


def _is_chrome(node: _Node, within_content: bool) -> bool:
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
    def __init__(self, base: str, clock: _Clock) -> None:
        self._base = base
        self._clock = clock
        self._written = 0
        self._form_limit = 0
        self._linking = False
        self.cut = False  # something of the page was left unwritten

    def _full(self) -> bool:
        """Whether nothing more is to be written: it would be cut away, or the time is up."""
        if self._written > MAX_MARKDOWN or self._clock.late():
            self.cut = True
        return self.cut

    # -- which part of the page ------------------------------------------------------------------------------------

    def page(self, body: _Node) -> str:
        """The main content of the page: its ``main``, else its one ``article``, else its densest block."""
        self._form_limit = body.size // 2
        root = self._main(body)
        blocks = self._block(root, 0, within_content=root is not body)
        headings = [node for node in _walk(body) if node.tag == "h1"]
        if root is not body and len(headings) == 1 and all(node is not headings[0] for node in _walk(root)):
            blocks = self._block(headings[0], 0, within_content=True) + blocks
        written = "\n\n".join(blocks).replace(_CODE_EDGE * 2, " ").replace(_CODE_EDGE, "")
        return written.replace(f"!{_LINK_MARK}", f"\\!{_LINK_MARK}").replace(_LINK_MARK, "")

    def _main(self, body: _Node) -> _Node:
        content = [node for node in _walk(body) if node is not body]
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

    def _skips(self, node: _Node, within_content: bool) -> bool:
        if node.hidden or _is_chrome(node, within_content):
            return True
        # A search box or a sign-up form is not text; a form around the whole page is only a wrapper.
        return node.tag == "form" and node.size <= self._form_limit and not node.holds_content

    def _blocks(self, node: _Node, marks: int, within_content: bool) -> list[str]:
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
            elif child.tag in _BLOCKS:
                end_line()
                written.extend(self._block(child, marks, within_content))
            elif child.tag != "a" and child.holds_block:
                end_line()
                written.extend(self._blocks(child, marks, within_content))
            else:
                line.append(self._inline(child))
        end_line()
        return written

    def _block(self, node: _Node, marks: int, within_content: bool) -> list[str]:
        tag = node.tag
        if tag in _HEADINGS:
            heading = _tidy(self._children_inline(node)).replace("\n", " ")
            return [f"{'#' * int(tag[1])} {heading}"] if heading else []
        if tag in ("ul", "ol", "menu"):
            return self._list(node, marks, within_content)
        if tag == "blockquote":
            inner = "\n\n".join(self._blocks(node, marks + 1, within_content))
            if not inner or marks >= MAX_MARKS:
                return [inner] if inner else []
            return ["\n".join(f"> {line}" if line else ">" for line in inner.split("\n"))]
        if tag == "pre":
            return self._code_block(node)
        if tag == "hr":
            return ["---"]
        if tag == "table":
            return self._table(node, marks, within_content)
        return self._blocks(node, marks, within_content)

    def _list(self, node: _Node, marks: int, within_content: bool) -> list[str]:
        ordered = node.tag == "ol"
        start = node.attrs.get("start", "").strip()
        # The site writes it, and ``int`` refuses some of what ``isdigit`` accepts: a superscript, 5,000 digits.
        number = int(start) if len(start) <= 7 and start.isascii() and start.isdigit() else 1
        items: list[str] = []
        for child in node.children:
            if self._full():
                break
            if isinstance(child, str):
                if text := _paragraph(_text(child)):
                    items.append(text)
                continue
            if self._skips(child, within_content):
                continue
            is_list = child.tag in ("ul", "ol", "menu")  # a list directly in a list: indented, without a mark
            if child.tag in _BLOCKS:
                blocks = self._block(child, marks + 1, within_content)
            else:
                blocks = [_paragraph(self._inline(child))]
            inner = _joined(blocks)
            if not inner:
                continue
            mark = f"{number}. " if ordered else "- "
            number += not is_list
            if marks >= MAX_MARKS:
                items.append(inner)
                continue
            indent = " " * len(mark)
            lines = inner.split("\n")
            first = f"{indent}{lines[0]}" if is_list else f"{mark}{lines[0]}"
            items.append("\n".join([first, *(f"{indent}{line}" if line else "" for line in lines[1:])]))
        return ["\n".join(items)] if items else []

    def _code_block(self, node: _Node) -> list[str]:
        parts: list[str] = []
        waiting: list[_Node | str] = [node]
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
        # A fence longer than any run of backticks in the code, so that the code cannot end it.
        fence = "`" * max(3, max(map(len, re.findall("`+", code)), default=0) + 1)
        self._written += len(code)
        return [f"{fence}{language}\n{code}\n{fence}"]

    def _table(self, node: _Node, marks: int, within_content: bool) -> list[str]:
        rows: list[list[_Node]] = []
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

    def _children_inline(self, node: _Node) -> str:
        parts = (
            _text(child) if isinstance(child, str) else self._inline(child)
            for child in node.children
            if isinstance(child, str) or not child.hidden
        )
        return "".join(parts)

    def _inline(self, node: _Node) -> str:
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
        return f" {inner} " if tag in _BLOCKS else inner

    def _code_span(self, node: _Node) -> str:
        code = _one_line(_plain(node))
        if not code:
            return ""
        fence = "`" * (max(map(len, re.findall("`+", code)), default=0) + 1)
        pad = " " if "`" in code else ""
        return f"{_CODE_EDGE}{fence}{pad}{code}{pad}{fence}{_CODE_EDGE}"

    def _link(self, node: _Node) -> str:
        # A link holds no link: the inner one of two is its text.
        href = None if self._linking else node.attrs.get("href")
        url = None if href is None else web_address(href, self._base)
        if url is None:
            return self._children_inline(node)
        self._linking = True
        text = _tidy(self._children_inline(node)).replace("\n", " ")
        self._linking = False
        return f"{_LINK_MARK}[{text}]({_destination(url)})" if text else ""

    def links(self, root: _Node) -> tuple[Link, ...]:
        """Every web address the page links to, once, navigation included: what a reader could follow from here.

        One walk of the page: while it is inside a link, what it passes is added to that link's text.
        """
        found: dict[str, _LinkText] = {}
        reading: list[_LinkText] = []  # of the links the walk is inside, those whose text has room
        waiting: list[_Node | str | _LinkText] = [root]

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
                elif item.tag == "br" or item.tag in _BLOCKS:
                    say(" ")
                waiting.extend(reversed(item.children))
        return tuple(Link(url, one_line("".join(link.parts), _MAX_LINK_TEXT)) for url, link in found.items())
