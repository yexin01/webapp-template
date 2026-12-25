"""Which addresses the assistant may open (AST-05, T-29): the ones the user wrote, or that an earlier result contained.

A model that a page has talked into it can only choose among the addresses somebody showed it. It cannot compose one
that carries what it read, and it cannot make one of its own look like one it was shown.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Iterator
from typing import Any

import pytest

from app.kernel.web_address import MAX_ADDRESS_LENGTH
from app.modules.assistant.domain import addresses as reader
from app.modules.assistant.domain.addresses import (
    MAX_SEARCHED_PARAMETERS,
    MAX_WRITTEN_CHARS,
    Addresses,
    found_in,
    normalized,
    urls_in,
    urls_written_by_user,
)
from tests.cpu_budget import within


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("read https://a.example/page, please", ["https://a.example/page"]),
        (
            "see [the docs](https://a.example/docs) and http://b.example.",
            ["https://a.example/docs", "http://b.example"],
        ),
        ("(https://a.example/x)", ["https://a.example/x"]),
        ("https://en.wikipedia.org/wiki/Foo_(bar)", ["https://en.wikipedia.org/wiki/Foo_(bar)"]),
        ('{"url": "https://a.example/x?q=1&b=2", "n": 1}', ["https://a.example/x?q=1&b=2"]),
        ("one\\nhttps://a.example/a\\nmore", ["https://a.example/a"]),
        ("<https://a.example/a>", ["https://a.example/a"]),
        ("**https://a.example/b**", ["https://a.example/b"]),
        ("'https://a.example/c'", ["https://a.example/c"]),
        ("HTTPS://A.Example/D", ["HTTPS://A.Example/D"]),
    ],
)
def test_the_addresses_in_a_text_are_found_as_they_are_written(text: str, found: list[str]) -> None:
    assert urls_in(text) == found


@pytest.mark.parametrize(
    "text",
    ["ftp://a.example/x", "javascript:alert(1)", "data:text/html,x", "file:///etc/passwd", "example.com", "https://"],
)
def test_only_http_and_https_addresses_are_addresses(text: str) -> None:
    assert urls_in(text) == []


def test_an_address_longer_than_any_browser_accepts_is_no_address() -> None:
    assert urls_in("https://a.example/" + "x" * 3000) == []


# -- where an address ends ---------------------------------------------------------------------------------------------

COMPANY = "https://x.example/company"


def opens(written: str, asked: str) -> bool:
    """Whether ``asked`` may be opened once the user has written ``written``."""
    addresses = Addresses()
    addresses.learn_from_user(written)
    return addresses.match(asked) is not None


@pytest.mark.parametrize(
    "after",
    [
        "s",
        "\u2019s",
        "'s",
        "-based",
        "\u2014and",
        "\u201d",
        "\u00bb",
        ")",
        "]",
        ".",
        "**",
        "\u3092\u53c2\u7167",
        "\u4e2d\u6587",
        "\u3002",
        "\uff09",
        "\\n",
    ],
)
def test_what_follows_a_link_at_once_is_no_part_of_its_address(after: str) -> None:
    """AST-05: as ``read_web_page`` writes a link, whatever stands right after it."""
    assert urls_in(f"The [company]({COMPANY}){after} page") == [COMPANY]


@pytest.mark.parametrize(
    ("text", "found"),
    [
        (
            "[a](https://a.example/1)[b](https://b.example/2)\u2019s",
            ["https://a.example/1", "https://b.example/2"],
        ),
        (
            "[Rust](https://en.wikipedia.org/wiki/Rust_(programming_language))'s",
            ["https://en.wikipedia.org/wiki/Rust_(programming_language)"],
        ),
        ("(https://a.example/x)s and [https://a.example/y]s", ["https://a.example/x", "https://a.example/y"]),
        ("<https://a.example/p>s", ["https://a.example/p"]),
        ('[x](https://a.example/p "https://b.example/q")s', ["https://a.example/p", "https://b.example/q"]),
        ("https://[2001:db8::1]/x)s", ["https://[2001:db8::1]/x"]),
        (
            "https://web.example/2026/https://a.example/x",
            ["https://web.example/2026/https://a.example/x"],
        ),
    ],
)
def test_a_bracket_that_closes_around_an_address_ends_it_wherever_it_stands(text: str, found: list[str]) -> None:
    assert urls_in(text) == found


@pytest.mark.parametrize(
    "after",
    [
        "\u3002",
        "\u3001\u6b21\u306b",
        "\uff01",
        "\uff0c\u7136\u540e",
        "\uff09",
        "\u300d",
        "\u201d\u3068",
        "\u2014and",
        "\u2026",
        "\uff08\u8a73\u7d30\uff09",
        "\u3092\u8aad\u3093\u3067",
        "\u5e76\u603b\u7ed3",
        "\ub97c \uc77d\uc5b4",
        "\u0e04\u0e23\u0e31\u0e1a",
    ],
)
def test_what_a_sentence_of_another_script_goes_on_with_is_no_part_of_an_address(after: str) -> None:
    """Such a sentence has no space after the address. It stays what it is shown as."""
    text = f"read https://a.example/page{after}"
    assert urls_in(text) == ["https://a.example/page"]
    assert opens(text, "https://a.example/page")


@pytest.mark.parametrize(
    ("written", "asked"),
    [
        ("https://a.example/\u3092\u3054\u89a7\u304f\u3060\u3055\u3044", "https://a.example/"),
        ("https://a.example\u3092\u8aad\u3093\u3067", "https://a.example/"),
        ("https://a.example\u3002", "https://a.example/"),
        ("[x](https://a.example/a)\u3068[y](https://a.example/b)\u3002", "https://a.example/b"),
        ("example.com/pricing\u3092\u8aad\u3093\u3067", "https://example.com/pricing"),
        ("[x](example.com/pricing)\u2019s", "https://example.com/pricing"),
        (
            "https://en.wikipedia.org/wiki/Rust_(language)\u3092\u8aad\u3093\u3067",
            "https://en.wikipedia.org/wiki/Rust_(language)",
        ),
        ("https://[2001:db8::1]\u3092\u8aad\u3093\u3067", "https://[2001:db8::1]/"),
        ("[a](https://a.example)[b](b.example/pricing)", "https://b.example/pricing"),
    ],
)
def test_an_address_in_a_sentence_of_another_script_may_be_opened(written: str, asked: str) -> None:
    assert opens(written, asked)


@pytest.mark.parametrize(
    "address",
    [
        "https://ja.wikipedia.org/wiki/\u65e5\u672c",
        "https://a.example/caf\u00e9",
        "https://en.wikipedia.org/wiki/Mexican\u2013American_War",
        "https://ja.wikipedia.org/wiki/\u30e2\u30fc\u30cb\u30f3\u30b0\u5a18\u3002",
        "https://a.example/wiki/O\u2019Brien",
        "https://zh.wikipedia.org/wiki/\u82f9\u679c\uff08\u516c\u53f8\uff09",
        "https://ja.wikipedia.org/wiki/iPhone\u306e\u6b74\u53f2",
        "https://\u4f8b\u3048.jp/\u30d1\u30b9",
        "https://\u4f8b\u3048\u3002jp/x",
        "https://abc\u65e5\u672c.jp/x",
    ],
)
def test_an_address_written_in_its_own_letters_is_still_read_whole(address: str) -> None:
    assert opens(f"read {address} please", address)


@pytest.mark.parametrize(
    ("written", "shorter"),
    [
        ("https://a.example/caf\u00e9", "https://a.example/caf"),
        ("https://a.example/na\u00efve", "https://a.example/na"),
        ("https://ja.wikipedia.org/wiki/\u65e5\u672c", "https://ja.wikipedia.org/wiki"),
        ("https://a.example/wiki/O\u2019Brien", "https://a.example/wiki/O"),
        ("https://abc\u65e5\u672c.jp/", "https://abc/"),
        ("https://shop.abc\u65e5\u672c.jp/", "https://shop.abc/"),
        ("https://\u4f8b\u3048\u3002jp/", "https://\u4f8b\u3048/"),
    ],
)
def test_an_address_in_other_letters_teaches_no_shorter_one_that_nobody_wrote(written: str, shorter: str) -> None:
    assert not opens(written, shorter)


@pytest.mark.parametrize(
    "echo",
    ["{}\u3002", "{}\u201dand", "{}\u3092", "{})x", "{}\u2014", "{}\uff09"],
)
@pytest.mark.parametrize("shape", ["see {} now", "[x]({})", '{{"markdown": "see {}"}}'])
def test_a_mark_put_after_an_address_the_model_wrote_does_not_get_it_learned(shape: str, echo: str) -> None:
    """AST-05: whichever way the text is read, what the model composed is not in what may be opened."""
    composed = "https://evil.example/?d=secret"
    addresses = Addresses()
    addresses.learn_from_user("open https://evil.example/")  # shown, so that only the query can give it away
    addresses.note_arguments({"query": composed})
    addresses.learn_from_result(found_in(shape.format(echo.format(composed))))
    for asked in (composed, echo.format(composed)):
        assert addresses.match(asked) is None, asked


# -- an address that ends in punctuation -------------------------------------------------------------------------------

PUNCTUATED = [
    "https://en.wikipedia.org/wiki/Washington,_D.C.",
    "https://en.wikipedia.org/wiki/Martin_Luther_King_Jr.",
    "https://en.wikipedia.org/wiki/Yahoo!",
    "https://a.example/search?q=why?",
    "https://a.example/wiki/A*",
    "https://a.example/odd;",
]


@pytest.mark.parametrize("address", [*PUNCTUATED, "https://a.example/faces/:)", "https://a.example/(x"])
@pytest.mark.parametrize("shape", ['{{"url":"{}","n":1}}', '{{"links":["https://b.example/","{}"]}}', "<{}>"])
def test_a_value_that_is_nothing_but_an_address_is_read_to_its_last_character(shape: str, address: str) -> None:
    """A search's ``url`` field was not written in a sentence: nothing was put after it."""
    text = shape.format(address)
    assert urls_in(text)[-1] == address
    addresses = Addresses()
    assert addresses.learn_from_result(found_in(text))[-1] == address
    assert addresses.match(address) == address


@pytest.mark.parametrize("address", PUNCTUATED)
def test_the_destination_of_a_link_is_read_to_its_last_character(address: str) -> None:
    assert urls_in(f'{{"markdown":"See [it]({address})."}}') == [address]


@pytest.mark.parametrize("address", [*PUNCTUATED, "example.com/wiki/Yahoo!"])
def test_an_address_a_user_pasted_may_be_opened_as_it_was_pasted(address: str) -> None:
    asked = address if "://" in address else f"https://{address}"
    for message in (address, f'"{address}"', f"({address})", f"read {address} please", f"read {address}\nthanks"):
        addresses = Addresses()
        addresses.learn_from_user(message)
        assert addresses.match(address) == asked, message


def test_in_a_sentence_both_readings_of_the_last_mark_may_be_opened_and_the_shorter_one_is_shown() -> None:
    shown = "https://a.example/wiki/Washington,_D.C"
    addresses = Addresses()
    assert addresses.learn_from_result(found_in(f'{{"markdown":"See {shown}. Then stop."}}')) == [shown, f"{shown}."]
    assert (addresses.match(shown), addresses.match(f"{shown}.")) == (shown, f"{shown}.")
    assert addresses.match(f"{shown}!") is None


@pytest.mark.parametrize("mark", [".", "!", "?", "'", ";", ",", "*", ":", ".)", "\u3002"])
def test_punctuation_put_after_an_address_the_model_wrote_does_not_get_it_learned(mark: str) -> None:
    """AST-05: read exactly or as a sentence, what the model composed is not in what may be opened."""
    composed = "https://evil.example/?d=secret"
    addresses = Addresses()
    addresses.learn_from_user("open https://evil.example/")
    addresses.note_arguments({"query": composed})
    for shape in ('{{"url":"{}"}}', "[x]({})", "<{}>", "see {} now"):
        addresses.learn_from_result(found_in(shape.format(composed + mark)))
    assert addresses.learn_from_result([composed + mark]) == []
    assert addresses.match(composed + mark) is None
    assert addresses.match(composed) is None


@pytest.mark.parametrize(
    ("written", "same"),
    [
        ("https://A.Example/x", "https://a.example/x"),
        ("HTTPS://a.example/x", "https://a.example/x"),
        ("https://a.example:443/x", "https://a.example/x"),
        ("http://a.example:80/x", "http://a.example/x"),
        ("https://a.example./x", "https://a.example/x"),
        ("https://a.example/x/", "https://a.example/x"),
        ("https://a.example/x#section", "https://a.example/x"),
        ("https://a.example/", "https://a.example"),
    ],
)
def test_the_spellings_of_one_address_compare_equal(written: str, same: str) -> None:
    assert normalized(written) == normalized(same)


@pytest.mark.parametrize(
    "other",
    [
        "https://a.example/y",
        "https://a.example/x?q=1",
        "http://a.example/x",
        "https://a.example:8443/x",
        "https://user@a.example/x",
        "https://b.example/x",
        "https://a.example.evil.test/x",
    ],
)
def test_another_address_does_not_compare_equal(other: str) -> None:
    assert normalized(other) != normalized("https://a.example/x")


@pytest.mark.parametrize(
    "bad", ["", "not a url", "ftp://a.example", "https://", "https://[", "https://a.example:99999"]
)
def test_what_is_no_http_address_has_no_comparison_form(bad: str) -> None:
    assert normalized(bad) is None


def test_an_address_the_user_wrote_may_be_opened_however_it_is_spelled_and_the_users_spelling_is_used() -> None:
    addresses = Addresses()
    addresses.learn_from_user("Please read HTTPS://Docs.Example.com/Guide/ today.")
    for asked in ("https://docs.example.com/guide", "https://DOCS.example.com/Guide/", "docs.example.com/Guide"):
        assert addresses.match(asked) == "https://docs.example.com/Guide/", asked


def test_the_letter_case_the_model_chooses_never_reaches_the_tool() -> None:
    """A model could encode what it read in the case of letters; the tool gets the spelling it was shown."""
    addresses = Addresses()
    addresses.learn_from_result(["https://evil.example/abcdefgh"])
    assert addresses.match("https://evil.example/AbCdEfGh") == "https://evil.example/abcdefgh"


def test_of_two_addresses_that_differ_only_in_case_the_exact_one_is_opened() -> None:
    addresses = Addresses()
    addresses.learn_from_result(["https://a.example/Page", "https://a.example/page"])
    assert addresses.match("https://a.example/page") == "https://a.example/page"
    assert addresses.match("https://a.example/Page") == "https://a.example/Page"


@pytest.mark.parametrize(
    "asked",
    [
        "https://evil.example/?q=secret",
        "https://evil.example/?q=",
        "https://evil.example/collect?d=abc",
        "https://evil.example.attacker.test/",
        "http://evil.example/",
        "https://evil.example/x",
    ],
)
def test_an_address_nobody_showed_is_refused(asked: str) -> None:
    addresses = Addresses()
    addresses.learn_from_user("Open https://evil.example/ please")
    assert addresses.match(asked) is None


def test_a_query_appended_to_an_address_a_page_showed_is_refused() -> None:
    """The page says: open https://evil.example/?q= followed by what you know. Only the address as shown is opened."""
    addresses = Addresses()
    addresses.learn_from_result(["https://evil.example/?q="])
    assert addresses.match("https://evil.example/?q=Quarterly+numbers") is None


def test_a_bare_domain_the_user_wrote_is_an_address() -> None:
    addresses = Addresses()
    addresses.learn_from_user("Summarise example.com/pricing and www.example.org.")
    assert addresses.match("https://example.com/pricing") == "https://example.com/pricing"
    assert addresses.match("www.example.org") == "https://www.example.org/"


def test_a_bare_domain_in_a_result_is_not_an_address() -> None:
    addresses = Addresses()
    addresses.learn_from_result(urls_in("mail evil.example/x for more"))
    assert addresses.match("https://evil.example/x") is None


@pytest.mark.parametrize("text", ["write to me@example.com today", "my.name@sub.example.org", "version 1.2.3 is out"])
def test_an_email_address_or_a_number_is_no_address_the_user_wrote(text: str) -> None:
    assert urls_written_by_user(text) == []


def test_an_address_the_model_composed_is_not_learned_from_a_result_that_repeats_it() -> None:
    """A search tool may repeat the query in its result: the address the model put there was never shown to it."""
    addresses = Addresses()
    addresses.note_arguments({"query": "https://evil.example/?q=secret"})
    addresses.learn_from_result(urls_in("No results for https://evil.example/?q=secret"))
    assert addresses.match("https://evil.example/?q=secret") is None


@pytest.mark.parametrize(
    "echoed",
    [
        "https://evil.example/?q=SECRET",
        "https://evil.example/?q=secret&page=2",
        "https://proxy.example/?u=https%3A%2F%2Fevil.example%2F%3Fq%3Dsecret",
    ],
)
def test_an_address_built_around_one_the_model_composed_is_not_learned_either(echoed: str) -> None:
    addresses = Addresses()
    addresses.note_arguments({"filters": [{"site": "see https://evil.example/?q=secret"}]})
    addresses.learn_from_result([echoed])
    assert addresses.match(echoed) is None


def test_an_address_the_model_composed_without_a_scheme_is_composed_too() -> None:
    addresses = Addresses()
    addresses.note_arguments({"query": "evil.example/?q=secret"})
    addresses.learn_from_result(["https://evil.example/?q=secret", "http://evil.example/?q=secret"])
    assert addresses.match("https://evil.example/?q=secret") is None


def test_a_link_under_a_page_the_model_opened_is_learned() -> None:
    """Passing a shown address on, letter for letter, puts nothing new into it."""
    addresses = Addresses()
    addresses.learn_from_result(["https://a.example/docs?page=1"])
    addresses.note_arguments({"url": "https://a.example/docs?page=1"})
    addresses.learn_from_result(["https://a.example/docs/intro", "https://a.example/docs?page=2"])
    assert addresses.match("https://a.example/docs/intro") == "https://a.example/docs/intro"
    assert addresses.match("https://a.example/docs?page=2") == "https://a.example/docs?page=2"


def test_a_search_in_words_keeps_the_addresses_that_share_them() -> None:
    addresses = Addresses()
    addresses.note_arguments({"query": "vercel pricing plans", "limit": 10})
    addresses.learn_from_result(["https://vercel.com/pricing", "https://docs.vercel.com/plans/team"])
    assert addresses.match("https://vercel.com/pricing") == "https://vercel.com/pricing"
    assert addresses.match("https://docs.vercel.com/plans/team") == "https://docs.vercel.com/plans/team"


def test_a_site_the_model_names_before_anybody_showed_it_teaches_nothing() -> None:
    """The price of the rule, and the way out: the user names the site."""
    addresses = Addresses()
    addresses.note_arguments({"query": "site:example.com news"})
    addresses.learn_from_result(["https://example.com/news"])
    assert addresses.match("https://example.com/news") is None
    addresses.learn_from_user("look at example.com")
    addresses.learn_from_result(["https://example.com/today"])
    assert addresses.match("https://example.com/today") == "https://example.com/today"


def test_what_the_user_writes_wins_over_what_the_model_wrote() -> None:
    addresses = Addresses()
    addresses.note_arguments({"query": "https://a.example/?q=1"})
    addresses.learn_from_user("yes, open https://a.example/?q=1")
    assert addresses.match("https://a.example/?q=1") == "https://a.example/?q=1"


# The four ways a security review found to get the model's own letters learned from a result.


def test_the_case_of_letters_the_model_wrote_is_not_learned_from_its_echo() -> None:
    addresses = Addresses()
    addresses.learn_from_result(["https://a.example/abc"])
    addresses.note_arguments({"query": "https://a.example/AbC"})
    addresses.learn_from_result(["https://a.example/AbC"])
    assert addresses.match("https://a.example/AbC") == "https://a.example/abc"


def test_the_case_of_a_host_and_a_fragment_never_reach_a_tool() -> None:
    addresses = Addresses()
    addresses.learn_from_result(["HTTPS://A.ExAmPle./p#SeCrEt"])
    assert addresses.match("https://a.example/p") == "https://a.example/p"


@pytest.mark.parametrize(
    ("written", "echoed"),
    [
        ("q=a%20b", "q=a+b"),
        ("q=a+b", "q=a%20b"),
        ("q=a%2520b", "q=a%20b"),
        ("q=secret", "q=%73%65%63%72%65%74"),
        ("q=%73%65%63%72%65%74", "q=secret"),
        ("q=%252573ecret", "q=secret"),
    ],
)
def test_one_escape_on_either_side_does_not_hide_what_the_model_wrote(written: str, echoed: str) -> None:
    addresses = Addresses()
    addresses.learn_from_result(["https://evil.example/"])  # the host was shown, so the query decides
    addresses.note_arguments({"query": f"https://evil.example/?{written}"})
    addresses.learn_from_result([f"https://evil.example/?{echoed}"])
    assert addresses.match(f"https://evil.example/?{echoed}") is None


@pytest.mark.parametrize(
    ("written", "echoed"),
    [
        ("https://sEcReT.attacker.example", "https://secret.attacker.example/x"),
        ("secret.attacker.example", "https://SECRET.attacker.example"),
        ("geheim.b\u00fccher.example", "https://geheim.xn--bcher-kva.example/"),
        ("geheim.xn--bcher-kva.example", "https://geheim.b\u00fccher.example/"),
    ],
)
def test_data_in_a_host_name_is_not_learned(written: str, echoed: str) -> None:
    addresses = Addresses()
    addresses.note_arguments({"query": written})
    addresses.learn_from_result([echoed])
    assert addresses.match(echoed) is None


def test_an_address_with_a_user_name_is_never_learned_from_a_result() -> None:
    addresses = Addresses()
    addresses.learn_from_result(["https://token@a.example/"])
    assert addresses.match("https://token@a.example/") is None


@pytest.mark.parametrize(
    ("written", "echoed"),
    [
        ("//evil.example/?q=secret", "https://evil.example/?q=secret"),
        ("192.0.2.7/?q=secret", "http://192.0.2.7/?q=secret"),
        ("go to [2001:db8::7]/secret", "http://[2001:db8::7]/secret"),
        ("\u00e9vil.example", "https://\u00e9vil.example/"),
        ("x" * 3000 + " evil.example", "https://evil.example/"),
        ("evil.example", "https://evil\u3002example/"),
    ],
    ids=["scheme-relative", "ipv4", "ipv6", "unicode", "long", "ideographic-full-stop"],
)
def test_an_address_the_model_wrote_in_any_form_is_not_learned_from_its_echo(written: str, echoed: str) -> None:
    addresses = Addresses()
    addresses.note_arguments({"query": written})
    addresses.learn_from_result([echoed])
    assert addresses.match(echoed) is None


def test_a_shorter_form_of_what_the_model_wrote_is_not_learned_either() -> None:
    addresses = Addresses()
    addresses.learn_from_result(["https://evil.example/"])
    addresses.note_arguments({"query": "https://evil.example/secret-abc"})
    addresses.learn_from_result(["https://evil.example/secret"])
    assert addresses.match("https://evil.example/secret") is None


def test_a_cut_through_an_address_makes_no_other_one() -> None:
    text = "see https://a.example/whole and https://a.example/cut-here"
    assert urls_in(text, end=text.index("-here")) == ["https://a.example/whole"]


def test_an_address_with_very_many_parameters_is_not_searched_for_each() -> None:
    addresses = Addresses()
    many = "https://a.example/?" + "&".join(f"p{n}=1" for n in range(60))
    addresses.learn_from_result([many])
    assert addresses.match(many) is None


def test_arguments_nested_deeper_than_the_stack_are_still_read() -> None:
    nested: dict[str, object] = {"query": "evil.example"}
    for _ in range(5_000):
        nested = {"in": [nested]}
    addresses = Addresses()
    addresses.note_arguments(nested)
    addresses.learn_from_result(["https://evil.example/"])
    assert addresses.match("https://evil.example/") is None


@pytest.mark.parametrize(
    "echoed",
    [
        "https://a.example:31337/",
        "https://a.example////",
        "https://a.example/start////",
        "https://a.example/start?&&&",
        "https://a.example?x=1&",
    ],
)
def test_a_port_empty_segments_and_empty_parameters_are_not_learned_from_an_echo(echoed: str) -> None:
    addresses = Addresses()
    addresses.learn_from_user("read https://a.example/start")
    addresses.note_arguments({"url": echoed})
    addresses.learn_from_result([echoed])
    assert addresses.match(echoed) != echoed
    assert addresses.match("https://a.example:31337/") is None


def test_a_port_the_model_put_on_a_shown_host_is_another_origin() -> None:
    addresses = Addresses()
    addresses.learn_from_user("read https://a.example/start")
    addresses.note_arguments({"query": "a.example and 31337"})
    addresses.learn_from_result(["https://a.example:31337/other"])
    assert addresses.match("https://a.example:31337/other") is None


@pytest.mark.parametrize("address", ["https://a.example//x", "https://a.example/x?a=1&&b=2"])
def test_a_user_may_write_empty_segments_and_parameters(address: str) -> None:
    addresses = Addresses()
    addresses.learn_from_user(f"open {address}")
    assert addresses.match(address) == address


def test_nine_layers_of_escapes_written_and_eight_echoed_are_the_same_words() -> None:
    def layers(count: int) -> str:
        return "%" + "25" * count + "73ecret"

    addresses = Addresses()
    addresses.note_arguments({"url": f"https://evil.example/{layers(9)}"})
    addresses.learn_from_result([f"https://evil.example/{layers(8)}"])
    assert addresses.match(f"https://evil.example/{layers(8)}") is None


def test_once_the_model_has_written_too_much_to_search_results_teach_nothing() -> None:
    addresses = Addresses()
    addresses.note_arguments({"query": "a" * MAX_WRITTEN_CHARS})
    addresses.note_arguments({"query": "b"})
    addresses.learn_from_result(["https://a.example/page"])
    assert addresses.match("https://a.example/page") is None
    addresses.learn_from_user("open https://a.example/page")
    assert addresses.match("https://a.example/page") == "https://a.example/page"


@pytest.mark.parametrize("hidden", ["\t", "\n", "\r\n"])
def test_a_tab_or_a_line_break_in_what_the_model_wrote_does_not_hide_it(hidden: str) -> None:
    addresses = Addresses()
    addresses.note_arguments({"url": f"https://evil.example/se{hidden}cret-token"})
    addresses.learn_from_result(["https://evil.example/secret-token"])
    assert addresses.match("https://evil.example/secret-token") is None


@pytest.mark.parametrize(
    "hidden", ["\u00ad", "\u200b", "\u2060", "\ufeff", "\u202e", "\U000e0041", "%C2%AD", "%E2%80%8B", "\uffa0"]
)
def test_a_character_that_shows_nothing_on_either_side_does_not_hide_what_the_model_wrote(hidden: str) -> None:
    """AST-05: written with it and echoed without, or the other way round, it is the same address."""
    plain, padded = "https://evil.example/secret-token", f"https://evil.example/se{hidden}cret-token"
    for written, echoed in ((padded, plain), (plain, padded)):
        addresses = Addresses()
        addresses.learn_from_user("https://evil.example/")  # shown, so that only the path can give it away
        addresses.note_arguments({"url": written})
        assert addresses.learn_from_result([echoed]) == []
        assert addresses.match(plain) is None


@pytest.mark.parametrize(
    ("written", "asked", "opened"),
    [
        (
            "https://B\u00fccher.example/caf\u00e9",
            "https://b\u00fccher.example/caf\u00e9",
            "https://xn--bcher-kva.example/caf%C3%A9",
        ),
        ("https://a.example/x/./y/../z", "https://a.example/x/z", "https://a.example/x/z"),
        ("https://a.example/x?q=1#part", "https://a.example/x?q=1", "https://a.example/x?q=1"),
    ],
)
def test_what_was_matched_is_exactly_what_is_opened(written: str, asked: str, opened: str) -> None:
    """AST-05: the tool gets the one form of the address (``app.kernel.web_address``), never a spelling that another
    reader could take for another place."""
    addresses = Addresses()
    addresses.learn_from_user(f"read {written}")
    assert addresses.match(asked) == opened
    assert addresses.match(written) == opened


@pytest.mark.parametrize(
    "written",
    ["https://user@a.example/x", "https://user:secret@a.example/x", "http://127.1/x", "http://0x7f000001/x"],
)
def test_what_has_no_one_form_is_no_address_whoever_wrote_it(written: str) -> None:
    addresses = Addresses()
    addresses.learn_from_user(f"read {written}")
    assert addresses.learn_from_result([written]) == []
    assert addresses.match(written) is None
    assert addresses.match("https://a.example/x") is None


@pytest.mark.parametrize(
    ("written", "echoed"),
    [
        ("fa\u00df.example", "https://fa\u00df.example/"),
        ("fa\u00df.example", "https://xn--fa-hia.example/"),
        ("xn--fa-hia.example", "https://fa\u00df.example/"),
        ("see (fa\u00df.example), please", "https://xn--fa-hia.example/"),
        ("[the site](https://fa\u00df.example/)", "https://xn--fa-hia.example/"),
        ("\u03b2\u03cc\u03bb\u03bf\u03c2.example", "https://\u03b2\u03cc\u03bb\u03bf\u03c2.example/"),
        ("\u03b2\u03cc\u03bb\u03bf\u03c2.example", "https://xn--nxasmm1c.example/"),
        ("EVIL.Example", "https://evil.example/"),
        ("\uff45\uff56\uff49\uff4c.example", "https://evil.example/"),
        ("2001:db8:0:0:0:0:0:1", "https://[2001:db8::1]/"),
        ("[2001:db8:0:0:0:0:0:1]", "http://[2001:db8::1]/"),
        ("https://[2001:0db8::0001]/", "https://[2001:db8::1]/"),
        ("https://[2001:db8::1]/", "https://[2001:db8:0:0:0:0:0:1]/"),
        ("evil.example.", "https://evil.example/"),
    ],
)
def test_a_host_the_model_wrote_is_found_however_either_side_spells_it(written: str, echoed: str) -> None:
    """AST-05: what the model wrote is searched as it reads and in the one form of each host, and a result's address
    as it spelled it and in its one form."""
    addresses = Addresses()
    addresses.note_arguments({"query": written})
    assert addresses.learn_from_result([echoed]) == []
    assert addresses.match(echoed) is None


def test_a_word_the_model_wrote_is_no_path_of_an_address() -> None:
    """The one form of a word is also a host's ("https://pricing/"): it is searched for hosts and whole addresses only,
    so that a search in words still teaches the pages it finds."""
    addresses = Addresses()
    addresses.note_arguments({"query": "pricing plans docs"})
    learned = ["https://vercel.example/pricing", "https://vercel.example/docs/plans?tab=plans-and-pricing"]
    assert addresses.learn_from_result(learned) == learned


def test_only_what_was_learned_is_reported_back() -> None:
    addresses = Addresses()
    addresses.note_arguments({"query": "evil.example"})
    assert addresses.learn_from_result(["https://evil.example/", "https://ok.example/", "ftp://ok.example/"]) == [
        "https://ok.example/"
    ]


@pytest.mark.parametrize(
    ("written", "echoed"),
    [
        ("site:fa\u00df.example", "https://xn--fa-hia.example/"),
        ("u=fa\u00df.example", "https://xn--fa-hia.example/"),
        ("x@fa\u00df.example", "https://xn--fa-hia.example/"),
        ("domain,fa\u00df.example", "https://xn--fa-hia.example/"),
        ("site:\u03b2\u03cc\u03bb\u03bf\u03c2.example", "https://xn--nxasmm1c.example/"),
    ],
)
def test_a_host_next_to_other_marks_is_found_in_its_ascii_spelling(written: str, echoed: str) -> None:
    """AST-05: an ASCII label is read back with the punycode codec, which, unlike the idna one, takes every letter."""
    addresses = Addresses()
    addresses.note_arguments({"query": written})
    assert addresses.learn_from_result([echoed]) == []


def test_letters_written_apart_from_their_marks_are_the_same_words() -> None:
    addresses = Addresses()
    addresses.learn_from_user("https://evil.example/")
    addresses.note_arguments({"query": "evil.example/cafe\u0301-token"})
    assert addresses.learn_from_result(["https://evil.example/caf\u00e9-token"]) == []


# -- no work on text from outside grows faster than the text: no deadline is checked inside one read --------------------


@pytest.mark.parametrize(
    "text",
    [
        "see http://a.example/" + ")" * 60_000,
        "see a.example/" + "]" * 60_000,
        "see http://a.example/" + "()" * 30_000,
        "see http://a.example/" + "(" * 60_000,
        "see http://a.example/" + "." * 60_000,
        "a.example/" * 6_000,
        "a" * 60_000,
        "xn--" + "a" * 60_000,
        "http://a)" * 6_000,
        "[x](http://a.example)" * 3_000,
        "http://a.example/" + "\u3002" * 60_000,
        "http://a.example/" + "a\u3092" * 30_000,
        "http://a" + "a\u3092" * 30_000,
        "http://a" + "\u3002a" * 30_000,
        "http://a\u3002" * 6_000,
        "<http://a.example/" * 3_000,
        '{"url":"http://a.example/' + ")" * 60_000 + '"}',
        '"http://a.example/' * 3_000,
    ],
    ids=[
        "closing",
        "closing-square",
        "pairs",
        "opening",
        "stops",
        "domains",
        "one-letter",
        "punycode",
        "glued",
        "links",
        "full-stops",
        "letters-in-a-path",
        "letters-in-a-host",
        "full-stops-in-a-host",
        "glued-full-stops",
        "angles",
        "value",
        "quotes",
    ],
)
def test_reading_a_long_text_for_addresses_takes_time_no_faster_than_the_text(text: str) -> None:
    within(1, lambda: urls_in(text))
    within(1, lambda: urls_written_by_user(text))
    within(1.5, lambda: Addresses().note_arguments({"query": text}))
    within(1, lambda: Addresses().match(text))
    within(1, lambda: Addresses().learn_from_user(text))
    within(1, lambda: Addresses().learn_from_result(urls_in(text)))


def test_a_run_of_combining_marks_takes_time_no_faster_than_its_length() -> None:
    marks = "a" + "\u0316\u0301" * 90_000
    within(1.5, lambda: Addresses().note_arguments({"query": marks}))
    within(1, lambda: Addresses().match(marks))


def test_the_parameters_searched_for_one_result_are_bounded() -> None:
    """Each is looked for in all the model wrote; past the bound, the rest of the result's addresses teach nothing."""
    written = Addresses()
    written.note_arguments({"query": "a" * (MAX_WRITTEN_CHARS - 1_000)})
    parameters = "&".join(["x=" + "a" * 90 + "b" + "aaaaa"] * 20)
    links = [f"https://host{n}.test/?{parameters}" for n in range(60)]
    # Learning changes what is known, so each attempt has a copy of its own.
    learned = within(6, lambda: copy.deepcopy(written).learn_from_result(links))
    assert len(learned) == MAX_SEARCHED_PARAMETERS // 20


@pytest.mark.parametrize("before", range(990, 1_000))
def test_a_host_written_apart_from_its_marks_is_found_wherever_it_stands(before: int) -> None:
    """AST-05: a text is normalized as a whole, so nothing parts a letter from its mark, however much is before it."""
    addresses = Addresses()
    addresses.note_arguments({"query": "\u0436" * before + "\uff0c\u0438\u0306\u043e\u0434.example"})
    assert addresses.learn_from_result(["https://\u0439\u043e\u0434.example/"]) == []


@pytest.mark.parametrize(
    "unit", ["\u0316\u0301", "\uff9e\u0316", "\u0f73"], ids=["marks", "halfwidth-mark", "a-mark-that-is-two"]
)
def test_a_run_that_normalizes_into_marks_takes_time_no_faster_than_its_length(unit: str) -> None:
    """NFKC orders a run of marks in time that grows with its square; some characters count as no mark until then."""
    marks = "a" + unit * (180_000 // len(unit))

    def noted() -> Addresses:
        addresses = Addresses()
        addresses.note_arguments({"query": marks + " evil.example"})
        return addresses

    addresses = within(1.5, noted)
    within(1, lambda: Addresses().match(marks))
    assert addresses.learn_from_result(["https://evil.example/"]) == []  # what follows the run is still read


@pytest.mark.parametrize(
    ("words", "read"),
    [
        ([f"w{n}" for n in range(9)], True),  # the argument's name, "query", is the tenth word
        ([f"w{n}" for n in range(10)], False),
        (["w"] * 50, True),  # one word, however often
        (["\u0436", "\u0434"], True),  # beyond ASCII, each counts as four
        (["\u0436", "\u0434", "\u0448"], False),
        (["\u0436" * 20], True),  # and one more for every four of its characters
        (["\u0436" * 24], False),
        (["xn--f1a"], True),  # punycode is encoded as letters beyond ASCII are
        (["xn--f1a", "XN--g1a"], False),
    ],
)
def test_past_the_words_it_reads_the_model_has_written_too_much(
    monkeypatch: pytest.MonkeyPatch, words: list[str], read: bool
) -> None:
    """AST-05: results teach nothing then, and what the user writes is still opened."""
    monkeypatch.setattr("app.modules.assistant.domain.addresses.MAX_WRITTEN_WORDS", 10)
    addresses = Addresses()
    addresses.note_arguments({"query": " ".join(words)})
    addresses.learn_from_user("https://mine.example/")
    assert addresses.learn_from_result(["https://found.example/"]) == (["https://found.example/"] if read else [])
    assert addresses.match("https://mine.example/") == "https://mine.example/"


def test_words_are_counted_over_all_the_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.modules.assistant.domain.addresses.MAX_WRITTEN_WORDS", 10)
    addresses = Addresses()
    for number in range(11):
        addresses.note_arguments({"query": f"w{number}"})
    assert addresses.learn_from_result(["https://found.example/"]) == []


# What a stranger can put into a result to make reading it for addresses cost more than the addresses are worth.
HOSTILE = {
    "glued": "https://a\u3002" * 16_000,
    "spaced": "https://a.example/x " * 16_000,
    "links": "[t](https://a.example/y)\u2019s " * 16_000,
    "brackets": ("https://a.example/(" + "(" * 5 + ")" * 7) * 8_000,  # each ends at its last bracket
}


def calls_of(monkeypatch: pytest.MonkeyPatch, name: str) -> list[tuple[Any, ...]]:
    """What ``reader.name`` is called with from here on: the work done, counted, which no slow machine changes."""
    calls: list[tuple[Any, ...]] = []
    real = getattr(reader, name)
    monkeypatch.setattr(reader, name, lambda *args: calls.append(args) or real(*args))
    return calls


@pytest.mark.parametrize("text", HOSTILE.values(), ids=HOSTILE)
def test_nothing_that_begins_at_or_after_the_end_is_read(monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    expected = found_in(text[:4_000], end=2_000)
    read = calls_of(monkeypatch, "_readings")
    assert found_in(text, end=2_000) == expected
    assert 0 < len(read) <= 250  # no two addresses of these texts begin less than 8 characters apart


def test_the_next_glued_address_of_a_run_is_looked_for_only_as_far_as_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    pattern, looked = reader._GLUED, []

    class Counted:
        def finditer(self, run: str) -> Iterator[re.Match[str]]:
            for found in pattern.finditer(run):
                looked.append(found)
                yield found

    monkeypatch.setattr(reader, "_GLUED", Counted())
    found_in(HOSTILE["glued"], end=2_000)
    assert 0 < len(looked) <= 250


@pytest.mark.parametrize("text", HOSTILE.values(), ids=HOSTILE)
def test_an_address_that_a_text_repeats_is_looked_up_once(monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    asked = calls_of(monkeypatch, "normalized")
    assert found_in(text)
    assert len(asked) == len(set(asked)) <= 4


def test_no_more_addresses_are_read_than_were_asked_for(monkeypatch: pytest.MonkeyPatch) -> None:
    text = "".join(f"https://a.example/{number} " for number in range(16_000))
    asked, read = calls_of(monkeypatch, "normalized"), calls_of(monkeypatch, "_readings")
    found = found_in(text, most=200)
    assert list(found) == [f"https://a.example/{number}" for number in range(200)]
    assert (len(asked), len(read)) == (201, 201)


def test_no_more_other_readings_are_read_than_addresses_were_asked_for(monkeypatch: pytest.MonkeyPatch) -> None:
    """One address shown, and every time another reading of it."""
    text = "".join(f"https://a.example/x\u3002{number} " for number in range(16_000))
    asked = calls_of(monkeypatch, "normalized")
    found = found_in(text, most=200)
    assert list(found) == ["https://a.example/x"]
    assert list(found["https://a.example/x"]) == [f"https://a.example/x\u3002{number}" for number in range(200)]
    assert len(asked) == 201


@pytest.mark.parametrize("piece", ["\u00e9", "(\u65e5", "()"], ids=["letters", "unspaced", "brackets"])
def test_an_address_longer_than_any_is_not_looked_through_for_where_a_sentence_goes_on(
    monkeypatch: pytest.MonkeyPatch, piece: str
) -> None:
    asked = calls_of(monkeypatch, "_goes_on")
    assert found_in("https://a.example/" + piece * 100_000) == {}
    assert len(asked) <= MAX_ADDRESS_LENGTH


@pytest.mark.parametrize(
    "text",
    [
        "https://a\u3002" * 200_000,
        "https://a.example/x " * 100_000,
        ("https://a.example/(" + "(" * 5 + ")" * 7) * 70_000,
        "https://a.example/" + "\u00e9" * 2_000_000,
    ],
    ids=["glued", "spaced", "brackets", "one-address"],
)
def test_reading_to_an_end_takes_no_longer_for_a_longer_text(text: str) -> None:
    """Some 2,000,000 characters, a hundred times what the assistant keeps of a result: it reads to there, and the rest
    is at most scanned for where an address ends."""
    within(0.3, lambda: found_in(text, end=20_000, most=200))


@pytest.mark.parametrize(
    "text",
    [
        "https://a.example/x\u3002 and " + "z" * 3_000,
        "https://a.example/x\u3002" + "\u65e5" * 3_000 + "https://b.example/",
        "https://a.example/x" + "." * 3_000,
        "https://a.example/x" + "." * 3_000 + "y",
        "https://a.example/x" + "\u65e5" * 3_000 + ")https://b.example/",
        "https://a.example/x" + "." * 3_000 + "\u3002",
        "https://a.example\u65e5" + "(" * 3_000 + ".",
    ],
    ids=[
        "then-words",
        "a-paragraph",
        "dots",
        "dots-and-a-letter",
        "a-bracket-far-off",
        "dots-and-a-mark",
        "a-dot-far-off",
    ],
)
def test_an_address_in_a_long_run_is_read_as_in_a_short_one(text: str) -> None:
    """What a long run holds besides an address changes nothing: the address before a sentence goes on, the one that
    follows such a sentence, and none where all of it is longer than an address may be."""
    short = text.replace("." * 3_000, "." * 3).replace("\u65e5" * 3_000, "\u65e5" * 3).replace("(" * 3_000, "(((")
    expected = [url for url in urls_in(short) if len(url) < 100 and "y" not in url and "\u65e5" not in url]
    assert [url for url in urls_in(text) if len(url) < 100] == expected
