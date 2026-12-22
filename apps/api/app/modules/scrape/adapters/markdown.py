"""HTML to Markdown (SCR-04): the main text of a page, with its headings, lists, tables, code, quotes and links.

One pass of the standard library's parser builds a tree whose depth and size are bounded, so that no page can make
the work grow faster than its size (SCR-02). Everything here is text from outside: what is returned holds no HTML of
the page's, and no link but those the page's own elements made, each to ``http`` or ``https`` (SCR-07).
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import quote, urldefrag, urljoin, urlsplit, urlunsplit

from app.kernel.text import one_line, visible
from app.modules.scrape.domain import MAX_LINKS, MAX_MARKDOWN, Link

MAX_NODES = 100_000  # elements and runs of text
MAX_DEPTH = 100
MAX_MARKS = 6  # levels of quote and list marks written: every level repeats its mark on every line
_MAX_COLUMNS = 50
# The parser is given the page in pieces, so that what it holds back as unfinished can be seen: a tag that does not
# end within this many characters is not one a site wrote, and reading it whole takes hundreds of megabytes.
_PIECE = 65_536
_MAX_UNFINISHED = 500_000
# A page that holds scripts and fewer characters of text than this draws itself: "Loading…" is not the text.
_ALMOST_NO_TEXT = 25
_MAX_TITLE, _MAX_DESCRIPTION, _MAX_LINK_TEXT, _MAX_URL = 300, 1_000, 300, 2_048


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
# What at the start of a line would make Markdown read the page's words as a heading, a list, a rule or a fence.
_LINE_START = re.compile(r"(?m)^(?=#{1,6}(?: |$)|>|[-+*](?: |$)|=+ *$|-{3}|={3}|`{3}|~{3}|\|)")
_NUMBERED = re.compile(r"(?m)^(\d{1,9})([.)])(?= |$)")
# Marks where a link begins, so that a "!" of the page's text before it cannot turn it into an image. ``visible``
# takes control characters out of all of the page's text, so the page cannot write this mark itself.
_LINK_MARK = "\x00"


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
    return cleaned[:MAX_MARKDOWN], len(cleaned) > MAX_MARKDOWN


class _Node:
    __slots__ = ("attrs", "children", "hidden", "tag")

    def __init__(self, tag: str, attrs: dict[str, str], hidden: bool) -> None:
        self.tag = tag
        self.attrs = attrs
        self.hidden = hidden
        self.children: list[_Node | str] = []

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

    def read(self, html: str) -> None:
        html = html.replace("\r\n", "\n").replace("\r", "\n")
        try:
            for start in range(0, len(html), _PIECE):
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
            self._end({"p"}, _BLOCKS - {"p"})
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


def read_html(html: str, url: str) -> Document:
    """The page at ``url``, read."""
    tree = _Tree()
    tree.read(html)
    meta = _metadata(tree)
    writer = _Writer(_base(tree, url))
    body = next((node for node in _walk(tree.root) if node.tag == "body"), tree.root)
    text = _plain(body)
    links = writer.links(tree.root)
    needs_javascript = tree.has_script and len(_SPACE.sub("", text)) < _ALMOST_NO_TEXT
    # Once more over the whole text: what hides in two pieces of it shows nothing wrong in either (app.kernel.text).
    markdown = "" if needs_javascript else visible(writer.page(body))
    truncated = tree.truncated or len(markdown) > MAX_MARKDOWN
    return Document(*meta, markdown[:MAX_MARKDOWN], links, truncated, needs_javascript)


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
            resolved = http_link(url, node.attrs["href"])
            return resolved or url
    return url


def http_link(base: str, href: str) -> str | None:
    """``href`` as an absolute ``http(s)`` address without a password, or nothing."""
    href = href.strip(" \t\n\r\f").replace("\t", "").replace("\n", "").replace("\r", "")
    if not href or any(character < " " for character in href):
        return None
    try:
        parts = urlsplit(urljoin(base, href))
        parts.port  # noqa: B018 -- raises on a port that is not a number
        host = parts.netloc if parts.netloc.isascii() else parts.netloc.encode("idna").decode("ascii")
    except ValueError:  # UnicodeError is one
        return None
    if parts.scheme not in ("http", "https") or not host or "@" in host or any(c in host for c in ' ()<>"\\'):
        return None
    resolved = urlunsplit(
        (
            parts.scheme,
            host,
            quote(parts.path, safe="!$%&'*+,-./:;=@_~"),
            quote(parts.query, safe="!$%&'*+,-./:;=?@_~"),
            quote(parts.fragment, safe="!$%&'*+,-./:;=?@_~#"),
        )
    )
    return resolved if len(resolved) <= _MAX_URL else None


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


def _one_line(text: str) -> str:
    return _SPACE.sub(" ", text).strip(" ")


def _text(text: str) -> str:
    """A run of the page's text as Markdown: no link, image or HTML can be written by it (SCR-07)."""
    escaped = text.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]").replace("<", "\\<")
    return _SPACE.sub(" ", escaped)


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


class _Writer:
    def __init__(self, base: str) -> None:
        self._base = base
        self._written = 0
        self._block_within: dict[int, bool] = {}
        self._form_limit = 0

    # -- which part of the page ------------------------------------------------------------------------------------

    def page(self, body: _Node) -> str:
        """The main content of the page: its ``main``, else its one ``article``, else its densest block."""
        weights = _weights(body)
        self._form_limit = len(_plain(body)) // 2
        root = self._main(body, weights)
        blocks = self._block(root, 0, within_content=root is not body)
        headings = [node for node in _walk(body) if node.tag == "h1"]
        if root is not body and len(headings) == 1 and all(node is not headings[0] for node in _walk(root)):
            blocks = self._block(headings[0], 0, within_content=True) + blocks
        written = "\n\n".join(blocks)
        return written.replace(f"!{_LINK_MARK}", f"\\!{_LINK_MARK}").replace(_LINK_MARK, "")

    def _main(self, body: _Node, weights: dict[int, int]) -> _Node:
        content = [node for node in _walk(body) if node is not body]
        for node in content:
            if (node.tag == "main" or node.attrs.get("role", "").lower() == "main") and _plain(node).strip():
                return node
        articles = [node for node in content if node.tag == "article"]
        if len(articles) == 1 and _plain(articles[0]).strip():
            return articles[0]
        if weights[id(body)] < 200:
            return body
        node = body
        while True:
            best = max(node.elements(), key=lambda child: weights[id(child)], default=None)
            if best is None or best.tag in ("p", "pre", "ul", "ol", "table", "blockquote"):
                return node
            if weights[id(best)] < 0.7 * weights[id(node)]:
                return node
            node = best

    # -- blocks ----------------------------------------------------------------------------------------------------

    def _skips(self, node: _Node, within_content: bool) -> bool:
        if node.hidden or _is_chrome(node, within_content):
            return True
        if node.tag != "form":
            return False
        # A search box or a sign-up form is not text; a form around the whole page is only a wrapper.
        return len(_plain(node)) <= self._form_limit and not any(
            inner.tag in ("main", "article") for inner in _walk(node)
        )

    def _holds_block(self, node: _Node) -> bool:
        known = self._block_within.get(id(node))
        if known is None:
            known = any(child.tag in _BLOCKS or self._holds_block(child) for child in node.elements())
            self._block_within[id(node)] = known
        return known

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
            if self._written > MAX_MARKDOWN:
                break  # what follows would be cut away
            if isinstance(child, str):
                line.append(_text(child))
            elif self._skips(child, within_content):
                continue
            elif child.tag in _BLOCKS:
                end_line()
                written.extend(self._block(child, marks, within_content))
            elif child.tag != "a" and self._holds_block(child):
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
        number = min(int(start), 1_000_000) if start.isdigit() else 1
        items: list[str] = []
        for child in node.children:
            if self._written > MAX_MARKDOWN:
                break
            if isinstance(child, str):
                if text := _paragraph(_text(child)):
                    items.append(text)
                continue
            if self._skips(child, within_content):
                continue
            is_list = child.tag in ("ul", "ol", "menu")  # a list directly in a list: indented, without a mark
            blocks = self._block(child, marks + 1, within_content) if child.tag in _BLOCKS else [self._inline(child)]
            inner = "\n".join(block for block in blocks if block)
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
            or any(inner.tag == "table" for row in rows for cell in row for inner in _walk(cell))
        )
        if lays_out:
            cells = (cell for row in rows for cell in row)
            return [*caption, *(block for cell in cells for block in self._block(cell, marks, within_content))]
        lines: list[str] = []
        for index, row in enumerate(rows):
            if self._written > MAX_MARKDOWN:
                break
            cells = [_tidy(self._children_inline(cell)).replace("\n", " ").replace("|", "\\|") for cell in row]
            cells = cells[:columns] + [""] * (columns - len(cells))
            lines.append(f"| {' | '.join(cells)} |")
            self._written += len(lines[-1])
            if index == 0:
                lines.append(f"|{' --- |' * columns}")
        return [*caption, "\n".join(lines)]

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
        return f"{fence}{pad}{code}{pad}{fence}"

    def _link(self, node: _Node) -> str:
        text = _tidy(self._children_inline(node)).replace("\n", " ").replace(_LINK_MARK, "")
        if not text:
            return ""
        url = http_link(self._base, node.attrs["href"]) if "href" in node.attrs else None
        return text if url is None else f"{_LINK_MARK}[{text}]({url})"

    def links(self, root: _Node) -> tuple[Link, ...]:
        """Every web address the page links to, once, navigation included: what a reader could follow from here."""
        found: dict[str, str] = {}
        for node in _walk(root):
            if len(found) >= MAX_LINKS:
                break
            if node.tag == "a" and "href" in node.attrs and (url := http_link(self._base, node.attrs["href"])):
                url = urldefrag(url).url
                if url not in found:
                    found[url] = one_line(_plain(node), _MAX_LINK_TEXT)
        return tuple(Link(url, text) for url, text in found.items())


def _weights(body: _Node) -> dict[int, int]:
    """For each element, how much text its paragraphs hold outside links: where the content of a page is dense."""
    weights: dict[int, int] = {}
    order = list(_walk(body))
    for node in reversed(order):  # children come after their parent, so they are weighed first
        if node.tag in ("p", "pre"):
            linked = sum(len(_plain(inner)) for inner in _walk(node) if inner.tag == "a")
            weights[id(node)] = max(len(_plain(node).strip()) - linked, 0)
        else:
            weights[id(node)] = sum(weights[id(child)] for child in node.elements())
    return weights
