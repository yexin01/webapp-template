"""EPUB (FILE-10): a ZIP of XHTML documents, read in the order the spine of its package file gives, each by the reader
HTML files have."""

from __future__ import annotations

import posixpath
import re
from typing import NamedTuple
from urllib.parse import unquote
from xml.etree.ElementTree import Element

from app.kernel.text import shows_something
from app.modules.files.adapters.extraction.common import (
    MAX_PAGES,
    MAX_ZIP_ENTRIES,
    Archive,
    Parts,
    UnreadableError,
    attribute,
    local,
    parse_xml,
)
from app.modules.files.adapters.extraction.text import decode_text, html_text
from app.modules.files.domain import FileCode

_CONTAINER = "META-INF/container.xml"
_ENCRYPTION = "META-INF/encryption.xml"
_DOCUMENT_TYPES = frozenset({"application/xhtml+xml", "text/html"})
# The two ways of obfuscating a font (EPUB 3.3 and Adobe's): they keep a font from being copied, and no text from being
# read. Anything else that encryption.xml names, unless it is a font, is encryption of the book.
_OBFUSCATION = frozenset({"http://www.idpf.org/2008/embedding", "http://ns.adobe.com/pdf/enc#RC"})
_FONT_NAMES = (".ttf", ".otf", ".ttc", ".woff", ".woff2", ".eot")
# The media types a manifest gives a font: font/…, application/font-…, application/x-font-… and Microsoft's two.
_MAX_FALLBACKS = 32  # a chain of items that stand in for one another; books have one or two
_MAX_PACKAGE_NAME = 1_000  # characters: every address of the manifest is resolved beside the package, and kept
_FONT_TYPES = re.compile(r"font/|application/(?:x-)?font|application/vnd\.ms-(?:opentype|fontobject)")


class _Item(NamedTuple):
    path: str | None  # its name in the archive; None for an address that leads out of the book
    media_type: str
    fallback: str  # the id of the item that stands in for it


def read_epub(archive: Archive, parts: Parts) -> None:
    """A part for each document of the spine that has words, labelled by its first heading, else by its number."""
    encrypted = _encrypted(archive)
    package = _package_name(archive)
    if any(path in (_CONTAINER, package) for _, path in encrypted):
        raise UnreadableError(FileCode.ENCRYPTED)
    root = parse_xml(archive.chunks(package))
    items = _items(root, posixpath.dirname(package))
    documents = _documents(root, items, archive)
    fonts = {item.path for item in items.values() if _FONT_TYPES.match(item.media_type)}
    for algorithm, path in encrypted:
        font = path is not None and (path in fonts or path.lower().endswith(_FONT_NAMES))
        if path in documents or not (font or algorithm in _OBFUSCATION):
            raise UnreadableError(FileCode.ENCRYPTED)
    number = 0
    for path in documents:
        text, heading = html_text(_document_text(archive, path), title=False, xhtml=True)
        if shows_something(text):
            number += 1
            parts.add(heading or f"Chapter {number}", text)


def _resolve(folder: str, address: str) -> str | None:
    """The name in the archive of what the relative address names from ``folder``; None for one that leads elsewhere."""
    path = unquote(address.partition("#")[0])
    if not path or path.startswith("/") or ":" in path.partition("/")[0]:
        return None
    resolved = posixpath.normpath(posixpath.join(folder, path))
    return None if resolved == ".." or resolved.startswith("../") else resolved


def _encrypted(archive: Archive) -> list[tuple[str, str | None]]:
    """(algorithm, name in the archive) of everything that ``META-INF/encryption.xml`` says is encrypted."""
    if _ENCRYPTION not in archive.names:
        return []
    found: list[tuple[str, str | None]] = []
    for data in parse_xml(archive.chunks(_ENCRYPTION)).iter():
        if local(data.tag) != "EncryptedData":
            continue
        algorithm, path = "", None
        for child in data:  # its own children only: what is nested deeper is looked at once, by its own turn
            if local(child.tag) == "EncryptionMethod":
                algorithm = attribute(child, "Algorithm") or ""
            elif local(child.tag) == "CipherData":
                for reference in (e for e in child if local(e.tag) == "CipherReference"):
                    path = _resolve("", attribute(reference, "URI") or "")
        found.append((algorithm, path))
    return found


def _package_name(archive: Archive) -> str:
    """The package file, as the container names it."""
    roots = [e for e in parse_xml(archive.chunks(_CONTAINER)).iter() if local(e.tag) == "rootfile"]
    path = _resolve("", attribute(roots[0], "full-path") or "") if roots else None
    if path is None or len(path) > _MAX_PACKAGE_NAME:
        raise UnreadableError(FileCode.DAMAGED)
    return path


def _items(package: Element, folder: str) -> dict[str, _Item]:
    """The items of the manifest by their id."""
    listed = [e for manifest in package if local(manifest.tag) == "manifest" for e in manifest]
    if len(listed) > MAX_ZIP_ENTRIES:  # each names a file of the archive, which holds no more
        raise UnreadableError(FileCode.TOO_LARGE)
    items: dict[str, _Item] = {}
    for element in listed:
        items.setdefault(
            element.get("id", ""),
            _Item(
                _resolve(folder, element.get("href", "")),
                element.get("media-type", "").strip().lower(),
                element.get("fallback", ""),
            ),
        )
    return items


def _documents(package: Element, items: dict[str, _Item], archive: Archive) -> dict[str, None]:
    """The names of the documents of the spine, in its order, each once."""
    spines = [child for child in package if local(child.tag) == "spine"]
    if not spines:
        raise UnreadableError(FileCode.DAMAGED)
    references = [e.get("idref", "") for e in spines[0] if local(e.tag) == "itemref"]
    if len(references) > MAX_PAGES:
        raise UnreadableError(FileCode.TOO_LARGE)
    found: dict[str, None] = {}
    for reference in references:
        item = items.get(reference)
        if item is None:
            raise UnreadableError(FileCode.DAMAGED)
        document = _readable(item, items)
        if document is None:  # a picture, or anything else that is no document and has none to stand in for it
            continue
        if document.path is None or document.path not in archive.names:
            raise UnreadableError(FileCode.DAMAGED)
        found[document.path] = None
    return found


def _readable(item: _Item, items: dict[str, _Item]) -> _Item | None:
    """The item, or the document that stands in for it through its chain of fallbacks, followed so far and no further:
    a chain that goes round ends there too."""
    for _ in range(_MAX_FALLBACKS):
        if item.media_type in _DOCUMENT_TYPES:
            return item
        if (following := items.get(item.fallback)) is None:
            return None
        item = following
    return None


def _document_text(archive: Archive, path: str) -> str:
    try:
        return decode_text(b"".join(archive.chunks(path)))
    except UnreadableError as error:
        if error.code is FileCode.UNSUPPORTED_TYPE:  # bytes that are not text, where the book has a chapter
            raise UnreadableError(FileCode.DAMAGED) from error
        raise
