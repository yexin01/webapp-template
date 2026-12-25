"""Where a key or a caller's words may be sent (``kernel.infrastructure.provider_address``): ``https`` anywhere,
``http`` only to this machine, decided the same on every Python release."""

from __future__ import annotations

import pytest

from app.kernel.infrastructure.provider_address import is_this_machine, may_be_sent, trust_env_for

# What may be sent where: the settings and the adapter of each provider's address are held to it. The rule decides each case itself. Three kinds are answered differently by the interpreters this runs on: of an IPv4
# address written as an IPv6 one, ``is_loopback`` says False before Python 3.12.4 and True since; an address with a
# bracket outside its place has the host ``::1`` to ``urlsplit`` up to 3.12.7 at least and is an error to 3.12.13; and
# a space before an address is dropped by ``urlsplit`` since 3.11.4 and makes it no address before.
TAKEN_ADDRESSES = [
    "https://api.internal.example",
    "https://api.internal.example:8443/v1",
    "HTTPS://Api.Internal.Example/v1",
    "https://10.0.0.5",
    "http://127.0.0.1:7997",
    "http://127.255.255.254:7997",  # all of 127.0.0.0/8
    "http://localhost:7997/v1",
    "HTTP://LOCALHOST:7997",  # a scheme and a host have no case
    "http://LocalHost",
    "http://[::1]:7997",
    "http://[0:0:0:0:0:0:0:1]:7997",  # ::1 written in full
]
REFUSED_ADDRESSES = {
    "another machine by its address": "http://10.0.0.5:7997",
    "another machine of a home network": "http://192.168.1.20",
    "another machine by its name": "http://api.internal.example",
    "a public name": "http://example.com/v1",
    "every address of this machine": "http://0.0.0.0:7997",
    "localhost with a trailing dot": "http://localhost.:7997",
    "an address with a trailing dot": "http://127.0.0.1.:7997",
    "a name that only starts like localhost": "http://localhost.example.com",
    "an IPv4 address written as an IPv6 one": "http://[::ffff:127.0.0.1]:7997",
    "the same in hexadecimal": "http://[::ffff:7f00:1]:7997",
    "the loopback with a zone": "http://[::1%25lo0]:7997",
    "a bracket before a name": "http://[::1].example.com:7997",
    "a bracket after a name": "http://prefix[::1]:7997",
    "a bracket before a name over https": "https://[::1].example.com",
    "a user name": "http://someone@127.0.0.1:7997",
    "a user name over https": "https://someone@api.internal.example",
    "an address after a user name that looks like one": "http://127.0.0.1@10.0.0.5:7997",
    "a port that is no number": "http://127.0.0.1:port",
    "a port written with a zero before it": "http://127.0.0.1:07997",
    "an empty port": "http://127.0.0.1:",
    "a port out of range": "http://127.0.0.1:70000",
    "no host": "http://:7997",
    "another scheme": "ftp://127.0.0.1",
    "no scheme": "127.0.0.1:7997",
    "a name and a port without a scheme": "localhost:7997",
    "nothing": "",
    # What urlsplit drops or keeps differently from one release to another, refused before it is asked.
    "a space before the address": " http://127.0.0.1:7997",
    "a space before an https address": " https://api.internal.example",
    "a space after the address": "https://api.internal.example ",
    "a tab inside the host": "http://127.0.0.1\t.example.com:7997",
    "a line break inside the host": "https://api.internal\n.example",
    "a line break at the end": "https://api.internal.example\n",
    "a control character": "https://api.internal.example\x00",
    "a name in another script": "https://r\u00e9seau.internal.example",
    "a host in full-width letters": "http://\uff4c\uff4f\uff43\uff41\uff4c\uff48\uff4f\uff53\uff54:7997",
    "a port in other digits": "http://127.0.0.1:\u0667\u0669\u0669\u0667",
    "a query": "https://api.internal.example/v1?key=value",
    "an empty query": "https://api.internal.example?",
    "a fragment": "https://api.internal.example/v1#part",
    "a backslash before a user name": "http://127.0.0.1\\@10.0.0.5:7997",
    # A host that is no address although it has the shape of one: the client that would be built for it refuses it.
    "four numbers that are no IPv4 address": "https://10.0.0.256",
    "an IPv4 address written with zeros": "https://127.000.000.001/v1",
    "a bracketed host that is no IPv6 address": "https://[v1.::1]",
}


@pytest.mark.parametrize("url", TAKEN_ADDRESSES)
def test_https_anywhere_and_http_to_this_machine_are_taken(url: str) -> None:
    assert may_be_sent(url) is True


@pytest.mark.parametrize("url", REFUSED_ADDRESSES.values(), ids=REFUSED_ADDRESSES)
def test_an_address_that_is_not_https_or_this_machine_is_refused(url: str) -> None:
    assert may_be_sent(url) is False


@pytest.mark.parametrize("url", TAKEN_ADDRESSES)
def test_a_setting_that_takes_no_plain_http_takes_https_alone(url: str) -> None:
    assert may_be_sent(url, plain_http=False) is url.lower().startswith("https:")


@pytest.mark.parametrize(
    ("host", "this_machine"),
    [
        ("localhost", True),
        ("127.0.0.1", True),
        ("127.8.9.10", True),
        ("::1", True),
        ("localhost.", False),
        ("::ffff:127.0.0.1", False),
        ("::ffff:7f00:1", False),
        ("::1%lo0", False),
        ("::127.0.0.1", False),
        ("126.255.255.255", False),
        ("128.0.0.1", False),
        ("10.0.0.5", False),
        ("127.1", False),
        ("0177.0.0.1", False),
        ("localhost.localdomain", False),
        ("", False),
    ],
)
def test_which_host_is_this_machine(host: str, this_machine: bool) -> None:
    """Decided by the rule: the name ``localhost``, 127.0.0.0/8, and ``::1`` alone."""
    assert is_this_machine(host) is this_machine


@pytest.mark.parametrize(
    ("url", "read"),
    [("https://a.example", True), ("HTTPS://a.example", True), ("http://127.0.0.1:1", False)],
)
def test_only_an_https_address_reads_the_environments_proxy(url: str, read: bool) -> None:
    """An ``https`` address keeps the operator's proxy, which can only tunnel it."""
    assert trust_env_for(url) is read
