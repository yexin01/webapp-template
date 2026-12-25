"""The rules of scholarly works (SCH-02, SCH-04): what a search may ask for, what a DOI is, and what of an index's
answer is kept.

Everything an index returns is text from strangers, and a DOI is text from a stranger that becomes part of an address.
These rules decide what of them reaches a provider, a page, another module or a model. Every name of a person here is
made up.
"""

from __future__ import annotations

import contextlib
import dataclasses
import random
import re
import time
from collections.abc import Callable

import pytest

from app.kernel.errors import InvalidRequestError
from app.kernel.text import one_line
from app.kernel.web_address import MAX_ADDRESS_LENGTH, web_address
from app.modules.scholar.domain import (
    DEFAULT_RESULTS,
    MAX_ABSTRACT_LENGTH,
    MAX_AUTHORS,
    MAX_DETAIL_LENGTH,
    MAX_DOI_LENGTH,
    MAX_INDEX_POSITIONS,
    MAX_NAME_LENGTH,
    MAX_QUERY_LENGTH,
    MAX_RAW_DOI_LENGTH,
    MAX_RAW_QUERY_LENGTH,
    MAX_RESULTS,
    MAX_SUFFIX_LENGTH,
    MAX_TITLE_LENGTH,
    MAX_VENUE_LENGTH,
    MAX_YEAR,
    MIN_YEAR,
    NOT_A_DOI,
    TEXT_READ_FACTOR,
    Author,
    Byline,
    Work,
    WorkSearch,
    WorkSort,
    WorkType,
    abstract_from_index,
    as_text,
    doi_address,
    doi_in_path,
    doi_or_none,
    filter_works,
    is_doi,
    normalize_doi,
    normalize_query,
    page_range,
    partial_date,
    plain_text,
    read_date,
    read_orcid,
    sorted_works,
)
from app.modules.scholar.domain import text as domain_text
from app.modules.scholar.domain import works as domain_works

ELLIPSIS = "\u2026"


def work(**fields: object) -> Work:
    built = Work.from_index(**{"id": "W1", **fields})  # type: ignore[arg-type]
    assert built is not None, "the work was dropped"
    return built


def author(name: str) -> Author:
    return Author(name=name)


class TestQuery:
    def test_it_is_composed_and_single_spaced_without_control_characters(self) -> None:
        """SCH-02: what is counted and sent is what a person sees."""
        assert normalize_query("  cafe\u0301   au\tlait\n") == "caf\u00e9 au lait"
        assert normalize_query("deep\u200blearning\x00 models") == "deeplearning models"
        assert normalize_query("gene\u202e editing\u202c") == "gene editing"

    @pytest.mark.parametrize("query", ["", " ", "\t\n", "\x00\x01", "\u200b\u200b", "\u202e\u2066"])
    def test_one_of_only_spaces_and_control_characters_is_empty_and_refused(self, query: str) -> None:
        """SCH-02, the design's edge case "a query of spaces or control characters"."""
        assert normalize_query(query) == ""
        with pytest.raises(InvalidRequestError):
            WorkSearch(query=query)

    @pytest.mark.parametrize("query", ["\u200d", "\u200e \u200f", "\u0301", "\u2800"])
    def test_one_of_which_nothing_can_be_seen_is_empty_and_refused(self, query: str) -> None:
        """SCH-02: an index is paid for each search, so what nobody can see is not sent to one."""
        assert normalize_query(query) == ""
        with pytest.raises(InvalidRequestError):
            WorkSearch(query=query)

    def test_its_length_is_counted_after_normalization(self) -> None:
        """SCH-02: 1 to 400 characters, of what is left."""
        assert WorkSearch(query="a" * MAX_QUERY_LENGTH + "   \x00").query == "a" * MAX_QUERY_LENGTH
        assert len(WorkSearch(query="  " + "ab   " * 100).query) == 299
        with pytest.raises(InvalidRequestError):
            WorkSearch(query="a" * (MAX_QUERY_LENGTH + 1))

    def test_one_far_too_long_is_refused_before_it_is_read(self) -> None:
        with pytest.raises(InvalidRequestError):
            WorkSearch(query=" " * (MAX_RAW_QUERY_LENGTH + 1) + "a")

    def test_its_repr_leaves_the_query_out(self) -> None:
        """SCH-06: a search can end up in a log line or a traceback."""
        assert "confidential" not in repr(WorkSearch(query="a confidential topic"))


class TestSearchBounds:
    def test_count_is_1_to_25_and_10_by_default(self) -> None:
        """SCH-02."""
        assert WorkSearch(query="q").count == DEFAULT_RESULTS == 10
        assert WorkSearch(query="q", count=1).count == 1
        assert WorkSearch(query="q", count=MAX_RESULTS).count == 25
        for count in (0, -1, MAX_RESULTS + 1, True, 2.0, "3"):
            with pytest.raises(InvalidRequestError):
                WorkSearch(query="q", count=count)  # type: ignore[arg-type]

    def test_a_year_is_a_year_of_the_calendar_an_index_holds(self) -> None:
        """SCH-02."""
        search = WorkSearch(query="q", year_from=MIN_YEAR, year_to=MAX_YEAR)
        assert (search.year_from, search.year_to) == (1000, 2100)
        assert WorkSearch(query="q", year_from=2020).year_to is None
        assert WorkSearch(query="q", year_to=2020).year_from is None
        for year in (MIN_YEAR - 1, MAX_YEAR + 1, 0, -2020, True, 2020.0, "2020"):
            with pytest.raises(InvalidRequestError):
                WorkSearch(query="q", year_from=year)  # type: ignore[arg-type]
            with pytest.raises(InvalidRequestError):
                WorkSearch(query="q", year_to=year)  # type: ignore[arg-type]

    def test_the_first_year_after_the_last_is_refused(self) -> None:
        """The design's edge case "year_from after year_to": refused, not swapped."""
        assert WorkSearch(query="q", year_from=2020, year_to=2020).year_from == 2020
        with pytest.raises(InvalidRequestError, match="first year"):
            WorkSearch(query="q", year_from=2021, year_to=2020)

    def test_the_order_is_one_of_three(self) -> None:
        """SCH-02."""
        assert WorkSearch(query="q").sort is WorkSort.RELEVANCE
        assert {sort.value for sort in WorkSort} == {"relevance", "newest", "most_cited"}
        assert WorkSearch(query="q", sort="newest").sort is WorkSort.NEWEST  # type: ignore[arg-type]
        with pytest.raises(InvalidRequestError):
            WorkSearch(query="q", sort="oldest")  # type: ignore[arg-type]

    def test_a_work_is_one_of_seven_kinds(self) -> None:
        """The design's "A work"."""
        kinds = {"article", "preprint", "book", "chapter", "dataset", "thesis", "other"}
        assert {kind.value for kind in WorkType} == kinds


THE_DOI = "10.5555/abc.123"
# DOIs with the characters real ones have, in their one form: the old serial item identifiers of publishers hold
# brackets, colons, angle brackets and a semicolon.
SPECIAL_DOIS = [
    "10.5555/a/b/c",
    "10.5555//a",
    "10.5555/a#b",
    "10.5555/a?b=c",
    "10.5555/100%done",
    "10.5555/a<b>c",
    "10.5555/a;b",
    "10.5555/(a)b",
    "10.5555/(sici)1097-4571(199205)43:4<284::aid-test3>3.0.co;2-0",
    "10.5555/caf\u00e9",
    "10.5555/\u6f22\u5b57",
    "10.5555/a[b]c",
    '10.5555/a"b',
    "10.5555/a{b}c",
    "10.5555/a\\b",
    "10.5555/a|b",
    "10.5555/a^b`c",
    "10.5555/a'b",
    "10.5555/a+b",
    "10.5555/a&b=c",
    "10.5555/a@b:c",
    "10.5555/a$b!c*d",
    "10.5555/a~b_c-d",
    "10.5555/a%2fb",
    "10.5555/%2e%2e/b",
    "10.5555/\U0001f600",
]


_HAS_ESCAPE = re.compile(r"%[0-9a-f]{2}")


def _unescaped(text: str) -> str:
    """``text`` with its escapes read, as the server that gets the address reads them."""
    return re.sub(r"(?:%[0-9A-F]{2})+", lambda run: bytes.fromhex(run[0].replace("%", "")).decode("utf-8"), text)


class TestDoi:
    @pytest.mark.parametrize(
        "pasted",
        [
            "10.5555/abc.123",
            "doi:10.5555/abc.123",
            "DOI: 10.5555/ABC.123",
            "doi 10.5555/abc.123",
            "Doi :10.5555/abc.123",
            "https://doi.org/10.5555/abc.123",
            "http://dx.doi.org/10.5555/abc.123",
            "HTTPS://DOI.ORG/10.5555/Abc.123",
            "doi.org/10.5555/abc.123",
            "https://www.doi.org/10.5555/abc.123",
            "  10.5555/abc.123\n",
            "\u200b10.5555/abc.123\ufeff",
            "10.5555/abc\u200b.123",
            "10.5555/abc.123.",
            "10.5555/abc.123,",
            "10.5555/abc.123;",
            "10.5555/abc.123)",
            "10.5555/abc.123).",
            "10.5555/abc.123.;,",
            "10.5555%2Fabc.123",
            "https://doi.org/10.5555%2fabc%2E123",
        ],
    )
    def test_every_form_people_paste_is_brought_to_one(self, pasted: str) -> None:
        """SCH-02, the design's edge case "every form of a DOI, with capitals, a trailing full stop,
        percent-encoding"."""
        assert normalize_doi(pasted) == THE_DOI

    @pytest.mark.parametrize(
        ("pasted", "doi"),
        [
            ("10.5555/(abc)", "10.5555/(abc)"),
            ("10.5555/a(b)c)", "10.5555/a(b)c"),
            ("10.5555/(abc)).", "10.5555/(abc)"),
            ("10.5555/a)b(c)", "10.5555/a)b(c)"),
            ("10.5555/a(b", "10.5555/a(b"),
            ("10.5555/abc))", "10.5555/abc"),
            ("10.5555/a.b,c;d", "10.5555/a.b,c;d"),
        ],
    )
    def test_a_bracket_that_closes_one_of_its_own_is_part_of_it(self, pasted: str, doi: str) -> None:
        """A sentence adds a closing bracket after a DOI, and a DOI can end with one: only the bracket that closes
        nothing in the DOI goes."""
        assert normalize_doi(pasted) == doi

    @pytest.mark.parametrize("doi", SPECIAL_DOIS)
    def test_the_characters_real_dois_have_are_kept(self, doi: str) -> None:
        """A DOI may hold any character that prints: "/", "#", "?", "%", "<", ">", ";", brackets, and letters of any
        script."""
        assert normalize_doi(f"https://doi.org/{doi_in_path(doi, slashes=True)}") == doi
        assert normalize_doi(doi_address(doi)) == doi
        if not _HAS_ESCAPE.search(doi):  # what reads as an escape is read as one: such a DOI is pasted as an address
            assert normalize_doi(doi) == doi

    @pytest.mark.parametrize(
        ("pasted", "doi"),
        [
            ("10.5555/a%3Cb%3E", "10.5555/a<b>"),
            ("10.5555/a%252Fb", "10.5555/a%2fb"),
            ("10.5555/caf%C3%A9", "10.5555/caf\u00e9"),
            ("10.5555/%E2%82%AC", "10.5555/\u20ac"),
            ("10.5555/%F0%9F%98%80", "10.5555/\U0001f600"),
            ("10.5555/a%zzb", "10.5555/a%zzb"),
            ("10.5555/a%4", "10.5555/a%4"),
            ("10.5555/x%FFy", "10.5555/x%ffy"),
            ("10.5555/x%C3y", "10.5555/x%c3y"),
            ("10.5555/x%ED%A0%80y", "10.5555/x%ed%a0%80y"),
            ("10.5555/x%C0%AFy", "10.5555/x%c0%afy"),
        ],
    )
    def test_escapes_are_read_once(self, pasted: str, doi: str) -> None:
        """An address writes "<" as "%3C": that is read. What is left after one reading is the DOI's own text, and
        escapes that spell no character (bytes that are not UTF-8, a half surrogate, an overlong form) stay."""
        assert normalize_doi(pasted) == doi

    def test_only_the_letters_of_ascii_are_lowered_and_it_is_composed(self) -> None:
        """The DOI system compares names without the case of ASCII letters, and of no others."""
        assert normalize_doi("10.5555/\u00c9COLE") == "10.5555/\u00c9cole"
        assert normalize_doi("10.5555/cafe\u0301") == "10.5555/caf\u00e9"
        # A capital with an accent is one letter however it is spelled, and it is no letter of ASCII.
        assert normalize_doi("10.5555/CAFE\u0301") == normalize_doi("10.5555/CAF\u00c9") == "10.5555/caf\u00c9"

    @pytest.mark.parametrize(
        ("pasted", "doi"),
        [
            ("10.5555/H\u0331", "10.5555/\u1e96"),
            ("10.5555/J\u030c", "10.5555/\u01f0"),
            ("10.5555/\u212a1", "10.5555/k1"),
        ],
    )
    def test_its_one_form_is_the_same_when_read_again(self, pasted: str, doi: str) -> None:
        """A mark composes with a small letter where it does not with the capital, and a sign (the kelvin) is composed
        into a capital: the form does not change with a second reading."""
        assert normalize_doi(pasted) == doi
        assert normalize_doi(doi) == doi
        assert is_doi(doi)

    @pytest.mark.parametrize("doi", ["10.5555/a%2fb", "10.5555/100%41", "10.5555/%2e%2e/x", "10.5555/a+b?c#d"])
    def test_its_address_is_read_back_as_the_same_doi(self, doi: str) -> None:
        """What a person pastes has its escapes read, once: a DOI that holds what reads as one is looked up again by
        its address, which writes its percent sign as an escape."""
        assert is_doi(doi)
        assert normalize_doi(doi_address(doi)) == doi

    @pytest.mark.parametrize(
        "text",
        [
            "",
            " ",
            "doi:",
            "https://doi.org/",
            "10.5555",
            "10.5555/",
            "10.5555/.",
            "11.5555/abc",
            "10.555/abc",
            "10.5555555555/abc",
            "10.abcd/abc",
            "10.\u0661\u0662\u0663\u0664/abc",
            "1055555/abc",
            "abc",
            "10.5555/a b",
            "10.5555/a\tb",
            "10.5555/a\u00a0b",
            "10.5555/a\u3000b",
            "10.5555/a%0Ab",
            "10.5555/a%0ab",
            "10.5555/a%7Fb",
            "10.5555/a%E2%80%8Bb",
            "10.5555/a%E2%80%AEb",
            "10.5555/a/../b",
            "10.5555/../../authors/A1",
            "10.5555/./b",
            "10.5555/a/%2E%2E/b",
            "https://example.com/10.5555/abc",
            "https://doi.org.example.com/10.5555/abc",
            "https://doi.org/abs/10.5555/abc",
            "see 10.5555/abc",
            "10.5555/" + "a" * (MAX_DOI_LENGTH - 7),
            "https://doi.org/10.5555/abc" + " " * MAX_RAW_DOI_LENGTH,
        ],
    )
    def test_what_is_no_doi_is_refused_with_one_message(self, text: str) -> None:
        """SCH-02. The message says what a DOI looks like and repeats nothing of what was sent."""
        with pytest.raises(InvalidRequestError) as refused:
            normalize_doi(text)
        assert refused.value.public_message == NOT_A_DOI
        if not _HAS_ESCAPE.search(text.lower()):  # with one, it is a name an index can give: the tests after this one
            assert not is_doi(text)
            assert doi_or_none(text) is None

    @pytest.mark.parametrize("name", ["10.5555/...", "10.5555/abc.", "10.5555/abc,", "10.5555/abc;", "10.5555/abc)"])
    def test_a_name_that_ends_as_a_sentence_does_is_kept_from_an_index_only(self, name: str) -> None:
        """A full stop after a pasted DOI is the sentence's. A name registered with one at its end is kept when an
        index names it, and cannot be looked up (docs/limitations.md)."""
        assert is_doi(name)
        assert doi_or_none(name) == name
        for pasted in (name, doi_address(name)):
            with contextlib.suppress(InvalidRequestError):
                assert normalize_doi(pasted) != name

    @pytest.mark.parametrize("name", ["10.5555/a%20b", "10.5555/a%00b", "10.5555/a%2fb", "10.5555/%2e%2e/b"])
    def test_a_name_with_what_reads_as_an_escape_is_pasted_as_its_address(self, name: str) -> None:
        """An escape in what a person pastes is read. A name registered with one is kept when an index names it, and
        its address, where the percent sign is itself an escape, gives it back (docs/limitations.md)."""
        assert is_doi(name)
        assert doi_or_none(name) == name
        assert normalize_doi(doi_address(name)) == name
        with contextlib.suppress(InvalidRequestError):
            assert normalize_doi(name) != name

    def test_the_longest_is_300_characters(self) -> None:
        longest = "10.5555/" + "a" * (MAX_DOI_LENGTH - 8)
        assert len(longest) == 300
        assert normalize_doi(longest) == longest

    def test_its_one_form_is_read_as_itself(self) -> None:
        """What a lookup answers with can be pasted into the next one."""
        for doi in [THE_DOI, *(doi for doi in SPECIAL_DOIS if not _HAS_ESCAPE.search(doi))]:
            assert normalize_doi(doi) == doi
        for doi in [THE_DOI, *SPECIAL_DOIS]:
            assert is_doi(doi)
            assert doi_or_none(doi) == doi

    @pytest.mark.parametrize(
        ("given", "doi"),
        [
            ("10.5555/ABC", "10.5555/abc"),
            ("https://doi.org/10.5555/ABC", "10.5555/abc"),
            ("http://dx.doi.org/10.5555/abc", "10.5555/abc"),
            ("https://doi.org/10.5555/a%3Cb", "10.5555/a<b"),
            ("10.5555/a%3Cb", "10.5555/a%3cb"),
            ("10.5555/abc.", "10.5555/abc."),
            ("10.5555/abc)", "10.5555/abc)"),
            (" 10.5555/abc ", "10.5555/abc"),
        ],
    )
    def test_an_index_names_a_doi_as_registered_or_as_an_address(self, given: str, doi: str) -> None:
        """SCH-04. As registered, nothing in it is an escape and nothing after it is a sentence's; as its resolver's
        address, escapes are read once."""
        assert doi_or_none(given) == doi

    @pytest.mark.parametrize(
        "given",
        [None, 5, ["10.5555/abc"], {"doi": "10.5555/abc"}, "", "abc", "10.5555/a b", "10.5555/a/../b", "x" * 5_000],
    )
    def test_what_an_index_names_that_is_no_doi_is_none(self, given: object) -> None:
        assert doi_or_none(given) is None

    def test_in_a_path_only_unreserved_characters_stand_for_themselves(self) -> None:
        """The brief's point 4: "/", "#", "?", "%", "<", ">", ";", brackets and what is not ASCII are escapes."""
        doi = "10.5555/a#b?c%d<e>f;g(h)i"
        assert doi_in_path(doi, slashes=True) == "10.5555/a%23b%3Fc%25d%3Ce%3Ef%3Bg%28h%29i"
        assert doi_in_path(doi, slashes=False) == "10.5555%2Fa%23b%3Fc%25d%3Ce%3Ef%3Bg%28h%29i"
        assert doi_in_path("10.5555/caf\u00e9/\u6f22", slashes=True) == "10.5555/caf%C3%A9/%E6%BC%A2"
        assert doi_in_path("10.5555/a b\x00", slashes=True) == "10.5555/a%20b%00"

    @pytest.mark.parametrize("doi", [THE_DOI, *SPECIAL_DOIS])
    def test_nothing_of_a_doi_is_read_as_part_of_the_address(self, doi: str) -> None:
        """SCH-02: every character is itself or an escape of itself, so the server reads the DOI back and nothing
        else: no query, no fragment, no escape that the DOI's writer chose."""
        for slashes in (True, False):
            path = doi_in_path(doi, slashes=slashes)
            assert re.fullmatch(r"(?:[A-Za-z0-9._~-]|%[0-9A-F]{2}|/)*", path)
            assert ("/" in path) == slashes
            assert _unescaped(path) == doi

    def test_a_half_surrogate_in_what_is_no_doi_does_not_raise(self) -> None:
        assert doi_in_path("10.5555/\ud800", slashes=True) == "10.5555/%3F"

    def test_its_address_is_readable_and_escapes_what_would_end_the_path(self) -> None:
        """A citation prints this address and a page links it."""
        assert doi_address(THE_DOI) == "https://doi.org/10.5555/abc.123"
        assert (
            doi_address("10.5555/(sici)1097-4571(199205)43:4<284::aid-test3>3.0.co;2-0")
            == "https://doi.org/10.5555/(sici)1097-4571(199205)43:4%3C284::aid-test3%3E3.0.co;2-0"
        )
        assert doi_address("10.5555/a#b?c%d+e") == "https://doi.org/10.5555/a%23b%3Fc%25d%2Be"
        assert doi_address("10.5555/caf\u00e9") == "https://doi.org/10.5555/caf%C3%A9"

    @pytest.mark.parametrize("doi", [THE_DOI, *SPECIAL_DOIS])
    def test_its_address_is_in_the_one_form_of_an_address(self, doi: str) -> None:
        """SCH-04: the kernel has nothing to rewrite in it, and reading it back gives the DOI."""
        address = doi_address(doi)
        assert web_address(address) == address
        assert _unescaped(address.removeprefix("https://doi.org/")) == doi

    @pytest.mark.parametrize(
        ("letter", "count", "accepted"),
        [
            ("\u00e9", 292, True),  # 6 characters of the address each: 1,776 in all
            ("\u5b57", 224, True),  # 9 each: 2,040
            ("\u5b57", 225, False),  # 2,049: one more than the kernel takes as an address
            ("\u5b57", 292, False),
            ("\U0001d49c", 168, True),  # 12 each: 2,040
            ("\U0001d49c", 169, False),
            ("\U0001d49c", 292, False),
        ],
    )
    def test_a_doi_whose_address_is_none_is_no_doi(self, letter: str, count: int, accepted: bool) -> None:
        """The review of 49df13c5, finding 1. A DOI has at most 300 characters and an address at most 2,048, and one
        character of a DOI is up to twelve of its address. A DOI is in its one form only when its address is: else a
        work could not hold both, and one such record of an index failed the whole search."""
        doi = "10.1234/" + letter * count
        assert len(doi) <= MAX_DOI_LENGTH
        assert is_doi(doi) is accepted
        assert (web_address(doi_address(doi)) == doi_address(doi)) is accepted
        assert doi_or_none(doi) == (doi if accepted else None)
        assert doi_or_none(f"https://doi.org/{doi}") == (doi if accepted else None)
        if accepted:
            assert normalize_doi(doi) == doi
        else:
            with pytest.raises(InvalidRequestError, match=re.escape(NOT_A_DOI)):
                normalize_doi(doi)
        for make in (Work.from_index, Work.from_caller):
            made = make(id="w1", doi=doi, title="t")
            assert made is not None
            assert (made.doi, made.url) == ((doi, doi_address(doi)) if accepted else (None, None))

    def test_the_address_of_every_doi_is_in_its_one_form(self) -> None:
        """The review of 49df13c5, finding 1, for names drawn from every class of character that the writing of a DOI
        treats apart: for every text ``is_doi`` accepts, the kernel has nothing to rewrite in its address, a work
        holds both, and what is sent in a provider's path is bounded with it."""
        drawn = random.Random(20261225)
        classes: tuple[tuple[str, ...], ...] = (
            tuple("/#?%<>;()[]{}:@!$&'*,=\\^`|\"~"),
            ("%", "%2f", "%2F", "%2e", "%2E%2e", "%25", "%zz", "%c3%a9", "%00"),
            ("+",),
            (".", "..", "/", "//", "/./", "/../", "./", "/.", "..."),
            tuple("()[]{}<>"),
            tuple("abcxyz0189-_"),
            ("\u00e9", "\u00df", "\u044f", "\u03c9"),
            ("\u5b57", "\u3042", "\u20ac", "\u0e01"),
            ("\U0001d49c", "\U0001f600", "\U00020000"),
        )
        lengths = (1, 2, 3, 10, 60, 150, 168, 169, 224, 225, 291, 292, 293, 400)
        accepted = too_long = 0
        for _ in range(1_500):
            units = [unit for units in drawn.sample(classes, drawn.randint(1, 3)) for unit in units]
            length = drawn.choice(lengths)
            name = ""
            while len(name) < length:
                name += drawn.choice(units)
            written = "10.5555/" + name[:length]
            candidates = {written, doi_or_none(written), doi_or_none(f"https://doi.org/{written}")}
            with contextlib.suppress(InvalidRequestError):
                candidates.add(normalize_doi(written))
            for doi in candidates:
                if doi is None:
                    continue
                address = doi_address(doi)
                if not is_doi(doi):
                    too_long += len(doi) <= MAX_DOI_LENGTH and len(address) > MAX_ADDRESS_LENGTH
                    continue
                accepted += 1
                assert web_address(address) == address, repr(doi)
                made = Work.from_index(id="w1", doi=doi)
                assert made is not None
                assert (made.doi, made.url) == (doi, address)
                for slashes in (True, False):
                    assert len(doi_in_path(doi, slashes=slashes)) <= MAX_ADDRESS_LENGTH + 2 * MAX_DOI_LENGTH
        assert accepted > 500  # the draw makes DOIs, and ones that their address alone refuses
        assert too_long > 20


class TestText:
    def test_markup_is_removed_and_entities_are_read(self) -> None:
        """SCH-04, the design's edge case "markup in titles and abstracts (JATS, HTML, entities), made plain text"."""
        assert plain_text("<b>Bold</b> &amp; <i>italic</i>&nbsp;text", 100) == "Bold & italic text"
        assert plain_text("H<sub>2</sub>O and CO<sub>2</sub>, 10<sup>-3</sup>", 100) == "H2O and CO2, 10-3"
        assert plain_text("The <scp>dna</scp> of <it>E. coli</it>", 100) == "The dna of E. coli"
        assert plain_text("&lt;kept&gt; &#x2013; &#8212; &eacute;", 100) == "<kept> \u2013 \u2014 \u00e9"

    def test_the_markup_of_an_abstract_is_removed_and_its_paragraphs_stay_apart(self) -> None:
        """SCH-04: JATS, as Crossref gives an abstract, under whatever prefix the record uses."""
        abstract = (
            "<jats:title>Background</jats:title><jats:p>First <jats:italic>finding</jats:italic>.</jats:p>"
            '<jats:sec id="s2"><jats:p>Second <jats:bold>one</jats:bold>.</jats:p></jats:sec>'
        )
        assert plain_text(abstract, 300) == "Background First finding. Second one."
        assert plain_text("<abstract><p>One.</p><p>Two.</p></abstract>", 300) == "One. Two."
        assert plain_text("<ns0:p>One.</ns0:p><ns0:p>Two.</ns0:p>", 300) == "One. Two."

    def test_a_formula_keeps_its_letters(self) -> None:
        """SCH-04: MathML, with a prefix and without."""
        prefixed = (
            '<mml:math xmlns:mml="http://www.w3.org/1998/Math/MathML"><mml:mi>x</mml:mi><mml:mo>=</mml:mo>'
            "<mml:mn>2</mml:mn></mml:math>"
        )
        assert plain_text(f"Where {prefixed} holds", 300) == "Where x=2 holds"
        assert (
            plain_text("<math><mi>E</mi><mo>=</mo><mi>m</mi><msup><mi>c</mi><mn>2</mn></msup></math>", 300) == "E=mc2"
        )
        assert (
            plain_text(
                "<jats:inline-formula><jats:tex-math><![CDATA[$x^2$]]></jats:tex-math></jats:inline-formula>", 300
            )
            == "$x^2$"
        )

    @pytest.mark.parametrize(
        "text",
        [
            "a < b and c > d",
            "Vec<T> and Map<K, V>",
            "p<0.05",
            "<http://example.com/x>",
            "<3 hearts",
            "std::vector<std::string>",
            "x <- y -> z",
            "see ]]> here",
        ],
    )
    def test_what_only_looks_like_markup_is_text(self, text: str) -> None:
        assert plain_text(text, 100) == text

    def test_one_pass_only(self) -> None:
        """What reads like an entity or a tag after the pass stays as written: the pages show text only."""
        assert plain_text("&amp;lt;i&amp;gt;", 100) == "&lt;i&gt;"
        assert plain_text("&lt;script&gt;alert(1)&lt;/script&gt;", 100) == "<script>alert(1)</script>"

    def test_scripts_styles_and_comments_go_with_their_content(self) -> None:
        text = "A<script>alert(1)</script>B<style>p{}</style>C<!-- hidden -->D"
        assert plain_text(text, 100) == "A B C D"

    def test_control_and_reordering_characters_are_removed(self) -> None:
        """SCH-04: also when written as entities."""
        assert plain_text("safe\u202etxet\u202c \x00name\u200b", 100) == "safetxet name"
        assert plain_text("safe&#x202e;txet&#8236; &#0;name&#x200b;", 100) == "safetxet \ufffdname"

    def test_whitespace_is_one_space(self) -> None:
        assert plain_text("  a \n\n b\t\tc<br/>d  ", 100) == "a b c d"

    def test_it_is_cut_at_the_limit(self) -> None:
        assert plain_text("a" * 40 + "b", 10) == "a" * 9 + ELLIPSIS
        assert plain_text("a" * 10, 10) == "a" * 10

    @pytest.mark.parametrize("value", [None, 5, 5.5, True, ["a"], {"a": 1}, b"bytes"])
    def test_what_is_not_text_is_empty(self, value: object) -> None:
        assert plain_text(value, 100) == ""
        assert as_text(value, 100) == ""

    def test_text_that_is_no_markup_is_only_bounded(self) -> None:
        """What a caller repeats of a work was made plain once: a second pass would read "&lt;" as "<"."""
        assert as_text("&lt;i&gt; <b>x</b>  y\n", 100) == "&lt;i&gt; <b>x</b> y"
        assert as_text("a\u202eb" + "c" * 100, 10) == "ab" + "c" * 7 + ELLIPSIS


class TestCutText:
    """Only ``TEXT_READ_FACTOR`` times the limit is read of a value, so the cut can fall inside markup."""

    def test_only_a_few_times_the_limit_is_read(self) -> None:
        """SCH-04: what is cut away costs nothing."""
        assert plain_text(" " * 10 * TEXT_READ_FACTOR + "after", 10) == ""
        assert plain_text(" " * (10 * TEXT_READ_FACTOR - 5) + "after", 10) == "after"

    @pytest.mark.parametrize("hidden", ["<script>", "<style>", "<!--"])
    def test_a_hidden_element_that_ends_past_the_cut_is_dropped(self, hidden: str) -> None:
        assert plain_text(f"Shown {hidden}" + "x" * 200 + "</script></style>--> never", 10) == "Shown" + ELLIPSIS

    def test_a_tag_that_the_cut_splits_is_dropped(self) -> None:
        assert plain_text("Title <a " + "href='x' " * 50 + ">link</a>", 10) == "Title" + ELLIPSIS

    def test_an_entity_that_the_cut_splits_is_dropped(self) -> None:
        read = 10 * TEXT_READ_FACTOR
        assert plain_text("a&amp;b" + " " * (read - 10) + "&eac" + "ute; after", 10) == "a&b" + ELLIPSIS
        assert plain_text("a" + " " * (read - 4) + "&#x" + "2013; after", 10) == "a" + ELLIPSIS

    def test_a_text_of_which_only_the_start_was_read_says_so(self) -> None:
        """Markup can fill what is read before the limit is reached: the line ends in an ellipsis all the same, and
        one that was read whole has none."""
        markup = "<i></i>" * 20
        assert plain_text(f"Short {markup} and more", 10) == "Short" + ELLIPSIS
        assert plain_text("Short <i></i> end", 20) == "Short end"
        assert plain_text("123456789 " + markup + "x", 10) == "123456789" + ELLIPSIS
        assert plain_text("1234567890" + markup + "x", 10) == "123456789" + ELLIPSIS
        assert as_text("Short" + " " * 100 + "more", 10) == "Short" + ELLIPSIS
        assert as_text("Short" + " " * 70 + "more", 10) == "Short more"
        assert as_text("Ends so" + ELLIPSIS + " " * 100 + "more", 10) == "Ends so" + ELLIPSIS
        assert as_text(" " * 100 + "more", 10) == ""

    def test_one_that_never_ends_is_text_when_all_of_it_was_read(self) -> None:
        assert plain_text("a <!-- b", 100) == "a <!-- b"
        assert plain_text("a <script>b", 100) == "a b"

    def test_a_huge_entity_number_is_not_an_error(self) -> None:
        assert plain_text("&#" + "9" * 5_000 + ";", 10_000).startswith("&#99")


class TestInvertedIndex:
    """OpenAlex gives an abstract as each word with the places it stands at (the design's edge case "an abstract
    given as an inverted index with positions that are huge or repeated")."""

    def test_the_words_stand_in_the_order_of_their_places(self) -> None:
        index = {"interest": [2], "Despite": [0], "in": [3, 5], "growing": [1], "open": [4]}
        assert abstract_from_index(index, 100) == "Despite growing interest in open in"

    def test_a_place_that_no_word_stands_at_is_no_error(self) -> None:
        assert abstract_from_index({"a": [0], "b": [7]}, 100) == "a b"

    def test_an_empty_index_is_no_abstract(self) -> None:
        assert abstract_from_index({}, 100) == ""
        assert abstract_from_index({"a": []}, 100) == ""

    @pytest.mark.parametrize(
        "index",
        [
            None,
            [],
            "text",
            5,
            {"a": "0"},
            {"a": 0},
            {"a": [0.0]},
            {"a": ["0"]},
            {"a": [True]},
            {"a": [None]},
            {"a": [[0]]},
            {"a": [-1]},
            {"a": [MAX_INDEX_POSITIONS]},
            {"a": [10**30]},
            {"a": [0, 0]},
            {"a": [0], "b": [0]},
            {"a": [0], "b": [1, 2, 1]},
            {1: [0]},
            {"a": [0], "b": None},
        ],
    )
    def test_places_that_are_no_sane_sequence_give_no_abstract(self, index: object) -> None:
        """Not a guess at what was meant: a place that is no whole number, below zero, past what an abstract holds, or
        named twice."""
        assert abstract_from_index(index, 100) == ""

    def test_its_markup_goes_when_the_work_is_made(self) -> None:
        index = {"<jats:p>Start": [0], "&amp;": [1], "end</jats:p>": [2]}
        assert work(abstract=abstract_from_index(index, MAX_ABSTRACT_LENGTH)).abstract == "Start & end"

    def test_only_what_can_be_kept_is_joined(self) -> None:
        index = {f"word{place}": [place] for place in range(50_000)}
        read = 10 * TEXT_READ_FACTOR
        assert read < len(abstract_from_index(index, 10)) <= 2 * read
        assert len(abstract_from_index({"w" * 1_000_000: [0], "x": [1]}, 10)) == read + 1

    def test_an_abstract_longer_than_what_is_read_says_that_it_was_cut(self) -> None:
        """Its markup can fill what is read: the reader of the text needs to know that more followed."""
        words = ["<jats:italic></jats:italic>"] * 1_000 + ["end"]
        index = {f"{word}{place}": [place] for place, word in enumerate(words)}
        assert work(abstract=abstract_from_index(index, MAX_ABSTRACT_LENGTH)).abstract.endswith(ELLIPSIS)
        whole = {"One": [0], "<jats:italic>word</jats:italic>": [1]}
        assert work(abstract=abstract_from_index(whole, MAX_ABSTRACT_LENGTH)).abstract == "One word"
        exact = {"a" * (MAX_ABSTRACT_LENGTH * TEXT_READ_FACTOR - 2): [0], "b": [1]}
        assert len(abstract_from_index(exact, MAX_ABSTRACT_LENGTH)) == MAX_ABSTRACT_LENGTH * TEXT_READ_FACTOR


class TestDates:
    @pytest.mark.parametrize(
        ("parts", "date"),
        [
            ((2021,), "2021"),
            ((2021, 3), "2021-03"),
            ((2021, 3, 9), "2021-03-09"),
            ((2021, None, 9), "2021"),
            ((2021, 13, 1), "2021"),
            ((2021, 0, 1), "2021"),
            ((2021, 3, 0), "2021-03"),
            ((2021, 3, 32), "2021-03"),
            ((2021, 2, 30), "2021-02"),
            ((2021, 2, 29), "2021-02"),
            ((2020, 2, 29), "2020-02-29"),
            ((2021, "3", 1), "2021"),
            ((2021, 3, "9"), "2021-03"),
            ((2021, True, 1), "2021"),
            ((MIN_YEAR, 1, 1), "1000-01-01"),
            ((MAX_YEAR, 12, 31), "2100-12-31"),
        ],
    )
    def test_a_date_is_as_exact_as_its_parts(self, parts: tuple[object, ...], date: str) -> None:
        """The design's edge case "partial dates": a year, a year and a month, or a day; never more than is said."""
        assert partial_date(*parts) == date

    @pytest.mark.parametrize("year", [None, "2021", 2021.0, True, MIN_YEAR - 1, MAX_YEAR + 1, 0, -5, 20210, [2021]])
    def test_what_is_no_year_is_no_date(self, year: object) -> None:
        assert partial_date(year, 3, 9) is None

    @pytest.mark.parametrize(
        ("written", "date"),
        [
            ("2021", "2021"),
            ("2021-03", "2021-03"),
            ("2021-03-09", "2021-03-09"),
            ("2021-13", "2021"),
            ("2021-00-10", "2021"),
            ("2021-02-30", "2021-02"),
        ],
    )
    def test_a_written_date_is_read_as_far_as_it_is_one(self, written: str, date: str) -> None:
        assert read_date(written) == date

    @pytest.mark.parametrize(
        "written",
        [None, 2021, "", "21", "2021-3-9", "2021/03/09", "2021-03-09T00:00:00", " 2021", "2021 ", "0999", "20211",
         "\uff12\uff10\uff12\uff11", "spring 2021", "2021-03-", "2021--09"],
    )  # fmt: skip
    def test_anything_else_is_no_date(self, written: object) -> None:
        assert read_date(written) is None


class TestOrcid:
    @pytest.mark.parametrize(
        ("given", "orcid"),
        [
            ("0000-0001-2345-6789", "0000-0001-2345-6789"),
            ("https://orcid.org/0000-0001-2345-6789", "0000-0001-2345-6789"),
            ("http://orcid.org/0000-0001-2345-6789", "0000-0001-2345-6789"),
            (" 0000-0001-2345-6789\n", "0000-0001-2345-6789"),
            ("0000-0000-0000-0001", "0000-0000-0000-0001"),
            ("0000-0000-0000-001X", "0000-0000-0000-001X"),
            ("https://orcid.org/0000-0000-0000-001x", "0000-0000-0000-001X"),
        ],
    )
    def test_it_is_its_sixteen_characters(self, given: str, orcid: str) -> None:
        assert read_orcid(given) == orcid

    @pytest.mark.parametrize(
        "given",
        [None, 5, "", "0000-0001-2345-6788", "0000-0000-0000-0010", "0000000123456789", "0000-0001-2345-678",
         "https://example.com/0000-0001-2345-6789", "https://orcid.org/0000-0001-2345-6789/works", "x" * 100,
         "\u0660000-0001-2345-6789"],
    )  # fmt: skip
    def test_one_whose_check_does_not_fit_or_that_is_none_is_dropped(self, given: object) -> None:
        assert read_orcid(given) is None


class TestAuthors:
    def test_parts_an_index_names_apart_are_kept_apart(self) -> None:
        """SCH-04. A citation writes "Family, Given" only from these."""
        made = Author.from_index(family="Quillfeather", given="Ada", orcid="https://orcid.org/0000-0001-2345-6789")
        assert made == Author(name="Ada Quillfeather", family="Quillfeather", given="Ada", orcid="0000-0001-2345-6789")
        suffixed = Author.from_index(family="Quillfeather", given="Ada B.", suffix="Jr.")
        assert suffixed == Author(name="Ada B. Quillfeather Jr.", family="Quillfeather", given="Ada B.", suffix="Jr.")
        assert Author.from_index(family="Plotinus") == Author(name="Plotinus", family="Plotinus")

    @pytest.mark.parametrize(
        "name",
        [
            "Ada Quillfeather",
            "Quillfeather, Ada",
            "Society for Imaginary Research",
            "Institute of Things, North Branch",
        ],
    )
    def test_a_name_that_came_as_one_string_stays_one(self, name: str) -> None:
        """The design's edge case "names as 'Family, Given' and as one string": no rule says where a name divides, or
        that it is a person's, so a comma in it divides nothing."""
        assert Author.from_index(name=name) == Author(name=name)

    def test_the_parts_come_before_the_whole_name(self) -> None:
        made = Author.from_index(name="A. Quillfeather", family="Quillfeather", given="Ada")
        assert made is not None
        assert made.name == "Ada Quillfeather"
        assert Author.from_index(given="Zed") == Author(name="Zed")

    def test_a_name_is_plain_text_of_bounded_length(self) -> None:
        """SCH-04."""
        marked = Author.from_index(name="<i>Ada</i> &amp; \u202eCo\x00")
        assert marked == Author(name="Ada & Co")
        long = Author.from_index(name="a" * 500)
        assert long is not None
        assert long.name == "a" * (MAX_NAME_LENGTH - 1) + ELLIPSIS
        parts = Author.from_index(family="f" * 500, given="g" * 500)
        assert parts is not None
        assert (len(parts.family), len(parts.given), len(parts.name)) == (200, 200, 200)

    @pytest.mark.parametrize("name", [None, "", "   ", "\u200b", 5, ["Ada"], "<i></i>"])
    def test_an_author_without_a_name_is_none(self, name: object) -> None:
        assert Author.from_index(name=name) is None

    def test_a_bad_orcid_is_left_out_and_the_author_stays(self) -> None:
        assert Author.from_index(name="Ada Quillfeather", orcid="0000-0001-2345-6788") == Author(
            name="Ada Quillfeather"
        )

    def test_a_name_a_caller_repeats_is_text_already(self) -> None:
        assert Author.from_caller(name="<i>Ada</i> &amp; Co") == Author(name="<i>Ada</i> &amp; Co")
        assert Author.from_caller(name="x", family="Quillfeather", given="Ada\nB.") == Author(
            name="Ada B. Quillfeather", family="Quillfeather", given="Ada B."
        )

    @pytest.mark.parametrize(
        "fields",
        [
            {"name": ""},
            {"name": "a\nb"},
            {"name": "a\u202eb"},
            {"name": " a"},
            {"name": "a" * (MAX_NAME_LENGTH + 1)},
            {"name": "a", "given": "b"},
            {"name": "a", "suffix": "Jr."},
            {"name": "a", "family": "b\tc"},
            {"name": "a", "orcid": "0000-0001-2345-6788"},
            {"name": "a", "orcid": "https://orcid.org/0000-0001-2345-6789"},
        ],
    )
    def test_an_author_cannot_be_made_of_anything_else(self, fields: dict[str, str]) -> None:
        """Whoever makes an ``Author`` by hand gets the same promise as a page does."""
        with pytest.raises(ValueError, match="author"):
            Author(**fields)


class TestByline:
    """SCH-04: the authors of a work are bounded in number, and the answer says how many were left out."""

    def read(self, record: object) -> Author | None:
        self.reads += 1
        return None if record is None else Author(name=f"Author {record}")

    def setup_method(self) -> None:
        self.reads = 0

    def test_a_short_list_is_kept_whole(self) -> None:
        byline = Byline.of([1, 2, 3], self.read)
        assert byline == Byline(authors=(author("Author 1"), author("Author 2"), author("Author 3")))
        assert Byline.of(list(range(MAX_AUTHORS)), self.read).left_out == 0
        assert Byline.of([], self.read) == Byline()

    def test_a_work_with_3000_authors_keeps_fifty_and_its_last(self) -> None:
        """The design's edge case "a work with 3,000 authors". Only those that are kept are read."""
        byline = Byline.of(list(range(3_000)), self.read)
        assert [a.name for a in byline.authors] == [f"Author {n}" for n in range(MAX_AUTHORS)]
        assert byline.left_out == 2_950
        assert byline.last == author("Author 2999")
        assert self.reads == MAX_AUTHORS + 1

    def test_one_more_than_fifty_leaves_out_the_last(self) -> None:
        byline = Byline.of(list(range(MAX_AUTHORS + 1)), self.read)
        assert (len(byline.authors), byline.left_out, byline.last) == (50, 1, author("Author 50"))

    def test_a_list_that_an_index_cut_names_no_last_author(self) -> None:
        """OpenAlex lists the first hundred authors of a work in a search, and says how many there are."""
        byline = Byline.of(list(range(100)), self.read, total=2_932, complete=False)
        assert (len(byline.authors), byline.left_out, byline.last) == (50, 2_882, None)
        assert Byline.of(list(range(100)), self.read, total=2_932).last is None
        assert Byline.of(list(range(100)), self.read, complete=False).last is None
        assert Byline.of(list(range(3)), self.read, total=7, complete=False) == Byline(
            authors=(author("Author 0"), author("Author 1"), author("Author 2")), left_out=4
        )

    @pytest.mark.parametrize("total", [None, "2932", 2932.0, True, -1, 5, 2**60])
    def test_a_total_that_is_no_count_of_them_is_not_believed(self, total: object) -> None:
        byline = Byline.of(list(range(60)), self.read, total=total)
        assert (byline.left_out, byline.last) == (10, author("Author 59"))

    def test_an_entry_without_a_name_is_no_author(self) -> None:
        assert Byline.of([None, 1, None, 2], self.read).authors == (author("Author 1"), author("Author 2"))


class TestWork:
    def test_what_an_index_sends_is_made_plain(self) -> None:
        """SCH-04: titles, venues, abstracts and the rest are text without markup."""
        made = work(
            title="A <i>new</i> method &amp; more",
            venue="<b>Journal</b> of Tests",
            abstract="<jats:p>We test.</jats:p><jats:p>It works.</jats:p>",
            publisher="Imaginary <scp>Press</scp>",
            volume="<b>12</b>",
            issue=" 3 ",
        )
        assert (made.title, made.venue) == ("A new method & more", "Journal of Tests")
        assert (made.abstract, made.publisher) == ("We test. It works.", "Imaginary Press")
        assert (made.volume, made.issue) == ("12", "3")

    def test_each_text_has_its_bound(self) -> None:
        """SCH-04: an abstract has at most 3,000 characters."""
        made = work(title="t" * 5_000, venue="v" * 5_000, abstract="a" * 50_000, publisher="p" * 5_000, volume="9" * 99)
        assert made.title == "t" * (MAX_TITLE_LENGTH - 1) + ELLIPSIS
        assert made.venue == "v" * (MAX_VENUE_LENGTH - 1) + ELLIPSIS
        assert made.abstract == "a" * (MAX_ABSTRACT_LENGTH - 1) + ELLIPSIS
        assert (len(made.publisher), len(made.volume)) == (200, MAX_DETAIL_LENGTH)
        assert MAX_ABSTRACT_LENGTH == 3_000

    def test_a_work_without_a_title_authors_or_a_year_is_a_work(self) -> None:
        """The design's edge case."""
        bare = work()
        assert bare == Work(id="W1")
        assert (bare.title, bare.authors, bare.year, bare.published, bare.doi, bare.url) == (
            "",
            (),
            None,
            None,
            None,
            None,
        )
        assert (bare.type, bare.cited_by, bare.retracted, bare.abstract) == (WorkType.OTHER, None, None, "")

    @pytest.mark.parametrize("identity", [None, "", "   ", 5, ["W1"], "\u200b"])
    def test_one_without_an_id_is_none(self, identity: object) -> None:
        assert Work.from_index(id=identity, title="A title") is None

    def test_the_id_is_text_of_bounded_length(self) -> None:
        assert work(id=" W1\x00 ").id == "W1"
        assert len(work(id="W" * 999).id) == 200

    @pytest.mark.parametrize(
        ("given", "doi"),
        [
            ("10.5555/ABC", "10.5555/abc"),
            ("https://doi.org/10.5555/ABC", "10.5555/abc"),
            ("nonsense", None),
            (None, None),
            (105555, None),
        ],
    )
    def test_its_doi_is_in_its_one_form_or_left_out(self, given: object, doi: str | None) -> None:
        assert work(doi=given).doi == doi

    def test_a_work_with_a_doi_is_at_its_doi(self) -> None:
        """The DOI's address is stable and at one known host: what the index says beside it is not used."""
        made = work(doi="10.5555/A<B", url="https://publisher.example/article/1")
        assert made.url == "https://doi.org/10.5555/a%3Cb"
        assert (
            work(doi="nonsense", url="https://publisher.example/article/1").url == "https://publisher.example/article/1"
        )

    @pytest.mark.parametrize(
        ("given", "kept"),
        [
            ("https://example.com/paper.pdf", "https://example.com/paper.pdf"),
            ("http://example.com", "http://example.com/"),
            (" https://EXAMPLE.com/a b ", "https://example.com/a%20b"),
            ("https://example.com/caf\u00e9", "https://example.com/caf%C3%A9"),
            ("javascript:alert(1)", None),
            ("data:text/html,<script>alert(1)</script>", None),
            ("ftp://example.com/paper.pdf", None),
            ("file:///etc/passwd", None),
            ("//example.com/paper.pdf", None),
            ("/paper.pdf", None),
            ("https://user:password@example.com/", None),
            ("https://user@example.com/", None),
            ("https:///paper.pdf", None),
            ("https://exa mple.com/", None),
            ("", None),
            (None, None),
            (5, None),
            (["https://example.com/"], None),
        ],
    )
    def test_an_address_is_kept_only_as_http_with_a_host_and_no_credentials(
        self, given: object, kept: str | None
    ) -> None:
        """SCH-04, the design's edge case "a result's address that is not http(s)": the address and the free copy's."""
        made = work(url=given, open_access_url=given)
        assert (made.url, made.open_access_url) == (kept, kept)

    @pytest.mark.parametrize(
        ("fields", "published", "year"),
        [
            ({"published": "2021-03-09"}, "2021-03-09", 2021),
            ({"published": "2021-03"}, "2021-03", 2021),
            ({"published": "2021"}, "2021", 2021),
            ({"year": 2019}, "2019", 2019),
            ({"published": "2021-03-09", "year": 1999}, "2021-03-09", 2021),
            ({"published": "nonsense", "year": 2019}, "2019", 2019),
            ({"published": "2021-13-40"}, "2021", 2021),
            ({"published": "2021-02-30"}, "2021-02", 2021),
            ({"year": 20_199}, None, None),
            ({"year": "2019"}, None, None),
            ({"year": 2019.0}, None, None),
            ({"published": 20210309}, None, None),
            ({}, None, None),
        ],
    )
    def test_its_date_is_as_exact_as_the_index_and_its_year_is_that_dates(
        self, fields: dict[str, object], published: str | None, year: int | None
    ) -> None:
        """The design's edge case "partial dates"."""
        made = work(**fields)
        assert (made.published, made.year) == (published, year)

    @pytest.mark.parametrize(
        ("given", "kept"), [(5, 5), (0, 0), (-1, None), ("5", None), (True, None), (5.0, None), (2**60, None)]
    )
    def test_a_count_of_citations_is_a_count_or_left_out(self, given: object, kept: int | None) -> None:
        assert work(cited_by=given).cited_by == kept

    @pytest.mark.parametrize(
        ("given", "kept"), [(True, True), (False, False), (None, None), ("yes", None), (1, None), (0, None)]
    )
    def test_retracted_is_what_the_index_says_or_not_known(self, given: object, kept: bool | None) -> None:
        """The design's edge case "a work marked as retracted". An index that does not say leaves it open."""
        assert work(retracted=given).retracted is kept

    @pytest.mark.parametrize(
        ("fields", "pages"),
        [
            ({"pages": "116 - 135"}, "116-135"),
            ({"pages": "116\u2013135"}, "116-135"),
            ({"pages": "116\u2014135"}, "116-135"),
            ({"pages": "116\u2212135"}, "116-135"),
            ({"pages": "379", "last_page": "423"}, "379-423"),
            ({"pages": 379, "last_page": 423}, "379-423"),
            ({"pages": "e0123456", "last_page": "e0123456"}, "e0123456"),
            ({"pages": "e0123456"}, "e0123456"),
            ({"pages": "S1-S10"}, "S1-S10"),
            ({"pages": "1-2-3"}, "1-2-3"),
            ({"pages": "12-"}, "12-"),
            ({"last_page": "9"}, "9"),
            ({"pages": "<b>5</b>&ndash;9"}, "5-9"),
            ({}, ""),
        ],
    )
    def test_pages_have_one_spelling(self, fields: dict[str, object], pages: str) -> None:
        """A range is two ends and a hyphen, however the index wrote it; anything else is as it is."""
        assert work(**fields).pages == pages
        assert page_range("7", "7") == "7"

    def test_a_volume_or_an_issue_may_come_as_a_number(self) -> None:
        made = work(volume=12, issue=3)
        assert (made.volume, made.issue) == ("12", "3")
        assert work(volume=True, issue=1.5).volume == ""

    @pytest.mark.parametrize(
        "fields",
        [
            {"id": ""},
            {"id": "a\nb"},
            {"title": "a\nb"},
            {"title": "a\u202eb"},
            {"title": "t" * (MAX_TITLE_LENGTH + 1)},
            {"abstract": "a  b"},
            {"venue": " v"},
            {"pages": "1\t2"},
            {"doi": "10.5555/ABC"},
            {"doi": "https://doi.org/10.5555/abc"},
            {"doi": "10.5555/a b"},
            {"url": "javascript:alert(1)"},
            {"url": "https://EXAMPLE.com/"},
            {"open_access_url": "https://user:password@example.com/"},
            {"authors": tuple(Author(name=f"Author {n}") for n in range(MAX_AUTHORS + 1))},
            {"authors_left_out": -1},
            {"last_author": Author(name="Zed")},
            {"year": 2021},
            {"published": "2021"},
            {"published": "2021", "year": 2020},
            {"published": "2021-13", "year": 2021},
            {"published": "21", "year": 21},
            {"cited_by": -1},
            {"type": "article"},
        ],
    )
    def test_a_work_cannot_be_made_of_anything_else(self, fields: dict[str, object]) -> None:
        """SCH-04: whoever makes a ``Work`` by hand, another module among them, gets what a page relies on."""
        with pytest.raises(ValueError, match="work"):
            Work(**{"id": "W1", **fields})  # type: ignore[arg-type]

    def rich(self) -> Work:
        byline = Byline(
            authors=(
                Author.from_index(family="Quillfeather", given="Ada", suffix="Jr."),
                Author(name="Bram Tindlewick"),
            ),  # type: ignore[arg-type]
            left_out=7,
            last=Author(name="Zed Marrowby", orcid="0000-0001-2345-6789"),
        )
        return work(
            id="W42",
            title="On <i>things</i>",
            byline=byline,
            published="2021-03",
            venue="Journal of Tests",
            type=WorkType.ARTICLE,
            abstract="We test.",
            url="https://publisher.example/article/42",
            open_access_url="https://repository.example/42.pdf",
            cited_by=12,
            retracted=False,
            volume="12",
            issue="3",
            pages="116-135",
            publisher="Imaginary Press",
        )

    def test_a_work_a_caller_repeats_is_the_same_work(self) -> None:
        """SCH-02: the citations route takes works as a search returned them."""
        for made in (self.rich(), work(), work(doi="10.5555/a<b", title="A title", year=1999)):
            fields = {f.name: getattr(made, f.name) for f in dataclasses.fields(made)}
            assert Work.from_caller(**fields) == made

    def test_what_a_caller_repeats_is_bounded_again_and_is_no_markup(self) -> None:
        """It is input from outside like any other, and it was made plain once already."""
        repeated = Work.from_caller(
            id="W1",
            title="&lt;i&gt; <b>kept</b>\nas text\u202e",
            abstract="a" * 50_000,
            authors=[Author.from_caller(name="<i>Ada</i>"), None],
            authors_left_out=-5,
            last_author=Author(name="Zed"),
            url="javascript:alert(1)",
            cited_by=-1,
            year=1999,
            published="2021-13",
        )
        assert repeated is not None
        assert repeated.title == "&lt;i&gt; <b>kept</b> as text"
        assert len(repeated.abstract) == MAX_ABSTRACT_LENGTH
        assert repeated.authors == (Author(name="<i>Ada</i>"),)
        assert (repeated.authors_left_out, repeated.last_author) == (0, None)
        assert (repeated.url, repeated.cited_by) == (None, None)
        assert (repeated.published, repeated.year) == ("2021", 2021)

    def test_a_caller_cannot_give_a_doi_another_address(self) -> None:
        repeated = Work.from_caller(id="W1", doi="10.5555/abc", url="https://elsewhere.example/")
        assert repeated is not None
        assert repeated.url == "https://doi.org/10.5555/abc"

    def test_a_caller_cannot_send_more_authors_than_a_work_holds(self) -> None:
        many = [Author(name=f"Author {n}") for n in range(500)]
        repeated = Work.from_caller(id="W1", authors=many)
        assert repeated is not None
        assert len(repeated.authors) == MAX_AUTHORS


# -- Whatever is given (the review of 49df13c5, finding 2) ---------------------------------------------------------

# The characters over which two rules that clean a text can differ: every kind of space, and what shows nothing.
_SPACES = tuple(
    " \t\n\r\x0b\x0c\x1c\x1d\x1e\x1f\x85\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009"
    "\u200a\u2028\u2029\u202f\u205f\u3000"
)
_SELECTORS = ("\ufe00", "\ufe0e", "\ufe0f", "\u180b", "\u180d", "\u180f", "\U000e0100", "\U000e01ef")
_JOINERS = ("\u200c", "\u200d", "\u200e", "\u200f", "\u061c", "\u180e")
_TAG_CHARACTERS = ("\U000e0001", "\U000e0020", "\U000e0041", "\U000e007f")
_MARKS = ("\u0301", "\u0331", "\u0308", "\u20e3", "\u034f")
_KEYCAPS = ("#\ufe0f\u20e3", "1\ufe0f\u20e3", "*\ufe0f\u20e3", "#\ufe0f", "9\ufe0e")
_CONTROLS = ("\x00", "\x01", "\x08", "\x1b", "\x7f", "\x80", "\x9f", "\u00ad", "\u200b", "\u2060", "\ufeff")
_REORDERING = ("\u202e", "\u202a", "\u2066", "\u2069", "\ufff9", "\ufffb")
_SURROGATES = ("\ud800", "\udbff", "\udc00", "\udc80", "\udfff")
_LETTERS = ("a", "B", "\u00e9", "\u5b57", "\U0001f600", "1", ".", ",", "-", "(", ")", "/")
_MARKUP = ("<b>", "</jats:p>", "<br/>", "&amp;", "&#x202e;", "&#xfe0f;", "&nbsp;", "&#12288;", "<!--", "-->", "<", "&")
_POOLS = (
    _SPACES,
    _SELECTORS,
    _JOINERS,
    _TAG_CHARACTERS,
    _MARKS,
    _KEYCAPS,
    _CONTROLS,
    _REORDERING,
    _SURROGATES,
    _LETTERS,
    _MARKUP,
)
# What a field can be given that is no text: JSON has all but the last three.
_NOT_TEXT = (None, True, False, 0, -1, 7, 2021, 10**30, 10**5_000, 1.5, float("nan"), float("inf"), [], ["a"], {})
_NOT_JSON = ({"a": 1}, b"bytes", (1, 2), object())
# What begins a value that a field can keep, so that the draw reaches what follows the first check.
_BEGINNINGS = ("", "", "", "10.5555/", "https://doi.org/10.5555/", "https://example.com/", "2021-03-", "W")
_LENGTHS = (0, 1, 2, 3, 5, 12, 40, 250, 600, 5_000, 30_000)


def _hostile_text(drawn: random.Random) -> str:
    """A text of a few of the kinds above, mixed, from nothing to longer than what is read of any field: a few of
    their characters in a drawn order, as often as the length takes."""
    units = [unit for pool in drawn.sample(_POOLS, drawn.randint(1, 4)) for unit in pool]
    run = "".join(drawn.choice(units) for _ in range(drawn.randint(1, 24)))
    length = drawn.choice(_LENGTHS)
    return drawn.choice(_BEGINNINGS) + (run * (length // len(run) + 1))[:length]


def _hostile_value(drawn: random.Random) -> object:
    return drawn.choice(_NOT_TEXT + _NOT_JSON) if drawn.random() < 0.2 else _hostile_text(drawn)


_SELECTOR_AFTER_SPACE = re.compile(r"(?<=\s)[\u180b-\u180d\u180f\ufe00-\ufe0f\U000e0100-\U000e01ef]+")


def _selector_after_any_space_is_idle(text: str, limit: int) -> str:
    """The rule the kernel is getting on another branch: a selector after a space of any kind selects nothing."""
    return one_line(_SELECTOR_AFTER_SPACE.sub("", text), limit)


def _never_settles(text: str, limit: int) -> str:
    """A rule that is none: each time it is applied, a line loses its last character."""
    return one_line(text, limit)[:-1]


# The rule of this branch's kernel, the one it is getting, and one that no text but the empty one satisfies.
_RULES = {
    "this kernel": one_line,
    "a kernel where a selector after any space is idle": _selector_after_any_space_is_idle,
    "a kernel whose rule never settles": _never_settles,
}
_SETTLING = [name for name in _RULES if name != "a kernel whose rule never settles"]

_WORK_TEXTS = ("title", "venue", "abstract", "volume", "issue", "pages", "publisher")
_WORK_FIELDS = ("id", *_WORK_TEXTS, "doi", "year", "published", "url", "open_access_url", "cited_by", "retracted")
_AUTHOR_FIELDS = ("name", "family", "given", "suffix", "orcid")


def _under(monkeypatch: pytest.MonkeyPatch, rule: str) -> Callable[[str, int], str]:
    """The pack's domain with ``rule`` as the kernel's ``one_line``."""
    for module in (domain_text, domain_works):
        monkeypatch.setattr(module, "one_line", _RULES[rule])
    return _RULES[rule]


def _repeated(made: Work) -> Work | None:
    """``made`` as a caller sends it back to have it cited."""
    fields = {field.name: getattr(made, field.name) for field in dataclasses.fields(made)}
    return Work.from_caller(**fields)


class TestWhateverIsGiven:
    """The review of 49df13c5, finding 2: ``Work.from_index``, ``Work.from_caller``, ``Author.from_index`` and
    ``Author.from_caller`` return a work, an author or ``None``, whatever they are given. ``Work`` and ``Author``
    check their texts with the kernel's ``one_line``; on this branch that rule changes some lines once more when it is
    applied again, so what was made plain once was refused. Every test here holds under this branch's rule and under
    the one it is getting."""

    @pytest.mark.parametrize("rule", _SETTLING)
    @pytest.mark.parametrize(
        ("given", "kept"),
        [
            ("a\u3000\ufe0fb", "a b"),
            ("a\u00a0\ufe0fb", "a b"),
            ("\u2003\ufe0fb", "b"),
            ("a\u3000\ufe0f\ufe0f\u3000b", "a b"),
            ("a\u2028\ufe0f\u200d\ufe0fb", "a \u200db"),
            ("a&#12288;&#xfe0f;b", "a b"),
            ("a<br/>\ufe0fb", "a b"),
        ],
    )
    def test_a_selector_after_a_space_of_any_kind_goes(
        self, given: str, kept: str, rule: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The cases of the finding, by name: a variation selector after a space that is not ASCII stayed when the
        text was cleaned and went when it was checked."""
        _under(monkeypatch, rule)
        markup = "&" in given or "<" in given
        for text in (plain_text,) if markup else (plain_text, as_text):
            assert text(given, 100) == kept
            made = Work.from_index(id="w1", **dict.fromkeys(_WORK_TEXTS, given), text=text)  # type: ignore[arg-type]
            assert made is not None
            assert {getattr(made, name) for name in _WORK_TEXTS} == {kept}
            named = Author.from_index(name=given, text=text)
            parted = Author.from_index(family=given, given=given, suffix=given, text=text)
            assert named is not None
            assert parted is not None
            assert named.name == kept
            assert (parted.family, parted.given, parted.suffix, parted.name) == (
                kept,
                kept,
                kept,
                f"{kept} {kept} {kept}",
            )
        if not markup:  # an id is never markup, and neither is what a caller repeats
            repeated = Work.from_caller(id=given, title=given, authors=[Author.from_caller(name=given)])
            assert repeated is not None
            assert (repeated.id, repeated.title, repeated.authors) == (kept, kept, (Author(name=kept),))

    @pytest.mark.parametrize("rule", _RULES)
    def test_a_text_that_was_made_plain_is_one_the_kernel_leaves_alone(
        self, rule: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """What ``plain_text`` and ``as_text`` return is what ``Work`` checks for: a line of at most the limit that
        the kernel's rule, applied again, does not change. Under a rule that never settles, that is the empty text."""
        check = _under(monkeypatch, rule)
        drawn = random.Random(20261225)
        kept = 0
        for _ in range(300):
            value = _hostile_text(drawn)
            for limit in (MAX_SUFFIX_LENGTH, MAX_NAME_LENGTH, MAX_ABSTRACT_LENGTH):
                for text in (plain_text, as_text):
                    line = text(value, limit)
                    assert check(line, limit) == line, repr(value[:200])
                    assert len(line) <= limit
                    kept += bool(line)
        assert (kept > 500) is (rule in _SETTLING)

    @pytest.mark.parametrize("rule", _RULES)
    def test_a_work_and_an_author_are_made_of_anything_or_not_at_all(
        self, rule: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Every field of an index's record and of a caller's work, given text of every kind and what is no text."""
        _under(monkeypatch, rule)
        drawn = random.Random(20261226)
        works = authors = 0
        for _ in range(250):
            people: list[object] = []
            for _ in range(drawn.choice((0, 1, 2, 55))):
                fields = {name: _hostile_value(drawn) for name in _AUTHOR_FIELDS}
                for make in (Author.from_index, Author.from_caller):
                    author = make(**fields)
                    assert author is None or isinstance(author, Author)
                    people.append(author)
                    authors += author is not None
            records = [_hostile_value(drawn) for _ in range(drawn.choice((0, 1, 3, 120)))]
            byline = Byline.of(
                drawn.choice((records, _hostile_value(drawn))),  # type: ignore[arg-type]
                lambda record: Author.from_index(name=record, orcid=record),
                total=_hostile_value(drawn),
                complete=drawn.random() < 0.5,
            )
            fields = {name: _hostile_value(drawn) for name in _WORK_FIELDS}
            kind = drawn.choice((*WorkType, _hostile_value(drawn)))
            made = Work.from_index(
                **fields,  # type: ignore[arg-type]
                byline=drawn.choice((byline, None, _hostile_value(drawn))),  # type: ignore[arg-type]
                type=kind,  # type: ignore[arg-type]
                last_page=_hostile_value(drawn),
            )
            repeated = Work.from_caller(
                **fields,  # type: ignore[arg-type]
                authors=drawn.choice((people, _hostile_value(drawn))),  # type: ignore[arg-type]
                authors_left_out=_hostile_value(drawn),
                last_author=drawn.choice((*people, None, _hostile_value(drawn))),  # type: ignore[arg-type]
                type=kind,  # type: ignore[arg-type]
            )
            for work_made in (made, repeated):
                assert work_made is None or isinstance(work_made, Work)
                works += work_made is not None
        assert (works > 100 and authors > 200) is (rule in _SETTLING)

    @pytest.mark.parametrize("rule", _SETTLING)
    def test_a_work_that_was_made_is_made_again_of_itself(self, rule: str, monkeypatch: pytest.MonkeyPatch) -> None:
        """SCH-05: what a search returned is what the citations route takes back, unchanged."""
        _under(monkeypatch, rule)
        drawn = random.Random(20261227)
        compared = 0
        for _ in range(300):
            people = [Author.from_index(**{name: _hostile_value(drawn) for name in _AUTHOR_FIELDS}) for _ in range(3)]
            byline = Byline.of(
                people, lambda made: made if isinstance(made, Author) else None, total=drawn.choice((3, 90))
            )
            made = Work.from_index(
                **{name: _hostile_value(drawn) for name in _WORK_FIELDS},  # type: ignore[arg-type]
                byline=byline,
                type=drawn.choice(tuple(WorkType)),
            )
            if made is not None:
                assert _repeated(made) == made
                compared += 1
        assert compared > 150

    def test_under_a_rule_that_never_settles_a_text_is_left_out(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Whatever the kernel's rule is, a text is one that rule leaves alone, or it is not kept: a work without
        an id is none, and nothing raises."""
        _under(monkeypatch, "a kernel whose rule never settles")
        assert plain_text("A title", MAX_TITLE_LENGTH) == as_text("A title", MAX_TITLE_LENGTH) == ""
        assert Work.from_index(id="w1", title="A title") is None
        assert Author.from_index(name="Ada Quillfeather") is None
        assert Author.from_caller(family="Quillfeather", given="Ada") is None

    @pytest.mark.parametrize(
        "fields",
        [
            {"volume": 10**5_000},  # a number too long to be written as text
            {"issue": -3},
            {"pages": float("nan")},
            {"type": "article"},
            {"type": None},
            {"byline": "Ada Quillfeather"},
            {"byline": Byline(authors=("Ada", None, 5), left_out="many", last="Zed")},  # type: ignore[arg-type]
            {"byline": Byline(left_out=-1, last=Author(name="Zed"))},
            {"cited_by": 10**30},
            {"year": 10**5_000},
            {"published": 20210309},
            {"retracted": "yes"},
            {"doi": 10.5555},
            {"url": ["https://example.com/"]},
        ],
    )
    def test_a_part_that_is_not_what_it_should_be_is_left_out(self, fields: dict[str, object]) -> None:
        assert Work.from_index(id="w1", title="A title", **fields) == Work(id="w1", title="A title")  # type: ignore[arg-type]

    def test_of_a_byline_the_authors_are_kept_and_nothing_else(self) -> None:
        mixed = Byline(authors=(Author(name="Ada"), "Bram", None, Author(name="Cleo")), left_out=2.5)  # type: ignore[arg-type]
        made = Work.from_index(id="w1", byline=mixed)
        assert made == Work(id="w1", authors=(Author(name="Ada"), Author(name="Cleo")))

    @pytest.mark.parametrize("authors", [None, 5, "Ada", {"name": "Ada"}, [None, "Ada", 5, {"name": "Ada"}]])
    def test_a_caller_s_authors_that_are_none_are_left_out(self, authors: object) -> None:
        repeated = Work.from_caller(id="w1", authors=authors, last_author="Zed", authors_left_out="3")  # type: ignore[arg-type]
        assert repeated == Work(id="w1")

    @pytest.mark.parametrize("records", [None, 5, "Ada", {"name": "Ada"}, b"Ada"])
    def test_authors_that_are_no_list_are_none(self, records: object) -> None:
        assert Byline.of(records, lambda record: Author(name="Ada")) == Byline()  # type: ignore[arg-type]

    def test_an_address_is_kept_only_in_the_form_the_kernel_leaves_alone(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The same promise for an address, whatever the kernel's rule for one is: under a rule that changes what it
        gave itself, no address is kept, and nothing raises."""
        made = Work.from_index(
            id="w1", url="HTTPS://Example.COM/a/../b c", open_access_url="https://example.com/%7e{x}"
        )
        assert made is not None
        assert (made.url, made.open_access_url) == ("https://example.com/b%20c", "https://example.com/%7e%7Bx%7D")

        def longer_each_time(text: str) -> str | None:
            address = web_address(text)
            return None if address is None else f"{address}/more"

        monkeypatch.setattr(domain_works, "web_address", longer_each_time)
        unsettled = Work.from_index(id="w1", url="https://example.com/a", open_access_url="https://example.com/b")
        assert unsettled is not None
        assert (unsettled.url, unsettled.open_access_url) == (None, None)


def numbered(number: int, **fields: object) -> Work:
    return work(**{"id": f"W{number}", "title": f"Work {number}", **fields})


def ids(works: tuple[Work, ...]) -> list[str]:
    return [found.id for found in works]


class TestFiltering:
    def test_the_same_work_twice_is_one(self) -> None:
        """SCH-04, the design's edge case "the same DOI twice in one answer": by its DOI, else by its id; the first
        stays."""
        works = [
            numbered(1, doi="10.5555/a"),
            numbered(2, doi="https://doi.org/10.5555/A"),
            numbered(3),
            numbered(3, title="Again"),
            numbered(1, doi="10.5555/other"),
            numbered(4, doi="10.5555/b"),
        ]
        kept = filter_works(works, WorkSearch(query="q"))
        assert ids(kept) == ["W1", "W3", "W4"]
        assert kept[1].title == "Work 3"

    def test_the_years_are_applied_to_what_came_back(self) -> None:
        """An index may lack the filter or apply it loosely. A work whose year is not known fits no year."""
        works = [
            numbered(1, year=2018),
            numbered(2, year=2019),
            numbered(3, published="2020-06"),
            numbered(4),
            numbered(5, year=2021),
        ]
        assert ids(filter_works(works, WorkSearch(query="q", year_from=2019, year_to=2020))) == ["W2", "W3"]
        assert ids(filter_works(works, WorkSearch(query="q", year_from=2020))) == ["W3", "W5"]
        assert ids(filter_works(works, WorkSearch(query="q", year_to=2018))) == ["W1"]
        assert ids(filter_works(works, WorkSearch(query="q"))) == ["W1", "W2", "W3", "W4", "W5"]

    def test_only_works_with_a_free_copy_are_kept_when_asked(self) -> None:
        works = [
            numbered(1),
            numbered(2, open_access_url="https://repository.example/2.pdf"),
            numbered(3, open_access_url="ftp://x"),
        ]
        assert ids(filter_works(works, WorkSearch(query="q", open_access=True))) == ["W2"]
        assert ids(filter_works(works, WorkSearch(query="q"))) == ["W1", "W2", "W3"]

    def test_no_more_than_count_are_returned(self) -> None:
        works = (numbered(n) for n in range(1_000_000))
        assert ids(filter_works(works, WorkSearch(query="q", count=3))) == ["W0", "W1", "W2"]

    def test_nothing_in_gives_nothing_out(self) -> None:
        assert filter_works([], WorkSearch(query="q")) == ()


class TestSorting:
    """An order an index lacks is applied to what it returned (the plan)."""

    def test_the_newest_first_with_dates_of_any_exactness(self) -> None:
        works = [
            numbered(1, published="2020"),
            numbered(2, published="2021-03-09"),
            numbered(3),
            numbered(4, published="2021-03"),
            numbered(5, published="2020-12-31"),
            numbered(6, published="2021-03-09"),
        ]
        assert ids(sorted_works(works, WorkSort.NEWEST)) == ["W2", "W6", "W4", "W5", "W1", "W3"]

    def test_the_most_cited_first_and_the_uncounted_last(self) -> None:
        works = [
            numbered(1, cited_by=3),
            numbered(2),
            numbered(3, cited_by=0),
            numbered(4, cited_by=40),
            numbered(5, cited_by=3),
        ]
        assert ids(sorted_works(works, WorkSort.MOST_CITED)) == ["W4", "W1", "W5", "W3", "W2"]

    def test_relevance_is_the_index_s_own_order(self) -> None:
        works = [numbered(2, cited_by=1), numbered(1, cited_by=9)]
        assert ids(sorted_works(works, WorkSort.RELEVANCE)) == ["W2", "W1"]


# The most a provider's answer can hold (``adapters.http.MAX_RESPONSE_BYTES``): a title, a name or an address can be
# as long as all of it.
_ANSWER = 8_000_000
# What repeated makes a hard input: one character, a mark that never ends, and combining marks (normalization has to
# sort those of two classes).
_HOSTILE_UNITS = {
    "a letter": "a",
    "a space": " ",
    "an angle bracket": "<",
    "an ampersand": "&",
    "a percent sign": "%",
    "an escape": "%41",
    "half an escape": "%C3",
    "a dot": ".",
    "a slash": "/",
    "a closing bracket": ")",
    "a joiner": "\u200d",
    "a selector": "\ufe0f",
    "a combining mark": "\u0301",
    "marks of two classes": "\u0301\u0316",
    "a comment that never ends": "<!--",
    "a script that never ends": "<script>",
    "a style that never ends": "<style ",
    "an end tag that never ends": "<script></scrip",
    "a tag that never ends": "<a ",
    "a name of a tag that never ends": "<a",
    "an element of a namespace that never ends": "<jats:p ",
    "a prefix that never ends": "<jats:",
    "the mark of a formula's source": "<![CDATA[",
    "an entity that never ends": "&#",
}


def _largest(unit: str, length: int = _ANSWER) -> str:
    return (unit * (length // len(unit) + 1))[:length]


def _cpu_seconds(run: Callable[[], object]) -> float:
    """The CPU time this thread spends in ``run``, which the machine's other work does not add to."""
    started = time.thread_time()
    run()
    return time.thread_time() - started


@pytest.mark.parametrize("unit", _HOSTILE_UNITS.values(), ids=_HOSTILE_UNITS)
class TestTheLargestInputs:
    """No deadline is checked inside one call, so the work on text from outside grows no faster than the text."""

    def test_removing_markup(self, unit: str) -> None:
        """SCH-04: with the limits a work's texts have. Under each, the largest text, which is cut, and the longest
        that is read whole, where a mark that never ends stays as text."""
        largest = _largest(unit)
        limits = (MAX_TITLE_LENGTH, MAX_NAME_LENGTH, MAX_VENUE_LENGTH, MAX_ABSTRACT_LENGTH, MAX_DETAIL_LENGTH)
        texts = [(text, limit) for limit in limits for text in (largest, largest[: limit * TEXT_READ_FACTOR])]
        assert _cpu_seconds(lambda: [plain_text(text, limit) for text, limit in texts]) < 2.0
        assert _cpu_seconds(lambda: [as_text(text, limit) for text, limit in texts]) < 2.0

    def test_bringing_a_doi_to_its_one_form(self, unit: str) -> None:
        """SCH-02: the longest text the route takes, alone and after what begins a DOI; one far too long; and the
        longest DOI written into a path."""
        longest = _largest(unit, MAX_RAW_DOI_LENGTH)
        candidates = [
            longest,
            ("10.5555/" + longest)[:MAX_RAW_DOI_LENGTH],
            ("https://doi.org/10.5555/" + longest)[:MAX_RAW_DOI_LENGTH],
        ]
        whole = _largest(unit)

        def read() -> None:
            for text in (*candidates, whole):
                with contextlib.suppress(InvalidRequestError):
                    normalize_doi(text)
                doi_or_none(text)
                is_doi(text)
            for text in candidates:
                doi_in_path(text, slashes=True)
                doi_address(text)

        assert _cpu_seconds(read) < 0.5

    def test_reading_the_longest_query_the_route_takes(self, unit: str) -> None:
        """SCH-02: it is normalized before it is counted."""
        query = _largest(unit, MAX_RAW_QUERY_LENGTH)
        assert _cpu_seconds(lambda: normalize_query(query)) < 0.5

    def test_making_a_work_of_the_largest_answer(self, unit: str) -> None:
        """SCH-04: every text of a work as long as the whole answer, and 3,000 authors with such names."""
        largest = _largest(unit)

        def read() -> None:
            byline = Byline.of(
                [largest] * 3_000,
                lambda name: Author.from_index(name=name, family=name, given=name, suffix=name, orcid=name),
            )
            Work.from_index(
                id=largest,
                doi=largest,
                title=largest,
                byline=byline,
                year=largest,
                published=largest,
                venue=largest,
                abstract=largest,
                url=largest,
                open_access_url=f"https://example.com/{largest[:2_000]}",
                cited_by=largest,
                volume=largest,
                issue=largest,
                pages=largest,
                last_page=largest[:-1],
                publisher=largest,
            )
            read_date(largest)
            read_orcid(largest)

        assert _cpu_seconds(read) < 2.0

    def test_rebuilding_an_abstract_of_one_huge_word(self, unit: str) -> None:
        """SCH-04: a word as long as the answer, and the answer cut into words."""
        largest = _largest(unit)
        words = {f"{unit}{place}": [place] for place in range(50_000)}

        def read() -> None:
            work(abstract=abstract_from_index({largest: [0], "after": [1]}, MAX_ABSTRACT_LENGTH))
            work(abstract=abstract_from_index(words, MAX_ABSTRACT_LENGTH))

        assert _cpu_seconds(read) < 2.0


class TestTheLargestIndex:
    """The plan's CPU-time rule for the rebuilding of an abstract: linear in the index, whatever its places are."""

    @pytest.mark.parametrize(
        "index",
        [
            {"word": list(range(MAX_INDEX_POSITIONS))},
            {"word": list(range(MAX_INDEX_POSITIONS - 1, -1, -1))},
            {f"w{place}": [place] for place in range(MAX_INDEX_POSITIONS)},
            {f"w{place}": [MAX_INDEX_POSITIONS - 1 - place] for place in range(MAX_INDEX_POSITIONS)},
            {"first": [0], "last": [MAX_INDEX_POSITIONS - 1]},
            {"word": [0] * 1_000_000},
            {"word": list(range(1_000_000))},
            {"word": [10**30] * 100_000},
            {f"w{place}": [0] for place in range(200_000)},
        ],
        ids=["one word everywhere", "its places backwards", "as many words as places", "words backwards",
             "two words far apart", "one place a million times", "a million places", "huge places", "every word at one place"],
    )  # fmt: skip
    def test_it_is_rebuilt_or_refused_in_linear_time(self, index: dict[str, list[int]]) -> None:
        assert _cpu_seconds(lambda: abstract_from_index(index, MAX_ABSTRACT_LENGTH)) < 1.0

    def test_the_bound_holds_for_what_is_kept(self) -> None:
        index = {"word": list(range(MAX_INDEX_POSITIONS))}
        assert len(work(abstract=abstract_from_index(index, MAX_ABSTRACT_LENGTH)).abstract) == MAX_ABSTRACT_LENGTH
