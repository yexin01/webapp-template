"""The one form in which an address from outside is stored, compared, shown and requested (``app.kernel.web_address``):
what a browser, two parsers and a comparison read in the same way."""

from __future__ import annotations

import random
from urllib.parse import urlsplit

import httpx
import pytest

from app.kernel.web_address import MAX_ADDRESS_LENGTH, canonical_host, web_address
from tests.cpu_budget import within


@pytest.mark.parametrize(
    ("written", "address"),
    [
        ("https://example.com", "https://example.com/"),
        ("https://example.com/", "https://example.com/"),
        ("  https://example.com/a \n", "https://example.com/a"),
        ("HTTPS://Example.COM/Case/Stays", "https://example.com/Case/Stays"),
        ("https://example.com./a", "https://example.com/a"),
        ("https://example.com:443/a", "https://example.com/a"),
        ("http://example.com:80/a", "http://example.com/a"),
        ("http://example.com:443/a", "http://example.com:443/a"),
        ("https://example.com:08443/a", "https://example.com:8443/a"),
        ("https://example.com:/a", "https://example.com/a"),
        ("https://example.com?q=1", "https://example.com/?q=1"),
        ("https://example.com/a?", "https://example.com/a"),
        ("https://example.com/a?b=c&d=%20e#part", "https://example.com/a?b=c&d=%20e#part"),
        ("https://example.com/a?b=c?d/e", "https://example.com/a?b=c?d/e"),
        ("https://example.com/a b?c d#e f", "https://example.com/a%20b?c%20d#e%20f"),
        ("https://example.com/caf\u00e9?q=\u00fc", "https://example.com/caf%C3%A9?q=%C3%BC"),
        ("https://example.com/wiki/Foo_(bar)", "https://example.com/wiki/Foo_(bar)"),
        ('https://example.com/"><b>`{|}^[]\\', "https://example.com/%22%3E%3Cb%3E%60%7B%7C%7D%5E%5B%5D%5C"),
        ("https://exam\tple.com/a\nb", "https://example.com/ab"),  # as a browser reads it
        ("https://example.com/a/./b/../c", "https://example.com/a/c"),
        ("https://example.com/../../a", "https://example.com/a"),
        ("https://example.com/a/%2E%2e/b", "https://example.com/b"),
        ("https://example.com/a/..", "https://example.com/"),
        ("https://example.com/a/.", "https://example.com/a/"),
        ("https://example.com//a//b", "https://example.com//a//b"),
        ("https://b\u00fccher.example/a", "https://xn--bcher-kva.example/a"),
        ("https://B\u00dcCHER.example/a", "https://xn--bcher-kva.example/a"),
        ("https://\uff45xample\u3002com/a", "https://example.com/a"),  # full-width forms and an ideographic full stop
        ("https://fa\u00df.example/", "https://xn--fa-hia.example/"),  # not "fass", as browsers have it today
        ("https://93.184.216.34/a", "https://93.184.216.34/a"),
        ("https://[2606:2800:0220:0001::0001]:8443/a", "https://[2606:2800:220:1::1]:8443/a"),
        ("https://my_site.example.com/", "https://my_site.example.com/"),
        ("https://[::ffff:93.184.216.34]/a", "https://[::ffff:5db8:d822]/a"),  # in hexadecimal, as browsers write it
    ],
)
def test_an_address_gets_one_form(written: str, address: str) -> None:
    assert web_address(written) == address
    assert web_address(address) == address


@pytest.mark.parametrize(
    "written",
    [
        "",
        "   ",
        "example.com/a",
        "/a",
        "ftp://example.com/a",
        "javascript:alert(1)",
        "data:text/html,<b>",
        "mailto:someone@example.com",
        "https:/example.com",
        "https:example.com",
        "https://",
        "https:///a",
        "https://user@example.com/",
        "https://user:word@example.com/",
        "https://example.com\\@evil.example/",
        "https://example.com\\.evil.example/",
        "https://ex%61mple.com/",
        "https://exa mple.com/",
        "https://example..com/",
        "https://.example.com/",
        "https://-example.com/",
        "https://example.com:99999/",
        "https://example.com:a/",
        "https://example.com/\x00a",
        "https://example.com/\x1b[31m",
        "https://127.1/",
        "https://0x7f.1/",
        "https://0x7f000001/",
        "https://2130706433/",
        "https://0177.0.0.1/",
        "https://1.2.3.4.5/",
        "https://256.1.1.1/",
        "https://[::1/",
        "https://[fe80::1%25en0]/",
        "https://[1.2.3.4]/",
        "https://[v1.a]/",
        "https://example.com\u2044evil.example/",
        "https://\u2603.example/",
        "https://example.com/\ud800",
        "https://" + "a" * 64 + ".example/",
        "https://" + ".".join(["a" * 60] * 5) + "/",
    ],
)
def test_what_is_no_address_of_the_web_is_refused(written: str) -> None:
    assert web_address(written) is None


def test_the_length_counts_as_written_and_with_the_escapes() -> None:
    start = "https://example.com/"
    assert web_address(start + "a" * (MAX_ADDRESS_LENGTH - len(start))) is not None
    assert web_address(start + "a" * (MAX_ADDRESS_LENGTH - len(start) + 1)) is None
    assert web_address(start + " " * MAX_ADDRESS_LENGTH) is None
    assert web_address(start + "\u00e9" * 400) is None  # six characters each once written out


@pytest.mark.parametrize("hidden", ["\u200b", "\u200d", "\u200e", "\u202e", "\u2060", "\ufe0f", "\ufeff", "\U000e0041"])
def test_nothing_invisible_is_left(hidden: str) -> None:
    """In a path it is written out, so that whoever looks sees it; a host never holds it."""
    in_path = web_address(f"https://example.com/a{hidden}b?c{hidden}d#e{hidden}f")
    assert in_path is not None
    assert in_path.isascii()
    assert in_path.count("%") == 3 * len(hidden.encode())

    assert web_address(f"https://exam{hidden}ple.com/") in (None, "https://example.com/")


@pytest.mark.parametrize(
    ("href", "address"),
    [
        ("b", "https://example.com/docs/b"),
        ("/b", "https://example.com/b"),
        ("../b", "https://example.com/b"),
        ("?q=1", "https://example.com/docs/a?q=1"),
        ("#part", "https://example.com/docs/a#part"),
        ("//other.example/b", "https://other.example/b"),
        ("http://other.example", "http://other.example/"),
        (" b c\n", "https://example.com/docs/b%20c"),
        ("javascript:alert(1)", None),
        ("java\nscript:alert(1)", None),
        ("mailto:someone@example.com", None),
        ("//user@other.example/", None),
        ("", None),
    ],
)
def test_a_link_is_resolved_against_its_page(href: str, address: str | None) -> None:
    assert web_address(href, "https://example.com/docs/a") == address


@pytest.mark.parametrize(
    ("written", "host"),
    [
        ("Example.COM", "example.com"),
        ("example.com.", "example.com"),
        ("example.com..", None),
        ("b\u00fccher.example", "xn--bcher-kva.example"),
        ("XN--BCHER-KVA.example", "xn--bcher-kva.example"),
        ("localhost", "localhost"),
        ("192.168.0.1", "192.168.0.1"),
        ("192.168.1", None),
        ("::1", "::1"),
        ("0:0:0:0:0:0:0:1", "::1"),
        # An IPv4 address inside IPv6 is written in hexadecimal, as browsers write it, whatever ``str`` of this Python
        # does with it: what is compared must be the same on every one.
        ("::ffff:1.2.3.4", "::ffff:102:304"),
        ("0:0:0:0:0:FFFF:0102:0304", "::ffff:102:304"),
        ("::ffff:0.0.0.1", "::ffff:0:1"),
        ("::ffff:255.255.255.255", "::ffff:ffff:ffff"),
        ("fe80::1%en0", None),
        ("example.com:80", None),
        ("example.com/a", None),
        ("*.example.com", None),
        ("", None),
        (".", None),
    ],
)
def test_a_host_has_one_spelling(written: str, host: str | None) -> None:
    assert canonical_host(written) == host


def test_two_parsers_read_the_same_address_whatever_was_written() -> None:
    """What was checked is what is opened: the standard library, httpx and this module agree on every part."""
    pieces = [
        *("http", "https", "HTTPS", ":", "//", "/", "\\", "@", "?", "#", "%", "%2e", "%2F", "..", ".", "&", "=", " "),
        *("example", "com", "127.0.0.1", "0x7f", "[::1]", "[", "]", ":80", ":443", ":8443", "\t", "\n", "\u200b"),
        *("\u00e9", "\uff0e", "\u3002", "\u2044", "\u212a", "xn--", "-", "_", "(", ")", "'", '"', "<", ">", "`"),
    ]
    choose = random.Random(7)
    accepted = 0
    for _ in range(30_000):
        rest = "".join(choose.choices(pieces, k=choose.randint(1, 7)))
        written = f"https://example.com{rest}" if choose.random() < 0.5 else f"https://{rest}"
        address = web_address(written)
        if address is None:
            continue
        accepted += 1
        assert address.isascii(), written
        assert address.isprintable(), written
        assert not set(' "<>`\\{}|^[]') & set(address.partition("//")[2].partition("/")[2]), written
        assert web_address(address) == address, written
        standard, other = urlsplit(address), httpx.URL(address)
        assert standard.hostname == other.raw_host.decode().strip("[]"), written
        assert standard.port == other.port, written
        assert (standard.path + (f"?{standard.query}" if standard.query else "")).encode() == other.raw_path, written
        assert standard.username is None, written
    assert accepted > 3_000


def test_a_long_text_costs_little() -> None:
    def read() -> None:
        for text in ("https://" + "\u00e9" * 500_000, "https://e.example/" + "../" * 600, "https://" + "a." * 1_000):
            for _ in range(50):
                web_address(text)
        canonical_host("\u00e9." * 100_000)

    within(2, read)
