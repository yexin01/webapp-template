"""An address of the web, in the one form in which this application stores, compares, shows and requests it.

Addresses come from people, pages, search providers and models, and several things read them: a browser, a parser, the
comparison that decides whether two are the same or whether one may be opened. Where those read one text differently,
what was checked is not what is opened. So an address from outside is rewritten here, once, into a form that all of
them read alike: ASCII, with nothing in it that is invisible or that ends it early.

Whether an address may be requested is another question: that of a private server has this form too (SEC-01).
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Callable
from urllib.parse import quote, urljoin, urlsplit

import idna

# Longer than any address a browser or a server takes, so what is longer is none.
MAX_ADDRESS_LENGTH = 2048

_DEFAULT_PORTS = {"http": 80, "https": 443}
_MAX_HOST_LENGTH = 253
_LABEL = re.compile(r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?")
_NUMBER = re.compile(r"[0-9]+|0x[0-9a-f]*")
_NETLOC = re.compile(r"(?:\[([0-9A-Fa-f.]*:[0-9A-Fa-f.:]*)\]|([^\[\]:]+))(?::[0-9]*)?")
_CONTROLS = "".join(map(chr, range(0x21)))
_BREAKS = re.compile(r"[\t\n\r]")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
# What stays as it is written, a "%" among it, so that an escape is not escaped again. All the rest becomes one.
_PLAIN = "!$%&'()*+,-./:;=@_~"


def canonical_host(host: str) -> str | None:
    """The one spelling of a host, by which two are compared, or None for what is none.

    A name is in lower case, without a final dot, and in ASCII: an internationalized one as browsers look it up (UTS 46;
    "faß" is not "fass"). An IPv6 address, given without its brackets, is in its shortest form, all of it in
    hexadecimal. An IPv4 address has its four decimal numbers: a resolver also reads "127.1", "0x7f000001" and
    "2130706433", which are refused.
    """
    if ":" in host:
        address = _valid(ipaddress.IPv6Address, host)
        if address is None or address.scope_id is not None:
            return None
        if address.ipv4_mapped is None:
            return str(address)
        # In hexadecimal, as a browser writes it: ``str`` does so on some Pythons only, and writes the last 32 bits
        # as an IPv4 address on others.
        mapped = int(address.ipv4_mapped)
        return f"::ffff:{mapped >> 16:x}:{mapped & 0xFFFF:x}"
    if not host.isascii():
        encoded = _valid(_ascii_name, host)
        if encoded is None:
            return None
        host = encoded
    name = host.lower().removesuffix(".")
    labels = name.split(".")
    if len(name) > _MAX_HOST_LENGTH or not all(map(_LABEL.fullmatch, labels)):
        return None
    if _NUMBER.fullmatch(labels[-1]):  # an IPv4 address to a resolver, whatever stands before it
        number = _valid(ipaddress.IPv4Address, name)
        return None if number is None else str(number)
    return name


def web_address(text: str, base: str | None = None) -> str | None:
    """``text`` as an absolute ``http`` or ``https`` address in its one form, or None when it is none.

    ``base`` is the address of the page that ``text`` is a link on. As in a browser, spaces around it go, tabs and line
    breaks anywhere, and "." and ".." in the path are resolved. The scheme and the host are in lower case, the host's
    form is that of ``canonical_host``, the port its scheme implies is left out, and what is not plain ASCII is written
    as an escape. An address with a user name or a password is refused.
    """
    if len(text) > MAX_ADDRESS_LENGTH:
        return None
    text = _BREAKS.sub("", text.strip(_CONTROLS))
    if not text or _CONTROL.search(text):
        return None
    try:
        parts = urlsplit(text if base is None else urljoin(base, text))
        port = parts.port
        path, query, fragment = (
            quote(parts.path, safe=_PLAIN),
            quote(parts.query, safe=f"{_PLAIN}?"),
            quote(parts.fragment, safe=f"{_PLAIN}?"),
        )
    except ValueError:  # a port that is no number, brackets around no address, half a surrogate pair
        return None
    netloc = _NETLOC.fullmatch(parts.netloc)
    if parts.scheme not in _DEFAULT_PORTS or netloc is None:
        return None
    bracketed, name = netloc.groups()
    host = canonical_host(bracketed or name)
    if host is None:
        return None
    address = (
        f"{parts.scheme}://"
        + (f"[{host}]" if bracketed else host)
        + ("" if port in (None, _DEFAULT_PORTS[parts.scheme]) else f":{port}")
        + _without_dots(path)
        + (f"?{query}" if query else "")
        + (f"#{fragment}" if fragment else "")
    )
    return address if len(address) <= MAX_ADDRESS_LENGTH else None


def _ascii_name(host: str) -> str:
    return idna.encode(host, uts46=True).decode("ascii")


def _valid[T](parse: Callable[[str], T], text: str) -> T | None:
    try:
        return parse(text)
    except ValueError:  # an ``IDNAError`` is one
        return None


def _without_dots(path: str) -> str:
    """The path as a browser requests it: "a/./b" is "a/b", "a/../b" is "b", and "%2e" is a dot in both."""
    kept: list[str] = []
    segments = path.split("/")[1:] or [""]
    for index, segment in enumerate(segments):
        dots = segment.lower().replace("%2e", ".")
        if dots not in (".", ".."):
            kept.append(segment)
            continue
        if dots == ".." and kept:
            kept.pop()
        if index == len(segments) - 1:
            kept.append("")
    return "/" + "/".join(kept)
