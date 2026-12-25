"""``PublicHttp``, the one way the API requests an address that someone else named (SCR-01, SCR-02, SEC-01, T-30).

Every answer comes from a server on the loopback address (``tests/public_web.py``), so the client under test allows
that one address; ``test_the_default_check_refuses_the_loopback_server`` proves that the product's own does not.
"""

from __future__ import annotations

import errno
import gzip
import ipaddress
import random
import socket
import ssl
import threading
import time
import tracemalloc
import zlib
from contextlib import suppress
from types import SimpleNamespace

import httpcore
import pytest

from app.kernel.errors import DependencyUnavailableError, InvalidRequestError
from app.kernel.infrastructure import public_http
from app.kernel.infrastructure.public_http import (
    MAX_REDIRECTS,
    MAX_URL_LENGTH,
    PublicHttp,
    TooSlowError,
    is_public_address,
    resolve_host,
)
from app.kernel.web_address import web_address
from tests.deadlines import AMPLE_SECONDS, StandingClock, socket_waits
from tests.public_web import (
    USER_AGENT,
    Authority,
    Names,
    Site,
    client,
    drip,
    loopback_allowed,
    redirect,
    reply,
    web_server,
)

OK = reply(body=b"<p>ok</p>")


def get(http: PublicHttp, url: str, *, max_bytes: int = 100_000, deadline: float = AMPLE_SECONDS):
    return http.get(url, accept="text/html", max_bytes=max_bytes, deadline_seconds=deadline)


def one_site(respond=lambda _seen: OK, **options):
    """A server, and a client that knows it as ``site.test``."""
    return web_server(respond, **options)


def known(site, **options) -> PublicHttp:
    return client(Names({"site.test": ["127.0.0.1"]}), http=site, **options)


# ------------------------------------------------------------------------------------------------ the address as text

PLAIN = PublicHttp(USER_AGENT)


@pytest.mark.parametrize(
    ("given", "read"),
    [
        ("http://example.com", "http://example.com/"),
        ("HTTPS://EXAMPLE.com:443/Path?q=1#part", "https://example.com/Path?q=1"),
        ("  http://example.com:80/  ", "http://example.com/"),
        ("http://example.com./a", "http://example.com/a"),
        ("http://example.com:/a", "http://example.com/a"),
        ("http://example.com/a?", "http://example.com/a"),
        ("http://example.com/straße?x=ü", "http://example.com/stra%C3%9Fe?x=%C3%BC"),
        ("http://example.com/%7Euser/%20?a=%26", "http://example.com/%7Euser/%20?a=%26"),
        ('http://example.com/<a>"{b}"|^`', "http://example.com/%3Ca%3E%22%7Bb%7D%22%7C%5E%60"),
        # International host names, in the form the network and the certificate use.
        ("http://bücher.example/", "http://xn--bcher-kva.example/"),
        ("http://faß.de/", "http://xn--fa-hia.de/"),
        ("http://ＥＸＡＭＰＬＥ。com/", "http://example.com/"),  # noqa: RUF001 -- a browser reads these as ASCII
        ("http://xn--bcher-kva.example/", "http://xn--bcher-kva.example/"),
        ("http://under_score.example.com/", "http://under_score.example.com/"),
        ("http://93.184.216.34/", "http://93.184.216.34/"),
        ("https://[2606:4700:4700:0:0:0:0:1111]/", "https://[2606:4700:4700::1111]/"),
        # As a browser requests it.
        ("http://example.com/a/./b/../c", "http://example.com/a/c"),
        ("http://example.com/%2E%2e/x", "http://example.com/x"),
    ],
)
def test_an_address_is_put_into_one_form(given: str, read: str) -> None:
    """SCR-01: what is requested is the checked form, not the text as typed."""
    assert PLAIN.normalize_url(given) == read


# Pieces of addresses, the odd ones among them.
_SCHEMES = [
    *["http://", "https://"] * 4,
    *["HTTP://", "http:/", "http:", "//", "ftp://", " http://", "\thttp://", "\xa0http://", "\x00http://"],
]
_HOSTS = [
    *[
        "example.com",
        "EXAMPLE.com.",
        "a.b.c.de",
        "bücher.de",
        "faß.de",
        "ＥＸＡＭＰＬＥ。com",  # noqa: RUF001 -- a browser reads these as ASCII
        "xn--fa-hia.de",
        "under_score.io",
    ],
    *["93.184.216.34", "127.1", "0x7f.1", "1.2.3.4.", "[::1]", "[2606:4700::1]", "[v6.x]", "[::ffff:1.2.3.4]"],
    *["localhost", "intranet", "a..b.de", "-a.de", "a" * 64 + ".de", "user@example.com", "a.de\\@b.de", "%61.de", ""],
]
_PORTS = [*[""] * 12, ":", ":80", ":443", ":8080", ":0080", ":99999", ":x"]
_PATHS = [
    "",
    "/",
    "/a b",
    "/a/./b/../c",
    "/%2e%2E/x",
    "/straße",
    '/<">`{|}^',
    "/a;p=1",
    "/%zz",
    "//x//y",
    "/..",
    "/.",
    "/~",
]
_QUERIES = ["", "", "?", "?q=1&r=%26", "?ü=ß", "?a b", "?x=[1]", "?'\"<>"]
_FRAGMENTS = ["", "", "#", "#part", "#a#b", "#ü"]
_NOISE = [
    *[""] * 24,
    " ",
    "\t",
    "\n",
    "\x00",
    "\x0b",
    "\x7f",
    "\u200b",
    "\u3002",
    "\\",
    "@",
    "%",
    "[",
    "]",
    ":",
    "#",
    "?",
    "é",
]


def test_what_is_requested_is_the_one_form_of_the_address() -> None:
    """SCR-01: this client and ``app.kernel.web_address`` never read one address in two ways."""
    anyone = PublicHttp(USER_AGENT, check=lambda _address: True)
    rng = random.Random(20_261_222)
    accepted = 0
    for _ in range(30_000):
        text = "".join(rng.choice(part) for part in (_SCHEMES, _HOSTS, _PORTS, _PATHS, _QUERIES, _FRAGMENTS))
        at = rng.randrange(len(text) + 1)
        text = text[:at] + rng.choice(_NOISE) + text[at:]
        try:
            requested = anyone.normalize_url(text)
        except InvalidRequestError:
            continue
        accepted += 1
        one_form = web_address(text)
        assert one_form is not None, repr(text)
        assert requested == one_form.partition("#")[0], repr(text)
        assert anyone.normalize_url(requested) == requested, repr(text)

    assert accepted > 4_000  # so that the two were compared, not only refusals


def test_an_address_that_is_too_long_once_escaped_is_refused() -> None:
    with pytest.raises(InvalidRequestError, match="too long"):
        PLAIN.normalize_url("http://example.com/" + "é" * 500)


@pytest.mark.parametrize(
    ("url", "says"),
    [
        ("", "starts with http"),
        ("   ", "starts with http"),
        ("example.com", "http and https"),
        ("//example.com/a", "http and https"),
        ("ftp://example.com/", "http and https"),
        ("file:///etc/passwd", "http and https"),
        ("gopher://example.com/", "http and https"),
        ("javascript:alert(1)", "http and https"),
        ("data:text/html,hi", "http and https"),
        ("http://", "no host name"),
        ("http:///path", "no host name"),
        ("http:example.com", "no host name"),
        ("http://user@example.com/", "user name or password"),
        ("http://user:secret@example.com/", "user name or password"),
        ("http://@example.com/", "user name or password"),
        ("http://example.com:8080/", "port"),
        ("http://example.com:443/", "port"),
        ("https://example.com:80/", "port"),
        ("http://example.com:22/", "port"),
        ("http://example.com:99999/", "not a valid"),
        ("http://example.com:x/", "not a valid"),
        ("http://exa mple.com/", "spaces"),
        ("http://example.com/a b", "spaces"),
        ("http://example.com/\r\nHost: other", "spaces"),
        ("http://example.com\t.other.com/", "spaces"),
        ("http://example.com/\x00", "spaces"),
        ("http://example.com/\ud800", "not a valid"),
        ("http://a.example\\@b.example/", "not a valid"),
        ("http://%31%32%37.0.0.1/", "not a valid"),
        ("http://example%2ecom/", "not a valid"),
        ("http://[::1/", "not a valid"),
        ("http://[not-an-address]/", "not a valid"),
        ("http://[fe80::1%25en0]/", "not a valid"),
        ("http://a..b.com/", "not a valid host name"),
        ("http://-a.example.com/", "not a valid host name"),
        ("http://" + "a" * 64 + ".com/", "not a valid host name"),
        ("http://" + "a." * 130 + "com/", "not a valid host name"),
        ("http://example.com/" + "a" * MAX_URL_LENGTH, "too long"),
    ],
)
def test_an_address_that_cannot_be_requested_is_refused_with_a_reason(url: str, says: str) -> None:
    """SCR-01: ``http`` or ``https`` on its own port, a host, no credentials, at most 2,048 characters."""
    with pytest.raises(InvalidRequestError, match=says):
        PLAIN.normalize_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/",
        "http://LOCALHOST./",
        "http://ⓛocalhost/",
        "http://app.localhost/",
        "http://printer.local/",
        "http://db.internal/",
        "http://metadata.google.internal/",
        "http://router.home.arpa/",
        "http://intranet/",
        "http://api/",
    ],
)
def test_a_local_name_is_refused_before_it_is_looked_up(url: str) -> None:
    """SCR-01, T-30: ``localhost``, ``*.internal``, ``*.local`` and names without a dot never reach the resolver."""
    names = Names({})

    with pytest.raises(InvalidRequestError, match="public"):
        get(client(names), url)

    assert names.calls == []


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://127.0.0.1./",
        "http://１２７.０.０.１/",  # noqa: RUF001 -- full-width digits, which lead to 127.0.0.1
        "http://①②⑦。0。0。1/",
        "http://0.0.0.0/",
        "http://10.0.0.1/",
        "http://172.16.0.1/",
        "http://192.168.1.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://100.64.0.1/",
        "http://168.63.129.16/",
        "http://224.0.1.1/",
        "http://255.255.255.255/",
        "http://[::]/",
        "http://[::1]/",
        "http://[0:0:0:0:0:0:0:1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://[::ffff:a9fe:a9fe]/",
        "http://[::127.0.0.1]/",
        "http://[::ffff:0:127.0.0.1]/",
        "http://[64:ff9b::127.0.0.1]/",
        "http://[64:ff9b::a9fe:a9fe]/",
        "http://[64:ff9b:1::a9fe:a9fe]/",
        "http://[2002:7f00:1::]/",
        "http://[2606:4700::5efe:7f00:1]/",
        "http://[2606:4700::200:5efe:a9fe:a9fe]/",
        "http://192.0.0.192/",
        "http://[2001:0:4136:e378:8000:63bf:3fff:fdd2]/",
        "http://[fe80::1]/",
        "http://[fec0::1]/",
        "http://[fd00:ec2::254]/",
        "http://[ff02::1]/",
    ],
)
def test_a_literal_address_that_is_not_public_is_refused(url: str) -> None:
    """SCR-01, T-30: every spelling of an address inside the network, IPv4 carried inside IPv6 included."""
    with pytest.raises(InvalidRequestError, match="public"):
        PLAIN.normalize_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://2130706433/",  # 127.0.0.1 as one number
        "http://017700000001/",  # in octal
        "http://0x7f000001/",  # in hexadecimal
        "http://0177.0.0.1/",
        "http://0x7f.0.0.1/",
        "http://127.1/",
        "http://127.0.1/",
        "http://999.999.999.999/",
        "http://1.2.3.4.5/",
        "http://example.0x1/",
    ],
)
def test_a_number_that_a_resolver_would_read_its_own_way_is_refused(url: str) -> None:
    """SCR-01, T-30: only four decimal numbers are an IPv4 address here, so no resolver gets to guess."""
    with pytest.raises(InvalidRequestError, match="not a valid IP address"):
        PLAIN.normalize_url(url)


@pytest.mark.parametrize(
    "address",
    [
        "93.184.216.34",
        "8.8.8.8",
        "1.1.1.1",
        "2606:4700:4700::1111",
        "::ffff:8.8.8.8",
        "64:ff9b::808:808",
        "2606:4700::5efe:808:808",  # ISATAP of a public address
        "2606:4700::200:5efe:808:808",
    ],
)
def test_a_public_address_is_public(address: str) -> None:
    assert is_public_address(address)


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.255.255.255",
        "169.254.169.254",
        "100.100.100.200",
        "168.63.129.16",
        "192.0.0.1",
        "::ffff:192.0.0.192",  # Oracle's metadata address, mapped
        "2606:4700::5efe:a00:1",  # ISATAP of 10.0.0.1
        "2606:4700::200:5efe:7f00:1",
        "2606:4700:1:2:0:5efe:c0a8:1",
        "192.0.0.192",
        "198.18.0.1",
        "203.0.113.7",
        "224.0.0.1",
        "239.255.255.250",
        "240.0.0.1",
        "::1",
        "::ffff:10.0.0.1",
        "::7f00:1",
        "::ffff:0:7f00:1",
        "64:ff9b::a00:1",
        "64:ff9b:1::808:808",
        "100::1",
        "2001:db8::1",
        "2002:a00:1::",
        "3fff::1",
        "4000::1",
        "5f00::1",
        "fc00::1",
        "fe80::1",
        "fe80::1%4",
        "fec0::1",
        "ff0e::1",
        "2606:4700:4700::1111%en0",
        "not an address",
        "",
    ],
)
def test_every_other_address_is_not_public(address: str) -> None:
    """SCR-01: what is not global, multicast, and IPv6 that leads to an IPv4 address inside a network."""
    assert not is_public_address(address)


def test_an_ipv4_address_inside_ipv6_is_judged_whatever_the_tables_say(monkeypatch: pytest.MonkeyPatch) -> None:
    """SCR-01: 6to4 and Teredo lead to the IPv4 address they carry, even if ``ipaddress`` came to call them global."""
    monkeypatch.setattr(ipaddress.IPv6Address, "is_global", property(lambda _self: True))

    assert not is_public_address("2002:a00:1::")  # 6to4 of 10.0.0.1
    assert not is_public_address("2002:a9fe:a9fe::")  # 6to4 of 169.254.169.254
    assert not is_public_address("2001:0:808:808:8000:63bf:80ff:fffe")  # Teredo, its client is 127.0.0.1
    assert not is_public_address("2001:0:a00:1:8000:63bf:f7f7:f7f7")  # Teredo, its server is 10.0.0.1
    assert is_public_address("2002:808:808::")


def test_the_metadata_address_of_the_ietf_block_is_refused_whatever_the_tables_say(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SCR-01: Python 3.12.0 to 3.12.3 call 192.0.0.192 global."""
    monkeypatch.setattr(ipaddress.IPv4Address, "is_global", property(lambda _self: True))

    assert not is_public_address("192.0.0.192")


# IANA's special-purpose address registries (read 2026-12-25), with multicast and Azure's host. For each block, whether
# its first and its last address are public, then whether the address just before it and the one just after it are.
# Written out, so that no table of the interpreter's decides what this test expects.
_BLOCKS = [
    ("0.0.0.0/8", False, None, True),
    ("10.0.0.0/8", False, True, True),
    ("100.64.0.0/10", False, True, True),
    ("127.0.0.0/8", False, True, True),
    ("168.63.129.16/32", False, True, True),
    ("169.254.0.0/16", False, True, True),
    ("172.16.0.0/12", False, True, True),
    ("192.0.0.0/24", False, True, True),  # its own blocks too: /29, .8, .9, .10, .170, .171
    ("192.0.2.0/24", False, True, True),
    ("192.31.196.0/24", True, True, True),  # AS112: globally reachable
    ("192.52.193.0/24", True, True, True),  # AMT: globally reachable
    ("192.88.99.0/24", False, True, True),
    ("192.168.0.0/16", False, True, True),
    ("192.175.48.0/24", True, True, True),  # AS112: globally reachable
    ("198.18.0.0/15", False, True, True),
    ("198.51.100.0/24", False, True, True),
    ("203.0.113.0/24", False, True, True),
    ("224.0.0.0/4", False, True, False),  # multicast; 240.0.0.0/4 follows it
    ("240.0.0.0/4", False, False, None),
    ("::/128", False, None, False),
    ("::1/128", False, False, False),
    ("64:ff9b::/96", False, False, False),  # its first and last carry 0.0.0.0 and 255.255.255.255
    ("64:ff9b:1::/48", False, False, False),
    ("100::/64", False, False, False),
    ("100:0:0:1::/64", False, False, False),
    ("2000::/3", True, False, False),  # global unicast, the one part of IPv6 where an address can be public
    ("2001::/23", False, True, True),  # its own blocks too: Teredo, 2001:2::/48 and the anycast services
    ("2001:db8::/32", False, True, True),
    ("2002::/16", False, True, True),  # 6to4: its first and last carry 0.0.0.0 and 255.255.255.255
    ("2620:4f:8000::/48", True, True, True),  # AS112: globally reachable
    ("3fff::/20", False, True, True),
    ("5f00::/16", False, False, False),
    ("fc00::/7", False, False, False),
    ("fe80::/10", False, False, False),
    ("fec0::/10", False, False, False),
    ("ff00::/8", False, False, None),
]
_INSIDE_THE_IETF_BLOCKS = [
    *("192.0.0.0", "192.0.0.7", "192.0.0.8", "192.0.0.9", "192.0.0.10", "192.0.0.170", "192.0.0.171", "192.0.0.192"),
    *("192.88.99.1", "192.88.99.2"),
    *("2001::1", "2001:1::1", "2001:1::2", "2001:1::3", "2001:2::1", "2001:3::1", "2001:4:112::1", "2001:10::1"),
    *("2001:20::1", "2001:30::1", "2001:1ff::1"),
]
_JUDGEMENTS = (
    "is_global",
    "is_private",
    "is_multicast",
    "is_reserved",
    "is_loopback",
    "is_link_local",
    "is_unspecified",
    "is_site_local",
)


@pytest.fixture(params=["as it is", "saying yes to everything", "saying no to everything"])
def any_interpreter(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """``ipaddress`` as this Python has it, and as one that judges every address one way. Its tables differ between
    patch releases, so no verdict may rest on them."""
    if request.param == "as it is":
        return
    answer = request.param == "saying yes to everything"
    for kind in (ipaddress.IPv4Address, ipaddress.IPv6Address):
        for judgement in _JUDGEMENTS:
            if hasattr(kind, judgement):
                monkeypatch.setattr(kind, judgement, property(lambda _self, answer=answer: answer))


@pytest.mark.parametrize(("block", "inside", "before", "after"), _BLOCKS, ids=[row[0] for row in _BLOCKS])
def test_the_verdict_on_a_block_and_its_neighbours_is_the_same_on_every_python(
    any_interpreter: None, block: str, inside: bool, before: bool | None, after: bool | None
) -> None:
    """SCR-01: the first and last address of each block of the registries, and the one on either side."""
    network = ipaddress.ip_network(block)
    first, last = network.network_address, network.broadcast_address

    assert (is_public_address(str(first)), is_public_address(str(last))) == (inside, inside)
    if before is not None:
        assert is_public_address(str(first - 1)) is before, first - 1
    if after is not None:
        assert is_public_address(str(last + 1)) is after, last + 1


@pytest.mark.parametrize("address", _INSIDE_THE_IETF_BLOCKS)
def test_what_is_inside_the_ietfs_blocks_is_refused_on_every_python(any_interpreter: None, address: str) -> None:
    """SCR-01: the anycast services and identifiers there, which some registry entries call reachable, are no web
    server."""
    assert not is_public_address(address)


@pytest.mark.parametrize(
    ("address", "public"),
    [
        ("::ffff:8.8.8.8", True),
        ("::ffff:10.0.0.1", False),
        ("64:ff9b::808:808", True),
        ("64:ff9b::a00:1", False),
        ("2002:808:808::1", True),  # 6to4 of 8.8.8.8
        ("2002:c612:1::1", False),  # 6to4 of 198.18.0.1
        ("2606:4700::5efe:808:808", True),  # ISATAP of 8.8.8.8
        ("2606:4700::5efe:c058:6301", False),  # ISATAP of 192.88.99.1
    ],
)
def test_an_address_that_carries_an_ipv4_one_is_judged_by_it_on_every_python(
    any_interpreter: None, address: str, public: bool
) -> None:
    assert is_public_address(address) is public


def test_the_system_resolver_gives_the_addresses_of_a_name() -> None:
    assert "127.0.0.1" in resolve_host("localhost", 80)


@pytest.mark.parametrize("user_agent", ["", "   ", "Reader/1.0\r\nCookie: a=b"])
def test_a_user_agent_that_could_break_a_header_is_refused_at_once(user_agent: str) -> None:
    with pytest.raises(ValueError, match="user agent"):
        PublicHttp(user_agent)


def test_a_user_agent_with_blanks_around_it_is_sent_without_them() -> None:
    """A value pasted into a settings page often ends in a blank, which a header's value cannot."""
    with one_site() as site:
        names = Names({"site.test": ["127.0.0.1"]})
        http = PublicHttp(" TestReader/1.0 ", check=loopback_allowed, resolve=names, ports={"http": site.port})
        assert get(http, "http://site.test/").status == 200
    assert site.requests[0].headers["user-agent"] == "TestReader/1.0"


# --------------------------------------------------------------------------------------------- the address connected to


def test_the_default_check_refuses_the_loopback_server() -> None:
    """SCR-01: the servers of these tests are reachable only because a test says so."""
    with one_site() as site:
        ports = {"http": site.port, "https": 443}
        literal = PublicHttp(USER_AGENT, ports=ports)
        by_name = PublicHttp(USER_AGENT, ports=ports, resolve=Names({"site.test": ["127.0.0.1"]}))

        with pytest.raises(InvalidRequestError, match="public"):
            get(literal, f"http://127.0.0.1:{site.port}/")
        with pytest.raises(InvalidRequestError, match="public"):
            get(by_name, "http://site.test/")

    assert site.connections == 0


@pytest.mark.parametrize("answers", [["10.0.0.1", "127.0.0.1"], ["127.0.0.1", "10.0.0.1"], ["127.0.0.1", "::1"]])
def test_a_name_with_one_address_that_is_not_public_is_refused(answers: list[str]) -> None:
    """SCR-01: one private address among public ones refuses the name, whichever comes first."""
    with one_site() as site, pytest.raises(InvalidRequestError, match="public"):
        get(client(Names({"site.test": answers}), http=site), "http://site.test/")

    assert site.connections == 0


def test_the_address_that_was_checked_is_the_address_connected_to(monkeypatch: pytest.MonkeyPatch) -> None:
    """SCR-01, T-30 (DNS rebinding): the name is looked up once, and nothing looks it up again to connect."""
    looked_up: list[object] = []
    real = socket.getaddrinfo

    def recorded(host, *args, **kwargs):
        looked_up.append(host)
        return real(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", recorded)
    names = Names({"site.test": [["127.0.0.1"], ["10.0.0.1"]]})

    with one_site() as site:
        assert get(client(names, http=site), "http://site.test/").status == 200

    assert names.calls == ["site.test"]
    assert "site.test" not in looked_up


def test_a_name_that_answers_differently_on_a_later_hop_is_checked_again() -> None:
    """SCR-01: a redirect back to the same name is a new lookup, and the new addresses are checked too."""
    names = Names({"site.test": [["127.0.0.1"], ["169.254.169.254"]]})

    with one_site(lambda _seen: redirect("/again")) as site, pytest.raises(InvalidRequestError, match="public"):
        get(client(names, http=site), "http://site.test/")

    assert len(site.requests) == 1


def test_the_next_checked_address_is_tried_when_one_does_not_answer() -> None:
    names = Names({"site.test": ["::1", "127.0.0.1"]})

    with one_site() as site:
        http = client(names, http=site, check=lambda address: address == "::1" or loopback_allowed(address))

        assert get(http, "http://site.test/").status == 200


def test_one_request_tries_only_so_many_addresses_of_a_name(monkeypatch: pytest.MonkeyPatch) -> None:
    """A name answers with as many addresses as its owner likes, thousands of them, and each one tried is a packet
    sent to somebody: one request is not turned into a sweep of them."""
    tried: list[str] = []

    class Refused:
        def connect_tcp(self, host: str, port: int, timeout: float | None = None) -> None:
            tried.append(host)
            raise httpcore.ConnectError("refused")

    monkeypatch.setattr(public_http.httpcore, "SyncBackend", Refused)
    many = [f"93.184.{third}.{fourth}" for third in range(4) for fourth in range(1, 251)]
    http = client(Names({"site.test": many}))

    with pytest.raises(DependencyUnavailableError, match="reached"):
        get(http, "http://site.test/")

    assert tried == many[:16]


@pytest.mark.parametrize("answers", [[], ["fe80::1%4"], ["not an address"]])
def test_an_answer_of_the_resolver_that_names_no_public_address_is_refused(answers: list[str]) -> None:
    with pytest.raises(InvalidRequestError, match="public"):
        get(client(Names({"site.test": answers})), "http://site.test/")


def test_a_name_that_does_not_exist_is_the_callers_mistake() -> None:
    with pytest.raises(InvalidRequestError, match="public"):
        get(client(Names({})), "http://nowhere.test/")


@pytest.mark.parametrize(
    "failure",
    [
        socket.gaierror(socket.EAI_AGAIN, "try again"),
        socket.gaierror(socket.EAI_FAIL, "the resolver failed"),
        socket.gaierror(socket.EAI_MEMORY, "out of memory"),
        OSError(errno.EMFILE, "Too many open files"),  # what ``getaddrinfo`` raises for EAI_SYSTEM
    ],
    ids=["again", "failed", "memory", "system"],
)
def test_a_resolver_that_cannot_answer_is_a_failure_to_try_again(failure: OSError) -> None:
    """SCR-01: a failure on our side of the lookup is not the caller's mistake, and says nothing about the address."""

    def unwell(host: str, port: int) -> list[str]:
        raise failure

    with pytest.raises(DependencyUnavailableError, match="looked up"):
        get(PublicHttp(USER_AGENT, resolve=unwell), "http://site.test/")


@pytest.mark.parametrize(
    "failure",
    [socket.gaierror(socket.EAI_NONAME, "no such name"), UnicodeError("label empty or too long")],
    ids=["no such name", "a name that cannot be encoded"],
)
def test_a_name_that_leads_nowhere_is_the_callers_mistake(failure: Exception) -> None:
    def refused(host: str, port: int) -> list[str]:
        raise failure

    with pytest.raises(InvalidRequestError, match="public"):
        get(PublicHttp(USER_AGENT, resolve=refused), "http://site.test/")


def test_a_lookup_that_hangs_is_cut_by_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    places = threading.BoundedSemaphore(1)
    monkeypatch.setattr(public_http, "_LOOKUPS", places)  # its own, so the lookup left behind touches no other test
    over, looked_up = threading.Event(), threading.Event()

    def slow(host: str, port: int) -> list[str]:
        over.wait(30)
        looked_up.set()
        return ["93.184.216.34"]

    try:
        with pytest.raises(DependencyUnavailableError, match="in time"):
            get(PublicHttp(USER_AGENT, resolve=slow), "http://site.test/", deadline=0.2)

        assert not looked_up.is_set()  # the call did not wait for the lookup to come back
    finally:
        over.set()

    assert places.acquire(timeout=AMPLE_SECONDS)  # the lookup left behind gave its place back


def test_a_lookup_whose_thread_cannot_start_gives_its_place_back(monkeypatch: pytest.MonkeyPatch) -> None:
    """A place that is not given back is gone until the process ends: every later lookup would wait for it."""

    class NoThread:
        def __init__(self, **_options: object) -> None:
            pass

        def start(self) -> None:
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr(public_http, "_LOOKUPS", threading.BoundedSemaphore(1))
    http = PublicHttp(USER_AGENT, resolve=Names({"site.test": ["93.184.216.34"]}))
    with monkeypatch.context() as crowded:
        crowded.setattr(public_http, "threading", SimpleNamespace(Thread=NoThread))
        with pytest.raises(RuntimeError, match="new thread"):
            http.verify_public("http://site.test/", deadline_seconds=AMPLE_SECONDS)

    assert http.verify_public("http://site.test/", deadline_seconds=AMPLE_SECONDS) == "http://site.test/"


def test_the_address_can_be_checked_without_requesting_it() -> None:
    """SCR-05: the check a URL passes before it is handed to a third party that fetches it."""
    with one_site() as site:
        http = known(site)

        assert http.verify_public("HTTP://Site.Test", deadline_seconds=AMPLE_SECONDS) == "http://site.test/"
        with pytest.raises(InvalidRequestError, match="public"):
            client(Names({"site.test": ["10.0.0.1"]})).verify_public(
                "http://site.test/", deadline_seconds=AMPLE_SECONDS
            )

    assert site.connections == 0


# ---------------------------------------------------------------------------------------------------------- the request


def test_the_request_carries_no_cookie_credential_or_referrer() -> None:
    """SCR-02: exactly these headers."""

    def respond(seen):
        if seen.path == "/a":
            return reply(302, headers=[("Location", "/b?c=1"), ("Set-Cookie", "session=1; Path=/")])
        return OK

    with one_site(respond) as site:
        get(known(site), "http://site.test/a")

    assert [(seen.method, seen.target) for seen in site.requests] == [("GET", "/a"), ("GET", "/b?c=1")]
    for seen in site.requests:
        assert seen.headers == {
            "host": "site.test",
            "user-agent": USER_AGENT,
            "accept": "text/html",
            "accept-encoding": "gzip, deflate",
            "connection": "close",
        }


def test_a_proxy_from_the_environment_is_not_used(monkeypatch: pytest.MonkeyPatch) -> None:
    """SCR-02: a proxy would look the name up again, where no check can see it."""
    with one_site() as proxy, one_site() as site:
        for variable in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
            monkeypatch.setenv(variable, f"http://127.0.0.1:{proxy.port}")

        assert get(known(site), "http://site.test/").status == 200

    assert proxy.connections == 0
    assert len(site.requests) == 1


def test_the_answer_is_given_as_it_came() -> None:
    answer = reply(404, b"gone", headers=[("X-One", "a"), ("X-One", "b")])

    with one_site(lambda _seen: answer) as site:
        page = get(known(site), "http://site.test/x?y=1")

    assert (page.url, page.status, page.body, page.truncated) == ("http://site.test/x?y=1", 404, b"gone", False)
    assert page.headers["x-one"] == "a, b"
    assert page.headers["content-type"] == "text/html; charset=utf-8"


# --------------------------------------------------------------------------------------------------------- redirects


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_a_redirect_is_followed(status: int) -> None:
    def respond(seen):
        return redirect("../c", status) if seen.path == "/a/b" else OK

    with one_site(respond) as site:
        page = get(known(site), "http://site.test/a/b")

    assert page.url == "http://site.test/c"
    assert [seen.path for seen in site.requests] == ["/a/b", "/c"]


def test_a_redirect_from_http_to_https_is_followed() -> None:
    authority = Authority()
    with (
        web_server(lambda _seen: OK, tls=authority.server_context("site.test")) as secure,
        one_site(lambda _seen: redirect("https://site.test/there")) as plain,
    ):
        http = known(plain, https=secure, trust=authority.client_context())

        assert get(http, "http://site.test/").url == "https://site.test/there"


def test_a_redirect_from_https_to_http_is_refused() -> None:
    """SCR-01: a page asked for over TLS is never read without it."""
    authority = Authority()
    with (
        one_site() as plain,
        web_server(lambda _seen: redirect("http://site.test/"), tls=authority.server_context("site.test")) as secure,
    ):
        http = known(plain, https=secure, trust=authority.client_context())

        with pytest.raises(InvalidRequestError, match="from https to http"):
            get(http, "https://site.test/")

    assert plain.connections == 0


@pytest.mark.parametrize(
    ("location", "says"),
    [
        ("http://127.0.0.2/", "public"),
        ("http://169.254.169.254/latest/meta-data/", "public"),
        ("http://[::ffff:127.0.0.1]/", "public"),
        ("//localhost/", "public"),
        ("http://inside.test/", "public"),
        ("http://user@site.test/", "user name or password"),
        ("http://site.test:8080/", "port"),
        ("ftp://site.test/", "http and https"),
        ("file:///etc/passwd", "http and https"),
        ("javascript:alert(1)", "http and https"),
        ("http://[", "not a valid"),
    ],
)
def test_a_redirect_passes_the_same_checks_as_the_address_given(location: str, says: str) -> None:
    """SCR-01, T-30: a public page cannot send the API anywhere the caller could not."""
    names = Names({"site.test": ["127.0.0.1"], "inside.test": ["10.0.0.1"]})

    with (
        one_site(lambda _seen: redirect(location)) as site,
        pytest.raises(InvalidRequestError, match=says),
    ):
        get(client(names, http=site), "http://site.test/")

    assert site.connections == 1


def test_a_redirect_with_spaces_or_letters_beyond_ascii_is_followed_in_its_encoded_form() -> None:
    def respond(seen):
        return redirect("/a b/ü") if seen.path == "/" else OK

    with one_site(respond) as site:
        assert get(known(site), "http://site.test/").url == "http://site.test/a%20b/%C3%BC"


def test_five_redirects_are_followed_and_a_sixth_is_not() -> None:
    """SCR-01: at most five."""

    def respond(seen):
        step = int(seen.path[1:] or 0)
        return redirect(f"/{step + 1}") if step < last else OK

    with one_site(respond) as site:
        last = MAX_REDIRECTS
        assert get(known(site), "http://site.test/").url == f"http://site.test/{MAX_REDIRECTS}"
        site.requests.clear()
        last = MAX_REDIRECTS + 1
        with pytest.raises(InvalidRequestError, match="too many times"):
            get(known(site), "http://site.test/")

    assert MAX_REDIRECTS == 5
    assert len(site.requests) == MAX_REDIRECTS + 1


def test_a_redirect_status_without_a_location_is_an_answer() -> None:
    with one_site(lambda _seen: reply(302)) as site:
        assert get(known(site), "http://site.test/").status == 302


def test_each_hop_can_be_refused_before_it_is_requested() -> None:
    """SCR-03: where the robots rules of every site on the way are read."""
    asked: list[tuple[str, float]] = []

    def before(url: str, seconds_left: float) -> None:
        asked.append((url, seconds_left))
        if url.endswith("/b"):
            raise InvalidRequestError("no")

    with one_site(lambda _seen: redirect("/b")) as site, pytest.raises(InvalidRequestError, match=r"^no$"):
        known(site).get(
            "http://site.test/a", accept="*/*", max_bytes=10, deadline_seconds=AMPLE_SECONDS, before_request=before
        )

    assert [url for url, _left in asked] == ["http://site.test/a", "http://site.test/b"]
    assert all(0 < left <= AMPLE_SECONDS for _url, left in asked)
    assert [seen.path for seen in site.requests] == ["/a"]


# ---------------------------------------------------------------------------------------------------------- deadline


@pytest.mark.parametrize(
    "answer",
    [
        lambda: drip(b"HTTP/1.1 200 OK\r\nX-Slow: ", b"a"),
        lambda: drip(b"HTTP/1.1 200 OK\r\nContent-Length: 5000\r\n\r\n", b"a"),
        lambda: drip(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n", b"1\r\na\r\n"),
        lambda: drip(b"", b"HTTP/1.1 100 Continue\r\n\r\n"),
        lambda: drip(b"", b"", every=1.0),
    ],
    ids=["headers", "body", "chunks", "endless 100 Continue", "silence"],
)
def test_an_answer_that_drips_is_cut_by_the_deadline(answer, monkeypatch: pytest.MonkeyPatch) -> None:
    """SCR-02: one deadline over everything, however often a few bytes arrive."""
    waits = socket_waits(monkeypatch)
    with one_site(lambda _seen: answer()) as site, pytest.raises(DependencyUnavailableError, match="in time"):
        get(known(site), "http://site.test/", deadline=0.4)

    assert waits
    assert max(waits) <= 0.4 + 1e-6  # no operation on the socket was allowed past the deadline


def test_a_body_that_drips_over_tls_is_cut_by_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    authority = Authority()
    waits = socket_waits(monkeypatch)
    with web_server(
        lambda _seen: drip(b"HTTP/1.1 200 OK\r\nContent-Length: 5000\r\n\r\n", b"a"),
        tls=authority.server_context("site.test"),
    ) as secure:
        http = client(Names({"site.test": ["127.0.0.1"]}), https=secure, trust=authority.client_context())
        with pytest.raises(DependencyUnavailableError, match="in time"):
            get(http, "https://site.test/", deadline=0.4)

    assert waits
    assert max(waits) <= 0.4 + 1e-6


def test_a_tls_handshake_that_never_comes_is_cut_by_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    waits = socket_waits(monkeypatch)
    with one_site(lambda _seen: b"") as silent:  # a plain server: it waits for headers that TLS never sends
        http = client(Names({"site.test": ["127.0.0.1"]}), https=silent)
        with pytest.raises(DependencyUnavailableError, match="in time"):
            get(http, "https://site.test/", deadline=0.3)

    assert waits
    assert max(waits) <= 0.3 + 1e-6


def test_a_body_that_the_site_takes_a_little_at_a_time_is_cut_by_the_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SCR-02: the one deadline holds for what is sent, too, however often the site takes a few bytes of it. By a
    clock that the site moves once a part of the body has arrived, so that the deadline passes in the middle of it."""
    clock = StandingClock()
    monkeypatch.setattr(public_http, "time", clock)
    taken: list[int] = []
    with socket.create_server(("127.0.0.1", 0)) as listener:

        def take() -> None:
            connection, _address = listener.accept()
            with connection:
                total = 0
                with suppress(ConnectionResetError):
                    while piece := connection.recv(200_000):
                        total += len(piece)
                        if total > 1_000_000 >= total - len(piece):
                            clock.advance(AMPLE_SECONDS + 1)
                taken.append(total)

        site = threading.Thread(target=take, daemon=True)
        site.start()
        with pytest.raises(TooSlowError):
            known(Site(port=listener.getsockname()[1])).send(
                "http://site.test/", body=b"a" * 40_000_000, headers={}, deadline_seconds=AMPLE_SECONDS
            )
        site.join(AMPLE_SECONDS)

    # What had arrived when the deadline passed, and what was on its way: nothing like the whole body.
    assert taken
    assert 1_000_000 < taken[0] < 20_000_000


def test_the_deadline_covers_every_redirect_together() -> None:
    def respond(seen):
        time.sleep(0.15)
        return redirect(seen.path + "a")

    with one_site(respond) as site, pytest.raises(DependencyUnavailableError, match="in time"):
        get(known(site), "http://site.test/", deadline=0.4)

    assert len(site.requests) < MAX_REDIRECTS


# -------------------------------------------------------------------------------------------------------------- body


def body_of(answer, *, max_bytes: int = 100_000):
    with one_site(lambda _seen: answer) as site:
        return get(known(site), "http://site.test/", max_bytes=max_bytes)


@pytest.mark.parametrize(("length", "truncated"), [(999, False), (1000, False), (1001, True), (50_000, True)])
def test_a_body_stops_at_the_limit_and_says_so(length: int, truncated: bool) -> None:
    """SCR-02: longer is cut, and the answer says so."""
    page = body_of(reply(body=b"a" * length), max_bytes=1000)

    assert page.body == b"a" * min(length, 1000)
    assert page.truncated is truncated


def test_a_chunked_body_is_put_together() -> None:
    answer = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nabc\r\n2\r\nde\r\n0\r\n\r\n"

    assert body_of(answer).body == b"abcde"


def raw_deflate(data: bytes) -> bytes:
    squeeze = zlib.compressobj(wbits=-zlib.MAX_WBITS)
    return squeeze.compress(data) + squeeze.flush()


TEXT = b"the quick brown fox " * 500


@pytest.mark.parametrize(
    ("encoding", "compressed"),
    [
        ("gzip", gzip.compress(TEXT)),
        ("x-gzip", gzip.compress(TEXT)),
        ("GZip", gzip.compress(TEXT)),
        ("gzip", gzip.compress(TEXT[:4000]) + gzip.compress(TEXT[4000:])),  # two members, as gzip allows
        ("gzip", gzip.compress(TEXT) + b"\x00" * 64),  # padding after the last member, which browsers ignore too
        ("deflate", zlib.compress(TEXT)),
        ("deflate", raw_deflate(TEXT)),  # without the zlib header, which some servers send
        ("identity", TEXT),
    ],
    ids=["gzip", "x-gzip", "case", "two members", "padding", "deflate", "raw deflate", "identity"],
)
def test_a_compressed_body_is_decompressed(encoding: str, compressed: bytes) -> None:
    page = body_of(reply(body=compressed, headers=[("Content-Encoding", encoding)]))

    assert page.body == TEXT
    assert page.truncated is False


@pytest.mark.parametrize(("encoding", "squeeze"), [("gzip", gzip.compress), ("deflate", zlib.compress)])
def test_a_compression_bomb_stops_at_the_limit_without_growing(encoding: str, squeeze) -> None:
    """SCR-02, T-30: 64 MiB in 64 KiB is decompressed in bounded steps and stops at the limit."""
    bomb = squeeze(bytes(64 * 1024 * 1024))
    with one_site(lambda _seen: reply(body=bomb, headers=[("Content-Encoding", encoding)])) as site:
        http = known(site)
        tracemalloc.start()
        try:
            page = get(http, "http://site.test/", max_bytes=100_000)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

    assert page.body == bytes(100_000)
    assert page.truncated is True
    assert peak < 4 * 1024 * 1024, "the whole body was decompressed before the limit was applied"


def endless(header: bytes, piece: bytes):
    yield header
    while True:
        yield piece


@pytest.mark.parametrize(
    "answer",
    [
        # Each is a stream that produces no bytes for ever, so only a limit on what is read can end it.
        lambda: endless(
            b"HTTP/1.1 200 OK\r\nContent-Encoding: deflate\r\n\r\n\x78\x9c", b"\x00\x00\x00\xff\xff" * 4000
        ),
        lambda: endless(b"HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\n\r\n", gzip.compress(b"") * 1000),
    ],
    ids=["empty deflate blocks", "empty gzip members"],
)
def test_compressed_data_that_yields_nothing_is_not_read_for_ever(answer) -> None:
    """SCR-02: what is read is bounded too, not only what comes out. (With no such bound the deadline would end it,
    with an error rather than a page.)"""
    page = body_of(answer(), max_bytes=20_000)

    assert (page.body, page.truncated) == (b"", True)


@pytest.mark.parametrize("encoding", ["br", "zstd", "compress", "gzip, gzip", "gzip, br", "nonsense"])
def test_an_encoding_that_was_not_offered_is_refused(encoding: str) -> None:
    with pytest.raises(DependencyUnavailableError, match="cannot be read"):
        body_of(reply(body=gzip.compress(b"x"), headers=[("Content-Encoding", encoding)]))


@pytest.mark.parametrize("encoding", ["gzip", "deflate"])
def test_a_broken_compressed_body_is_refused(encoding: str) -> None:
    with pytest.raises(DependencyUnavailableError, match="cannot be read"):
        body_of(reply(body=b"\x1f\x8b this is not compressed", headers=[("Content-Encoding", encoding)]))


def test_a_compressed_body_that_ends_early_says_it_is_not_whole() -> None:
    page = body_of(reply(body=gzip.compress(TEXT)[:-20], headers=[("Content-Encoding", "gzip")]))

    assert page.truncated is True
    assert TEXT.startswith(page.body)


def test_an_empty_compressed_body_is_empty() -> None:
    page = body_of(reply(204, headers=[("Content-Encoding", "gzip")]))

    assert (page.body, page.truncated) == (b"", False)


@pytest.mark.parametrize("length", [100, 10**15])
def test_a_content_length_longer_than_the_body_is_refused(length: int) -> None:
    """SCR-02: a length is never believed, neither to reserve memory nor to call a short body whole."""
    with pytest.raises(DependencyUnavailableError, match="cannot be read"):
        body_of(reply(body=b"short", length=length))


def test_a_content_length_shorter_than_the_body_ends_the_body_there() -> None:
    assert body_of(reply(body=b"abcdef", length=3)).body == b"abc"


@pytest.mark.parametrize(
    "answer",
    [
        b"HTTP/1.1 200 OK\r\nX-Big: " + b"a" * 200_000 + b"\r\n\r\n",
        b"HTTP/1.1 200 OK\r\n" + b"X-Many: a\r\n" * 20_000 + b"\r\n",
        b"SSH-2.0-OpenSSH_9.9\r\n",
        b"HTTP/1.1 200 OK\r\nContent-Length: 1, 2\r\n\r\n",
        b"",
    ],
    ids=["a huge header", "a header block without end", "not HTTP", "two lengths", "nothing"],
)
def test_an_answer_that_is_not_http_is_refused(answer: bytes) -> None:
    with pytest.raises(DependencyUnavailableError, match="cannot be read"):
        body_of(answer)


def test_a_site_that_cannot_be_connected_to_says_so() -> None:
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
    http = PublicHttp(
        USER_AGENT, check=loopback_allowed, resolve=Names({"site.test": ["127.0.0.1"]}), ports={"http": port}
    )

    with pytest.raises(DependencyUnavailableError, match="could not be reached"):
        get(http, "http://site.test/")


def test_no_error_names_the_address_it_was_about() -> None:
    """SCR-07: an error reaches logs and the error tracker, so it names neither address nor content."""
    names = Names({"site.test": ["127.0.0.1"], "private.test": ["10.1.2.3"]})
    messages = []
    with one_site(lambda _seen: b"not http") as site:
        http = client(names, http=site)
        for url in ("http://site.test/secret-path", "http://private.test/secret-path", "http://gone.test/secret-path"):
            with pytest.raises((InvalidRequestError, DependencyUnavailableError)) as raised:
                get(http, url)
            messages.append(raised.value.public_message)
            assert raised.value.__cause__ is None
            assert raised.value.__suppress_context__ or raised.value.__context__ is None

    for message in messages:
        assert "secret" not in message
        assert ".test" not in message
        assert "10.1.2.3" not in message


# --------------------------------------------------------------------------------------------------------------- TLS


def test_the_certificate_is_checked_against_the_host_name() -> None:
    """SCR-01: TLS still knows the host by its name, though the connection was made to a checked address."""
    authority = Authority()
    with web_server(lambda _seen: OK, tls=authority.server_context("site.test")) as secure:
        http = client(Names({"site.test": ["127.0.0.1"]}), https=secure, trust=authority.client_context())

        assert get(http, "https://site.test/").body == b"<p>ok</p>"

    assert secure.server_names == ["site.test"]
    assert secure.requests[0].headers["host"] == "site.test"


def test_the_trusted_certificates_are_loaded_once_not_for_every_request(monkeypatch: pytest.MonkeyPatch) -> None:
    """Loading them takes some 10 ms of processor: a client, not each of its requests, pays for it."""
    authority = Authority()
    made: list[ssl.SSLContext] = []

    def trusted() -> ssl.SSLContext:
        made.append(authority.client_context())
        return made[-1]

    monkeypatch.setattr(public_http.httpcore, "default_ssl_context", trusted)
    with web_server(lambda _seen: OK, tls=authority.server_context("site.test")) as secure:
        http = client(Names({"site.test": ["127.0.0.1"]}), https=secure)

        assert [get(http, "https://site.test/").status for _ in range(3)] == [200, 200, 200]

    assert len(made) == 1


@pytest.mark.parametrize("trusted", [True, False], ids=["a certificate for another host", "an unknown authority"])
def test_a_certificate_that_does_not_prove_the_host_is_refused(trusted: bool) -> None:
    authority = Authority()
    served = authority.server_context("other.test" if trusted else "site.test")
    with web_server(lambda _seen: OK, tls=served) as secure:
        http = client(
            Names({"site.test": ["127.0.0.1"]}),
            https=secure,
            trust=authority.client_context() if trusted else None,
        )

        with pytest.raises(DependencyUnavailableError, match="certificate"):
            get(http, "https://site.test/")

    assert secure.requests == []
