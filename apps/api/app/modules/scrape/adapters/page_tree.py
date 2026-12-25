"""A page's HTML as a tree whose depth and size are bounded (SCR-02): the half of the converter that reads.

One pass of the standard library's parser builds the tree, and one pass back over it notes for every element what the
writer (``markdown.py``) asks about it, so that the work grows with the size of the page and no faster, however it is
nested. No function walks an element's content from inside a walk. The read's deadline holds here too.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from html.parser import HTMLParser
from time import monotonic

from app.kernel.text import visible

MAX_NODES = 100_000  # elements and runs of text
MAX_DEPTH = 100
# The parser is given the page in pieces, so that what it holds back as unfinished can be seen: a tag that does not
# end within this many characters is not one a site wrote, and reading it whole takes hundreds of megabytes.
_PIECE = 65_536
_MAX_UNFINISHED = 500_000
_MEASURES_PER_LOOK = 4_096  # elements measured between two looks at the clock


def names(line: str) -> frozenset[str]:
    return frozenset(line.split())


_VOID = names("area base br col embed hr img input keygen link meta param source track wbr")
# Never text: not built at all, so that a large drawing or script uses none of the node budget.
_OPAQUE = names("iframe math noscript script select style svg template textarea")
# Built, and left out: what a browser shows only as a control, or not at all.
_UNREAD = names("audio button canvas datalist head object video")
HEADINGS = names("h1 h2 h3 h4 h5 h6")
LISTS = names("menu ol ul")
BLOCKS = HEADINGS | names(
    "address article aside blockquote body caption center dd details dialog dir div dl dt fieldset figcaption figure "
    "footer form header hgroup hr html li main menu nav ol p pre section summary table tbody td tfoot th thead tr ul"
)
_AROUND_PARAGRAPH = BLOCKS - {"p"}
# The start of one of these ends a paragraph that is still open.
_ENDS_PARAGRAPH = HEADINGS | names(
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
_KEPT_ATTRIBUTES = names(
    "alt aria-hidden charset class content hidden href lang name open property role start style type"
)
_DATA_SCRIPTS = frozenset({"application/json", "application/ld+json", "speculationrules"})
SPACE = re.compile(r"[ \t\n\r\f\v]+")
# The identifier React gives a part of a page that came late, sent hidden until its script moves it into place.
_STREAMED = re.compile(r"S:[0-9a-f]{1,8}")


class Node:
    __slots__ = (
        "attrs",
        "children",
        "hidden",
        "holds_block",
        "holds_content",
        "holds_item",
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
        self.children: list[Node | str] = []
        # What ``_measure`` notes about the content that can be seen.
        self.size = 0  # characters of text, spaces not counted
        self.linked = 0  # of those, the ones in a link
        self.weight = 0  # of the others, those in paragraphs and code: where the text of a page is dense
        # What it holds, at any depth: a block, a "main" or "article", a table, an item of the list around it.
        self.holds_block = self.holds_content = self.holds_table = self.holds_item = False

    def elements(self) -> Iterator[Node]:
        """The element children that can be seen."""
        return (child for child in self.children if isinstance(child, Node) and not child.hidden)


def _is_hidden(tag: str, attrs: dict[str, str]) -> bool:
    if "hidden" in attrs or attrs.get("aria-hidden", "").strip().lower() == "true":
        return True
    if tag == "dialog" and "open" not in attrs:
        return True
    style = SPACE.sub("", attrs.get("style", "")).lower()
    return "display:none" in style or "visibility:hidden" in style


class Clock:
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


class Tree(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("#root", {}, hidden=False)
        self.metadata: list[Node] = []  # meta, base, title and html, wherever they stand
        self.streamed: list[Node] = []  # the blocks React sent late, in the order of the page
        self.has_script = False
        self.truncated = False
        self._stack = [self.root]
        self._has_body = False
        self._nodes = 0
        self._beyond: dict[str, int] = {}  # elements past the depth limit that are open, by tag
        self._opaque: str | None = None  # the element whose content is being passed over
        self._opaque_depth = 0

    def feed(self, data: str) -> None:
        """Parse as far as the data goes, at once. Some patch releases of ``html.parser`` hold data back and parse it
        later, and then where a page is cut for an unfinished tag would depend on which of them runs."""
        self.rawdata += data
        self.goahead(False)

    def read(self, html: str, clock: Clock) -> None:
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

    def _count(self) -> None:
        """Every node that is kept is one of the budget, wherever it is kept."""
        self._nodes += 1
        if self._nodes > MAX_NODES:
            raise _FullError

    def _add(self, child: Node | str) -> None:
        self._count()
        self._stack[-1].children.append(child)

    def _end(self, tags: frozenset[str] | set[str], boundaries: frozenset[str]) -> None:
        for index in range(len(self._stack) - 1, 0, -1):
            tag = self._stack[index].tag
            if tag in tags:
                del self._stack[index:]
                return
            if tag in boundaries:
                return

    def _enter_body(self) -> bool:
        """As in a browser, a page has one body: the first ``<body>`` ends a head that was never closed, unless
        something hidden is open in it, and a later one opens nothing, so that what is hidden stays hidden."""
        if self._has_body:
            return False
        self._has_body = True
        for index, node in enumerate(self._stack):
            if node.tag == "head":
                if not any(inner.hidden for inner in self._stack[index + 1 :]):
                    del self._stack[index:]
                break
        return True

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        given: dict[str, str | None] = {}
        for name, value in attrs:
            given.setdefault(name, value)  # of a repeated attribute the first counts, as in a browser
        if tag == "script" and (given.get("type") or "").strip().lower() not in _DATA_SCRIPTS:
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
        kept = {name: visible(value or "") for name, value in given.items() if name in _KEPT_ATTRIBUTES}
        if tag == "body" and not self._enter_body():
            return
        if tag in _ENDS_PARAGRAPH:
            self._end({"p"}, _AROUND_PARAGRAPH)
        if tag in _IMPLIED_END:
            self._end(*_IMPLIED_END[tag])
        streamed = tag == "div" and "hidden" in kept and _STREAMED.fullmatch(given.get("id") or "") is not None
        if streamed:
            del kept["hidden"]  # a browser shows it: only that is undone, not what else would hide it
        node = Node(tag, kept, _is_hidden(tag, kept) or tag in _UNREAD)
        says_about_the_page = tag in ("meta", "base", "title", "html")
        if says_about_the_page:
            self.metadata.append(node)
        if tag in _VOID:
            self._add(node)
            return
        if len(self._stack) > MAX_DEPTH:
            if says_about_the_page:
                self._count()  # too deep to be built, and kept all the same
            if node.hidden:
                self._opaque, self._opaque_depth = tag, 1  # too deep to be built: still not to be read
            else:
                self._beyond[tag] = self._beyond.get(tag, 0) + 1
            return
        self._add(node)
        if streamed:
            self.streamed.append(node)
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
        if tag in ("body", "html"):
            return  # what follows the end of the page is still of its body, as in a browser
        for index in range(len(self._stack) - 1, 0, -1):
            if self._stack[index].tag == tag:
                del self._stack[index:]
                return

    def handle_data(self, data: str) -> None:
        if self._opaque is None and (cleaned := visible(data)):
            self._add(cleaned)


def walk(root: Node) -> Iterator[Node]:
    """Every element that can be seen, in the order of the page."""
    waiting = [root]
    while waiting:
        node = waiting.pop()
        yield node
        waiting.extend(reversed(list(node.elements())))


def _length(text: str) -> int:
    return len("".join(text.split()))


def measure(root: Node, clock: Clock) -> None:
    """Note for every element what the writer asks about it, from what its children noted: from the leaves up."""
    # In the order of the page a child comes after its parent, so backwards every child is measured first.
    for count, node in enumerate(reversed(list(walk(root)))):
        if count % _MEASURES_PER_LOOK == 0 and clock.late():
            return
        for child in node.children:
            if isinstance(child, str):
                node.size += _length(child)
            elif not child.hidden:
                node.size += child.size
                node.linked += child.linked
                node.weight += child.weight
                node.holds_block |= child.holds_block or child.tag in BLOCKS
                node.holds_table |= child.holds_table or child.tag == "table"
                # The items of a list in it are that list's own.
                node.holds_item |= child.tag == "li" or (child.holds_item and child.tag not in LISTS)
                node.holds_content |= child.holds_content or child.tag in ("main", "article")
        if node.tag == "img":
            node.size = _length(node.attrs.get("alt", ""))
        elif node.tag == "a":
            node.linked = node.size
        elif node.tag in ("p", "pre"):
            node.weight = max(node.size - node.linked, 0)
