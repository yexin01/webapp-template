"""A DOI in its one form (SCH-02), and as part of an address.

A DOI comes from a person, who pastes it with a label, a resolver's address, capitals or the full stop of a sentence, or
from an index. It becomes part of the address a provider is asked at, so what stands in that address is written here,
character by character: nothing a stranger typed chooses another path of the provider.

Escapes are read and written by hand, with one table of the characters that need none: what the standard library reads
of an address has changed between its releases.
"""

from __future__ import annotations

import re
import string
import unicodedata

from app.kernel.errors import InvalidRequestError
from app.kernel.text import visible
from app.kernel.web_address import web_address

MAX_DOI_LENGTH = 300
# What may be sent as a DOI before it is brought to its one form: a resolver's address before it, and every character
# written as an escape.
MAX_RAW_DOI_LENGTH = 4_000
NOT_A_DOI = "A DOI looks like 10.1234/abc: the number 10, a dot, 4 to 9 digits, a slash, and a name without spaces."

RESOLVER = "https://doi.org/"

# A resolver's address before a DOI, with or without its scheme, and the label people write before one.
_RESOLVER = re.compile(r"(?:https?://)?+(?:dx\.|www\.)?+doi\.org/", re.IGNORECASE)
_LABEL = re.compile(r"doi\s*+:?+\s*+", re.IGNORECASE)
_ESCAPES = re.compile(r"(?:%[0-9A-Fa-f]{2})++")
# The registrant's number has 4 to 9 digits (Crossref's rule for the DOIs it registers), and the name after the slash
# has no space. What is invisible in it is looked for apart.
_DOI = re.compile(r"10\.[0-9]{4,9}/\S++")
_ASCII_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)
# RFC 3986, section 2.3: the characters that stand for themselves anywhere in an address.
_UNRESERVED = frozenset(string.ascii_letters + string.digits + "-._~")
# What a path may hold besides (RFC 3986, section 3.3), without "+", which some readers take for a space.
_IN_ADDRESS = _UNRESERVED | frozenset("/!$&'()*,;=:@")


def normalize_doi(text: str) -> str:
    """The one form of a DOI that a person pasted: without ``doi:`` or a resolver's address before it, its escapes
    read once, composed (NFC), its ASCII letters in lower case (a DOI is compared without their case), and without the
    punctuation a sentence adds after it.

    Raises ``InvalidRequestError``, with one message for every reason, for what is no DOI.
    """
    if len(text) > MAX_RAW_DOI_LENGTH:
        raise InvalidRequestError(NOT_A_DOI)
    bare, _ = _without_label(visible(text).strip())
    doi = _without_sentence_end(_folded(_decoded(bare)))
    if not is_doi(doi):
        raise InvalidRequestError(NOT_A_DOI)
    return doi


def doi_or_none(value: object) -> str | None:
    """The DOI an index, or a caller who repeats what an index said, names for a work: in its one form, or ``None``
    for what is none.

    An index gives a DOI as it is registered, where nothing is an escape, or as its resolver's address, where escapes
    are read once. Nothing is cut from its end: no sentence stands around it.
    """
    if not isinstance(value, str) or len(value) > MAX_RAW_DOI_LENGTH:
        return None
    bare, address = _without_label(visible(value).strip())
    doi = _folded(_decoded(bare) if address else bare)
    return doi if is_doi(doi) else None


def is_doi(text: str) -> bool:
    """Whether ``text`` is a DOI in its one form: ``10.``, 4 to 9 digits, a slash and a name, of at most 300 characters,
    with nothing that is a space, a control character or invisible, no capital of ASCII, no part of its name that
    is ``.`` or ``..`` (in an address, those climb out of the path), and an address (``doi_address``) that the kernel
    takes as one and has nothing to rewrite in.

    The last is a bound of its own: a letter that is not ASCII is up to twelve characters of the address, and an
    address is bounded too. With it, whatever holds a DOI can hold its address, and what is sent of a DOI in a
    provider's path is bounded as an address is.
    """
    if not (
        len(text) <= MAX_DOI_LENGTH
        and _DOI.fullmatch(text) is not None
        and visible(text) == text
        and _folded(text) == text
        and not any(part in (".", "..") for part in text.split("/")[1:])
    ):
        return False
    address = doi_address(text)
    return web_address(address) == address


def doi_in_path(doi: str, *, slashes: bool) -> str:
    """``doi`` as part of an address's path: every byte written as an escape, but for the characters that stand for
    themselves in any address (letters, digits, ``-``, ``.``, ``_`` and ``~``). ``slashes`` keeps its ``/`` as they
    are, for a provider that reads the rest of the path as the DOI; without it a ``/`` is ``%2F``.

    A ``%`` of the DOI is ``%25``, so nothing in the result is an escape the DOI's writer chose.
    """
    return _escaped(doi, _UNRESERVED | {"/"} if slashes else _UNRESERVED)


def doi_address(doi: str) -> str:
    """Where ``doi`` resolves: its address at doi.org, as a page shows and a citation prints it.

    The characters a path may hold as they are stay readable, brackets, colons and semicolons among them, which many
    DOIs have. The rest is written as escapes: what would end the path (``?``, ``#``), a ``%``, a ``+``, and whatever
    is not ASCII. For a DOI in its one form the result is in the one form the kernel gives an address: ``is_doi``
    says no to a DOI whose address would be too long to be one.
    """
    return RESOLVER + _escaped(doi, _IN_ADDRESS)


def _escaped(text: str, plain: frozenset[str]) -> str:
    return "".join(
        character if character in plain else "".join(f"%{byte:02X}" for byte in character.encode("utf-8", "replace"))
        for character in text
    )


def _without_label(text: str) -> tuple[str, bool]:
    """``text`` without what stands before a DOI, and whether that was a resolver's address."""
    if address := _RESOLVER.match(text):
        return text[address.end() :], True
    label = _LABEL.match(text)
    return (text[label.end() :] if label else text), False


def _decoded(text: str) -> str:
    """``text`` with its escapes read, once. Escapes that spell no character (bytes that are not UTF-8) stay as they
    are written."""

    def read(run: re.Match[str]) -> str:
        characters = bytes.fromhex(run[0].replace("%", "")).decode("utf-8", "surrogateescape")
        # A byte that is no character's comes back as a lone surrogate from 0xDC80 on: it is written as it was.
        return "".join(f"%{ord(c) - 0xDC00:02X}" if "\udc80" <= c <= "\udcff" else c for c in characters)

    return _ESCAPES.sub(read, text)


def _folded(text: str) -> str:
    """``text`` composed (NFC), its ASCII letters in lower case. Composed first, so that a letter spelled in two ways
    has one form, and once more after: a mark can compose with the small letter where it did not with the capital."""
    lowered = unicodedata.normalize("NFC", text).translate(_ASCII_LOWER)
    return unicodedata.normalize("NFC", lowered)


def _without_sentence_end(doi: str) -> str:
    """``doi`` without the punctuation of the sentence it stood in: a full stop, a comma or a semicolon after it, and a
    closing bracket that closes none of its own."""
    unopened: set[int] = set()
    depth = 0
    for index, character in enumerate(doi):
        if character == "(":
            depth += 1
        elif character == ")":
            if depth:
                depth -= 1
            else:
                unopened.add(index)
    end = len(doi)
    while end and (doi[end - 1] in ".,;" or end - 1 in unopened):
        end -= 1
    return doi[:end]
