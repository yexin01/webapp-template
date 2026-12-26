"""The one way the API requests an address that a user, a model or a document named (SCR-01, SCR-02, SEC-01, T-30).

Every other client in the API talks to a host that its code or configuration fixes. This one talks to whatever it is
given, so everything is checked here: the address as text, every address its host name leads to, the same again at
each redirect, the time the whole exchange takes and the size of what comes back. The connection is made to an
address that was just checked, never to the name, so a name that answers differently a moment later (DNS rebinding)
changes nothing. TLS still checks the certificate against the name.

``tests/architecture/test_http_clients.py`` keeps every other client away from such addresses.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import ssl
import string
import threading
import time
import zlib
from collections.abc import Callable, Iterable, Iterator, Mapping
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpcore

from app.kernel.errors import DependencyUnavailableError, DomainError, InvalidRequestError
from app.kernel.web_address import canonical_host, web_address

MAX_URL_LENGTH = 2048
MAX_REDIRECTS = 5
DEFAULT_PORTS: Mapping[str, int] = {"http": 80, "https": 443}

NOT_PUBLIC = (
    "This address does not lead to a public web server. Private, local and reserved addresses are never requested."
)
_NOT_AN_ADDRESS = "This is not a valid web address."
_TOO_SLOW = "The site did not answer in time."
_UNREACHABLE = "The site could not be reached."
_UNREADABLE = "The site's answer cannot be read."
_TOO_LONG = f"The address is too long (at most {MAX_URL_LENGTH:,} characters)."
_BAD_CERTIFICATE = "The site's certificate does not prove that it is that site."
_NOT_LOOKED_UP = "The host name could not be looked up just now."
# The resolver's failures that are its own, or this machine's, and say nothing about the name it was asked for.
_LOOKUP_FAILURES = frozenset({socket.EAI_AGAIN, socket.EAI_FAIL, socket.EAI_MEMORY})

_REDIRECTS = frozenset({301, 302, 303, 307, 308})
# The headers ``PublicHttp`` writes on every request, which a caller of ``send`` may not add to.
_OWN_HEADERS = frozenset({"host", "user-agent", "content-length", "transfer-encoding", "connection", "accept-encoding"})
# A header a caller of ``send`` may give (RFC 9110, section 5): a name that is a token, and a value of visible ASCII,
# with blanks only inside it. Nothing else, a line break above all, gets as far as a connection.
_HEADER_NAME = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")
_HEADER_VALUE = re.compile(r"(?:[!-~]+(?:[ \t]+[!-~]+)*)?")
_LOCAL_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa")
# The last label of a host that a resolver reads as an IPv4 address.
_NUMBER = re.compile(r"[0-9]+|0x[0-9a-f]*")
# Which addresses are on the public internet, after IANA's special-purpose address registries for IPv4 and IPv6
# (https://www.iana.org/assignments/iana-ipv4-special-registry/ and .../iana-ipv6-special-registry/, read 2026-12-25),
# with multicast and the address of a cloud's host. Written here, so that the answer is the same on every Python:
# ``ipaddress`` has its own copy of the registries, which differs from one patch release to the next.
# Public on purpose, being globally reachable unicast: AS112 and AMT (192.31.196.0/24, 192.52.193.0/24,
# 192.175.48.0/24, 2620:4f:8000::/48). Refused though the registries call them globally reachable, being no web server:
# the anycast services and identifiers inside the IETF's own blocks (192.0.0.0/24, 2001::/23).
_NOT_PUBLIC_IPV4 = tuple(
    ipaddress.IPv4Network(block)
    for block in (
        "0.0.0.0/8",  # "this network"
        "10.0.0.0/8",  # private
        "100.64.0.0/10",  # a provider's side of carrier-grade NAT, a cloud's metadata address among it
        "127.0.0.0/8",  # loopback
        "168.63.129.16/32",  # Azure's host, reachable from its machines
        "169.254.0.0/16",  # link local, the metadata address of most clouds among it
        "172.16.0.0/12",  # private
        "192.0.0.0/24",  # the IETF's own, Oracle's metadata address among it
        "192.0.2.0/24",  # documentation
        "192.88.99.0/24",  # the relays of 6to4, deprecated, and of 6a44
        "192.168.0.0/16",  # private
        "198.18.0.0/15",  # benchmarking
        "198.51.100.0/24",  # documentation
        "203.0.113.0/24",  # documentation
        "224.0.0.0/4",  # multicast
        "240.0.0.0/4",  # reserved, the broadcast address among it
    )
)
# Of IPv6 only global unicast can be public. That leaves out, with all else outside it, the loopback, unspecified,
# unique local, link local, site local, multicast, IPv4-compatible and translated addresses, and segment routing.
_GLOBAL_UNICAST = ipaddress.IPv6Network("2000::/3")
_NOT_PUBLIC_IPV6 = tuple(
    ipaddress.IPv6Network(block)
    for block in (
        "2001::/23",  # the IETF's own, Teredo and benchmarking among it
        "2001:db8::/32",  # documentation
        "3fff::/20",  # documentation
    )
)
_NAT64 = ipaddress.IPv6Network("64:ff9b::/96")
# The bits before the IPv4 address in an ISATAP address, whose two forms differ in the "globally unique" bit.
_ISATAP = frozenset({0x0000_5EFE, 0x0200_5EFE})
# How much more than ``max_bytes`` may be read: a compressed body can go on for ever and produce nothing.
_SPARE = 65_536
_STEP = 65_536
# A lookup waits in a thread of its own, because ``getaddrinfo`` takes no time limit. At most this many at once: one
# that hangs holds its place until the system's resolver gives up.
_LOOKUPS = threading.BoundedSemaphore(32)
# A name answers with as many addresses as its owner likes, thousands of them, and each one tried is a packet sent to
# somebody. All are checked; this many are tried.
_MAX_ATTEMPTS = 16

Resolve = Callable[[str, int], list[str]]
BeforeRequest = Callable[[str, float], None]


class TooSlowError(DependencyUnavailableError):
    """The deadline passed before there was an answer."""


class CertificateError(DependencyUnavailableError):
    """The certificate does not prove that the site is the one named."""


@dataclass(frozen=True, slots=True)
class Page:
    url: str  # where the answer came from, after the redirects
    status: int
    headers: Mapping[str, str]  # names in lower case; a header sent twice is joined with ", "
    body: bytes  # decompressed
    truncated: bool  # whether the body is only the beginning of what the site has


def is_public_address(address: str) -> bool:
    """Whether an IP address is on the public internet. Anything that is not an address is not."""
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return False
    # Nothing here asks ``ipaddress`` whether an address is global or private: its answer depends on the Python.
    if isinstance(parsed, ipaddress.IPv4Address):
        return not any(parsed in block for block in _NOT_PUBLIC_IPV4)
    if parsed.scope_id is not None:
        return False
    # IPv6 that stands for an IPv4 address is judged by that address.
    if parsed.ipv4_mapped is not None:
        return is_public_address(str(parsed.ipv4_mapped))
    if parsed in _NAT64:
        return is_public_address(str(ipaddress.IPv4Address(int(parsed) & 0xFFFFFFFF)))
    if parsed not in _GLOBAL_UNICAST or any(parsed in block for block in _NOT_PUBLIC_IPV6):
        return False
    number = int(parsed)
    isatap = ipaddress.IPv4Address(number & 0xFFFFFFFF) if (number >> 32) & 0xFFFFFFFF in _ISATAP else None
    return all(is_public_address(str(inner)) for inner in (parsed.sixtofour, isatap) if inner is not None)


def resolve_host(host: str, port: int) -> list[str]:
    """Every address the system's resolver gives for a name."""
    addresses: list[str] = []
    for family, _type, _protocol, _name, where in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
        address = str(where[0])
        if family == socket.AF_INET6 and len(where) > 3 and where[3]:
            address = f"{address}%{where[3]}"  # an address with a scope is a local one, and the check refuses it
        if address not in addresses:
            addresses.append(address)
    return addresses


class PublicHttp:
    """``GET`` and ``POST`` of a public address. Holds no connection, so one object serves every thread.

    ``check``, ``resolve``, ``ports`` and ``ssl_context`` exist for tests, which serve from the loopback address; the
    product passes only ``user_agent``, and an architecture test holds it to that.
    """

    def __init__(
        self,
        user_agent: str,
        *,
        check: Callable[[str], bool] = is_public_address,
        resolve: Resolve = resolve_host,
        ports: Mapping[str, int] = DEFAULT_PORTS,
        ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        # A header's value cannot begin or end with a blank, and a value pasted into a settings page often does.
        agent = user_agent.strip(" ")
        if not (agent and agent.isascii() and agent.isprintable()):
            raise ValueError("The user agent must be printable ASCII.")
        self.user_agent = agent
        self._check = check
        self._resolve = resolve
        self._ports = dict(ports)
        self._ssl_context = ssl_context

    def _tls(self) -> ssl.SSLContext:
        """What proves a site's name. Made at the first https request, then shared by all: reading the trusted
        certificates takes some 10 ms of processor, which httpcore's own pool pays once too."""
        if self._ssl_context is None:
            self._ssl_context = httpcore.default_ssl_context()
        return self._ssl_context

    def normalize_url(self, url: str) -> str:
        """The form in which an address is requested; ``InvalidRequestError`` for one that never is.

        The form is that of ``app.kernel.web_address``, without the fragment, so that what is requested here and what
        is compared or shown elsewhere is one. This is the stricter of the two: only what may be requested passes.
        """
        text = url.strip(string.whitespace)  # as pasted text often has it
        if not text:
            raise InvalidRequestError("Give an address that starts with http:// or https://.")
        if len(url) > MAX_URL_LENGTH:
            raise InvalidRequestError(_TOO_LONG)
        if any(character <= " " or character == "\x7f" for character in text):
            raise InvalidRequestError("The address contains spaces or control characters.")
        try:
            text.encode("utf-8")
            parts = urlsplit(text)
            port = parts.port
        except ValueError:  # UnicodeError is one
            raise InvalidRequestError(_NOT_AN_ADDRESS) from None
        scheme, netloc = parts.scheme, parts.netloc
        if scheme not in self._ports:
            raise InvalidRequestError("Only http and https addresses are supported.")
        if not netloc:
            raise InvalidRequestError("The address has no host name.")
        # Where parsers disagree about which host an address names, the address is refused.
        if "\\" in netloc or "%" in netloc:
            raise InvalidRequestError(_NOT_AN_ADDRESS)
        if "@" in netloc:
            raise InvalidRequestError("An address with a user name or password in it is not accepted.")
        if port is not None and port != self._ports[scheme]:
            raise InvalidRequestError("An http address can only use port 80, and an https address only port 443.")
        self._check_host(netloc)
        address = web_address(text)
        if address is None:  # all that is left to refuse: with its escapes it is longer than an address may be
            raise InvalidRequestError(_TOO_LONG)
        return address.partition("#")[0]

    def _check_host(self, netloc: str) -> None:
        """Refuse a host that is none, or that by its name or number is not a public one."""
        if netloc.startswith("["):
            bracketed = re.fullmatch(r"\[([0-9A-Fa-f.]*:[0-9A-Fa-f.:]*)\](:\d*)?", netloc)
            literal = canonical_host(bracketed[1]) if bracketed else None
            if literal is None:
                raise InvalidRequestError(_NOT_AN_ADDRESS)
            self._public(literal)
            return
        written = re.fullmatch(r"([^:\[\]]*)(:\d*)?", netloc)
        if written is None:
            raise InvalidRequestError(_NOT_AN_ADDRESS)
        name = written[1].removesuffix(".")
        if not name:
            raise InvalidRequestError("The address has no host name.")
        host = canonical_host(written[1])
        if host is None:
            if _NUMBER.fullmatch(name.rsplit(".", 1)[-1].lower()):
                raise InvalidRequestError("This is not a valid IP address.")
            raise InvalidRequestError("This is not a valid host name.")
        if _NUMBER.fullmatch(host.rsplit(".", 1)[-1]):  # ``canonical_host`` gave it its four decimal numbers
            self._public(host)
        elif host == "localhost" or host.endswith(_LOCAL_SUFFIXES) or "." not in host:
            raise InvalidRequestError(NOT_PUBLIC)

    def _public(self, literal: str) -> str:
        if not self._check(literal):
            raise InvalidRequestError(NOT_PUBLIC)
        return literal

    def verify_public(self, url: str, *, deadline_seconds: float) -> str:
        """The checks of ``get`` without the request: for an address that another service will be asked to fetch."""
        current = self.normalize_url(url)
        parts = urlsplit(current)
        try:
            self._addresses(parts.hostname or "", self._ports[parts.scheme], time.monotonic() + deadline_seconds)
        except OutOfTimeError:
            raise TooSlowError(_TOO_SLOW) from None
        return current

    def get(
        self,
        url: str,
        *,
        accept: str,
        max_bytes: int,
        deadline_seconds: float,
        before_request: BeforeRequest | None = None,
    ) -> Page:
        """Request ``url`` and at most five redirects of it, all within one deadline.

        ``before_request(url, seconds_left)`` is called before every request, the first and each redirect, and stops
        it by raising. ``InvalidRequestError`` means the address may not be requested, ``DependencyUnavailableError``
        that the site did not give an answer that can be read. Neither names the address.
        """
        deadline = time.monotonic() + deadline_seconds
        current = self.normalize_url(url)
        try:
            for _ in range(MAX_REDIRECTS + 1):
                if before_request is not None:
                    before_request(current, time_left(deadline))
                request = self._request(b"GET", current, [(b"Accept", accept.encode("ascii"))])
                page = self._exchange(current, request, max_bytes, deadline)
                location = page.headers.get("location")
                if page.status not in _REDIRECTS or location is None:
                    return page
                current = self._redirected(current, location)
        except OutOfTimeError:
            raise TooSlowError(_TOO_SLOW) from None
        raise InvalidRequestError("The address redirects too many times.")

    def send(self, url: str, *, body: bytes, headers: Mapping[str, str], deadline_seconds: float) -> int:
        """``POST`` ``body`` to ``url``, with ``headers`` besides those of every request, and give the status of the
        answer.

        The address is checked as ``get`` checks it, and no redirect is followed: a ``3xx`` is an answer like any
        other, and nothing of the answer but its status is read. Looking the name up, connecting, TLS, sending and
        waiting for the status are all within ``deadline_seconds``. ``InvalidRequestError`` means the address may not be
        requested, ``DependencyUnavailableError`` that the site gave no answer that can be read (``TooSlowError`` and
        ``CertificateError`` say why). Neither names the address.
        """
        if taken := sorted(name for name in headers if name.lower() in _OWN_HEADERS):
            raise ValueError(f"PublicHttp writes {', '.join(taken)} itself")
        unfit = [n for n, v in headers.items() if not (_HEADER_NAME.fullmatch(n) and _HEADER_VALUE.fullmatch(v))]
        if unfit:  # the names alone: a value may be a secret
            raise ValueError(f"not a header that can be sent: {', '.join(map(repr, unfit))}")
        deadline = time.monotonic() + deadline_seconds
        target = self.normalize_url(url)
        given = [(name.encode("ascii"), value.encode("ascii")) for name, value in headers.items()]
        length = (b"Content-Length", str(len(body)).encode("ascii"))
        try:
            with self._answer(self._request(b"POST", target, [*given, length], body), deadline) as response:
                return response.status
        except OutOfTimeError:
            raise TooSlowError(_TOO_SLOW) from None

    def _redirected(self, current: str, location: str) -> str:
        try:
            text = location.encode("latin-1").decode("utf-8")  # headers are read as latin-1; most sites send UTF-8
        except UnicodeDecodeError:
            text = location
        try:
            following = urljoin(current, text.strip().replace(" ", "%20"))
        except ValueError:
            raise InvalidRequestError(_NOT_AN_ADDRESS) from None
        following = self.normalize_url(following)
        if current.startswith("https:") and following.startswith("http:"):
            raise InvalidRequestError("The site redirects from https to http, which is not followed.")
        return following

    def _addresses(self, host: str, port: int, deadline: float) -> list[str]:
        """The addresses of a host, every one of them public; otherwise the host is refused."""
        try:
            found = [str(ipaddress.ip_address(host))]
        except ValueError:
            try:
                found = look_up(host, port, deadline, self._resolve)
            except socket.gaierror as error:
                if error.errno in _LOOKUP_FAILURES:
                    raise DependencyUnavailableError(_NOT_LOOKED_UP) from None
                raise InvalidRequestError(NOT_PUBLIC) from None
            except UnicodeError:  # a name that cannot be encoded for the lookup
                raise InvalidRequestError(NOT_PUBLIC) from None
            except OSError:  # what ``getaddrinfo`` raises for EAI_SYSTEM: too many open files, for one
                raise DependencyUnavailableError(_NOT_LOOKED_UP) from None
        if not found or not all(self._check(address) for address in found):
            raise InvalidRequestError(NOT_PUBLIC)
        return found

    def _request(
        self, method: bytes, url: str, headers: list[tuple[bytes, bytes]], content: bytes | None = None
    ) -> httpcore.Request:
        """A request for an address that ``normalize_url`` gave.

        Besides ``headers`` it carries these and no others: no cookie, no credential, no referrer (SCR-02).
        """
        parts = urlsplit(url)
        target = parts.path + (f"?{parts.query}" if parts.query else "")
        where = httpcore.URL(
            scheme=parts.scheme.encode("ascii"),
            host=(parts.hostname or "").encode("ascii"),
            port=self._ports[parts.scheme],
            target=target.encode("ascii"),
        )
        return httpcore.Request(
            method,
            where,
            headers=[
                (b"Host", parts.netloc.encode("ascii")),
                (b"User-Agent", self.user_agent.encode("ascii")),
                *headers,
                (b"Accept-Encoding", b"gzip, deflate"),
                (b"Connection", b"close"),
            ],
            content=content,
        )

    @contextmanager
    def _answer(self, request: httpcore.Request, deadline: float) -> Iterator[httpcore.Response]:
        """The answer to ``request``, on a connection of its own, to an address checked as it is made, which is closed
        when the block ends. What goes wrong, while the block reads too, is raised as ``get`` and ``send`` say."""
        # A bare connection, not a pool or a client: it reads no proxy from the environment and keeps no cookie.
        connection = httpcore.HTTPConnection(
            request.url.origin,
            ssl_context=self._tls() if request.url.scheme == b"https" else None,
            network_backend=_CheckedBackend(self._addresses, deadline),
        )
        try:
            yield connection.handle_request(request)
        except (DomainError, OutOfTimeError):
            raise
        except httpcore.TimeoutException:
            raise TooSlowError(_TOO_SLOW) from None
        except httpcore.ConnectError as error:
            if isinstance(error.__cause__, ssl.SSLCertVerificationError):
                raise CertificateError(_BAD_CERTIFICATE) from None
            raise DependencyUnavailableError(_UNREACHABLE) from None
        except (httpcore.NetworkError, httpcore.ProtocolError, OSError):
            raise DependencyUnavailableError(_UNREADABLE) from None
        finally:
            connection.close()

    def _exchange(self, url: str, request: httpcore.Request, max_bytes: int, deadline: float) -> Page:
        """One ``GET`` and its answer."""
        with self._answer(request, deadline) as response:
            answered: dict[str, str] = {}
            for name, value in response.headers:
                key, text = name.decode("latin-1").lower(), value.decode("latin-1")
                answered[key] = f"{answered[key]}, {text}" if key in answered else text
            if response.status in _REDIRECTS and "location" in answered:
                return Page(url, response.status, answered, b"", False)
            body, truncated = _read(response.iter_stream(), answered.get("content-encoding", ""), max_bytes)
            return Page(url, response.status, answered, body, truncated)


# This error, ``time_left`` and ``BoundedStream`` are also for a client of a host that the configuration fixes and
# that has one deadline to keep too: none of the three requests anything.
class OutOfTimeError(Exception):
    """The deadline of the whole exchange has passed."""


def time_left(deadline: float) -> float:
    left = deadline - time.monotonic()
    if left <= 0:
        raise OutOfTimeError
    return left


def look_up(host: str, port: int, deadline: float, resolve: Resolve = resolve_host) -> list[str]:
    """The addresses of a name, or ``OutOfTimeError`` at the deadline: a lookup that hangs is left behind."""
    if not _LOOKUPS.acquire(timeout=time_left(deadline)):
        raise OutOfTimeError
    answer: Future[list[str]] = Future()

    def run() -> None:
        try:
            answer.set_result(resolve(host, port))
        except BaseException as error:  # noqa: BLE001 -- handed to the caller that waits, which raises it
            answer.set_exception(error)
        finally:
            _LOOKUPS.release()

    try:
        threading.Thread(target=run, name="public-http-lookup", daemon=True).start()
    except BaseException:  # ``run`` never ran, so its place is given back here
        _LOOKUPS.release()
        raise
    try:
        return answer.result(timeout=time_left(deadline))
    except TimeoutError:
        raise OutOfTimeError from None


_PIECE = 2_048  # bytes, which a socket that is ready takes at once on Linux and on macOS


class BoundedStream(httpcore.NetworkStream):
    """A connection on which no operation can outlast the deadline, however often a few bytes arrive (SCR-02)."""

    def __init__(self, stream: httpcore.NetworkStream, deadline: float) -> None:
        self._stream = stream
        self._deadline = deadline

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        return self._stream.read(max_bytes, time_left(self._deadline))

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        # In pieces: httpcore gives every part that a socket takes the whole timeout again, so a site that takes a
        # large body a little at a time would hold it past the deadline.
        for start in range(0, len(buffer), _PIECE):
            self._stream.write(buffer[start : start + _PIECE], time_left(self._deadline))

    def close(self) -> None:
        self._stream.close()

    def start_tls(
        self, ssl_context: ssl.SSLContext, server_hostname: str | None = None, timeout: float | None = None
    ) -> httpcore.NetworkStream:
        secured = self._stream.start_tls(ssl_context, server_hostname, time_left(self._deadline))
        return BoundedStream(secured, self._deadline)

    def get_extra_info(self, info: str) -> object:
        return self._stream.get_extra_info(info)


class _CheckedBackend(httpcore.NetworkBackend):
    """Looks a host up, refuses it, or connects to one of the addresses it has just checked."""

    def __init__(self, addresses_of: Callable[[str, int, float], list[str]], deadline: float) -> None:
        self._addresses_of = addresses_of
        self._deadline = deadline

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.NetworkStream:
        addresses = self._addresses_of(host, port, self._deadline)[:_MAX_ATTEMPTS]
        direct = httpcore.SyncBackend()
        while True:
            address, *addresses = addresses
            left = time_left(self._deadline)
            try:
                # ``address`` is a literal: the system parses it and looks nothing up, so this is the address that
                # was checked. Half the time is kept back while there is another address to try.
                stream = direct.connect_tcp(address, port, timeout=left / 2 if addresses else left)
            except (httpcore.ConnectError, httpcore.ConnectTimeout):
                if not addresses:
                    raise
                continue
            return BoundedStream(stream, self._deadline)


def _read(pieces: Iterable[bytes], encoding: str, max_bytes: int) -> tuple[bytes, bool]:
    body = _Body(encoding, max_bytes)
    received = 0
    for piece in pieces:
        received += len(piece)
        body.add(piece)
        if body.full or received > max_bytes + _SPARE:
            return body.content(), True
    return body.content(), body.cut_short()


class _Body:
    """The body, decompressed in bounded steps so that a small answer cannot become a large one in memory (T-30)."""

    def __init__(self, encoding: str, limit: int) -> None:
        kinds = {"": None, "identity": None, "gzip": "gzip", "x-gzip": "gzip", "deflate": "deflate"}
        name = encoding.strip().lower()
        if name not in kinds:  # nothing else was offered, and two encodings on top of each other are not unpacked
            raise DependencyUnavailableError(_UNREADABLE)
        self._kind = kinds[name]
        self._limit = limit
        self._out = bytearray()
        self._held = b""  # compressed bytes that are too few to tell what they begin
        self._stream: zlib._Decompress | None = None
        self._members = 0
        self._done = False
        self.full = False

    def content(self) -> bytes:
        return bytes(self._out)

    def _keep(self, piece: bytes) -> None:
        self._out += piece
        if len(self._out) > self._limit:
            del self._out[self._limit :]
            self.full = True

    def add(self, data: bytes) -> None:
        if self._kind is None:
            self._keep(data)
            return
        data, self._held = self._held + data, b""
        while not (self.full or self._done):
            if self._stream is None:
                if len(data) < 2:
                    self._held = data
                    return
                self._stream = self._open(data[:2])
                if self._stream is None:
                    self._done = True
                    return
            room = min(_STEP, self._limit + 1 - len(self._out))  # one past the limit tells that there is more
            try:
                piece = self._stream.decompress(data, room)
            except zlib.error:
                raise DependencyUnavailableError(_UNREADABLE) from None
            self._keep(piece)
            if self._stream.eof:
                data = self._stream.unused_data
                if self._kind == "deflate":
                    self._done = True
                    return
                self._stream = None  # gzip may go on with another member
                self._members += 1
            else:
                data = self._stream.unconsumed_tail
                if not data and len(piece) < room:
                    return

    def _open(self, start: bytes) -> zlib._Decompress | None:
        if self._kind == "gzip":
            if start == b"\x1f\x8b":
                return zlib.decompressobj(16 + zlib.MAX_WBITS)
            if self._members:
                return None  # what follows the last member and is not another one is padding
            raise DependencyUnavailableError(_UNREADABLE)
        # "deflate" means a zlib stream by the standard; some servers send the bare deflate stream inside it.
        wrapped = start[0] & 0x0F == 8 and int.from_bytes(start) % 31 == 0
        return zlib.decompressobj(zlib.MAX_WBITS if wrapped else -zlib.MAX_WBITS)

    def cut_short(self) -> bool:
        """Whether a compressed stream began and never ended, so that what came out is not all there is."""
        return self.full or (not self._done and self._stream is not None)
