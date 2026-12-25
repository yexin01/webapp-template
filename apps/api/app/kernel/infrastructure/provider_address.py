"""Where a key or a caller's words may be sent: ``https`` anywhere, ``http`` only to this machine.

One rule for a setting that names a provider's address and for the adapter that calls it, which holds an application
with settings of its own to it. Standard library only. It is decided here and not by the interpreter, so that one
setting is not taken by one Python release and refused by another.
"""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

# This machine, as an address: every address of 127.0.0.0/8, and ::1 alone.
_LOOPBACK_V4 = ipaddress.IPv4Network("127.0.0.0/8")
_LOOPBACK_V6 = ipaddress.IPv6Address("::1")


def may_be_sent(url: str, *, plain_http: bool = True) -> bool:
    """Whether a key and a caller's words may be sent to ``url``: never in the clear over a network. ``http`` is taken
    to this machine alone, and not at all where ``plain_http`` is False (a setting that takes it in development
    only)."""
    found = scheme_and_host(url)
    if found is None:
        return False
    scheme, host = found
    return scheme == "https" or (scheme == "http" and plain_http and is_this_machine(host))


def scheme_and_host(url: str) -> tuple[str, str] | None:
    """The scheme and the host of ``url``, in lower case, when it is written in printable ASCII without a space, has
    no query and no fragment, and its authority is nothing but a host and an optional port; ``None`` for any other
    address.

    The characters are checked before the address is parsed, and the authority is compared with the host and the port
    that were read from it, so that the answer does not depend on what an interpreter makes of a malformed address:
    ``urlsplit`` drops a tab and a line break from inside one, drops a space before it since Python 3.11.4 only, and
    ``http://[::1].example.com`` has the host ``::1`` to Python 3.12.7 and is no address at all to 3.12.13. Here each
    is none on every release. Credentials, a port that is no plain number and an empty port are refused the same way.
    A name in another script is written in its ASCII form (``xn--``).
    """
    if not all("!" <= char <= "~" for char in url) or "?" in url or "#" in url:
        return None
    try:
        parts = urlsplit(url)
        port = parts.port  # reading it refuses a port out of range
    except ValueError:
        return None
    host = parts.hostname or ""
    written = f"[{host}]" if ":" in host else host
    if not host or parts.netloc.lower() != (written if port is None else f"{written}:{port}"):
        return None
    # A host in brackets is an IPv6 address and one of four numbers an IPv4 one, or the client refuses the address
    # when it is built. Whether a text parses as an address is the same on every release.
    labels = host.split(".")
    try:
        if ":" in host:
            ipaddress.IPv6Address(host)
        elif len(labels) == 4 and all(label.isdigit() for label in labels):
            ipaddress.IPv4Address(host)
    except ValueError:
        return None
    return parts.scheme, host


def is_this_machine(host: str) -> bool:
    """Whether ``host``, in lower case and without the brackets of an IPv6 address, is this machine: the name
    ``localhost``, an IPv4 address of ``127.0.0.0/8``, or ``::1``.

    Nothing else: not a name that resolves to this machine, not ``localhost.`` or ``127.0.0.1.`` with a trailing dot,
    not ``::1`` with a zone, and not an IPv4 address written as an IPv6 one (``::ffff:127.0.0.1``). Of that last form
    ``is_loopback`` says False before Python 3.12.4 and True since.
    """
    if host == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:  # a name: what it resolves to is not asked
        return False
    if isinstance(address, ipaddress.IPv6Address):
        return address == _LOOPBACK_V6
    return address in _LOOPBACK_V4


def trust_env_for(url: str) -> bool:
    """Whether a client of ``url`` reads the environment's proxy (``HTTP_PROXY``, ``ALL_PROXY``): for ``https`` only,
    which a proxy can only tunnel. An ``http`` address is this machine's, and a proxy would be sent what goes to it in
    clear text."""
    return url.lower().startswith("https:")
