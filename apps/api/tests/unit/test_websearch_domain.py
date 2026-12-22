"""The rules of web search (WEB-02, WEB-04): what a query may hold, and what of a provider's answer is kept.

Everything a provider returns is text from strangers. These rules decide what of it reaches a page, another
module or the assistant.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.kernel.errors import InvalidRequestError
from app.modules.websearch.domain import (
    MAX_DOMAINS,
    MAX_QUERY_LENGTH,
    MAX_RESULTS,
    MAX_SNIPPET_LENGTH,
    MAX_TITLE_LENGTH,
    Freshness,
    SearchResult,
    WebSearch,
    filter_results,
    normalize_domain,
    normalize_query,
    parse_published,
    plain_text,
)


def result(url: str, title: str = "A page", snippet: str = "Words", published: object = None) -> SearchResult:
    built = SearchResult.from_provider(url=url, title=title, snippet=snippet, published=published)
    assert built is not None, f"{url} was dropped"
    return built


def dropped(url: object) -> bool:
    return SearchResult.from_provider(url=url, title="A page", snippet="Words", published=None) is None


class TestQuery:
    def test_it_is_composed_and_single_spaced_without_control_characters(self) -> None:
        """WEB-02: the query is normalized before anything counts its length."""
        decomposed = "cafe\u0301"  # an e and a combining accent
        assert normalize_query(f"  {decomposed}\t\tand\n\r \u00a0tea ") == "caf\u00e9 and tea"
        assert normalize_query("a\x00b\x07c\x1bd\x7fe\x9ff") == "abcdef"
        # A lone surrogate, which JSON can carry, would break the encoding of the answer.
        assert normalize_query("a\ud800b") == "ab"

    @pytest.mark.parametrize("query", ["", "   ", "\n\t", "\x00\x01\x02", "\u00a0\u2028"])
    def test_one_of_only_spaces_and_control_characters_is_empty_and_refused(self, query: str) -> None:
        """WEB-02: a query has at least one character after normalization."""
        assert normalize_query(query) == ""
        with pytest.raises(InvalidRequestError):
            WebSearch(query=query)

    def test_its_length_is_counted_after_normalization(self) -> None:
        """WEB-02: 1 to 400 characters after normalization."""
        assert len(WebSearch(query="a" * MAX_QUERY_LENGTH).query) == MAX_QUERY_LENGTH
        assert WebSearch(query="a   b" * 100).query == "a b" * 100  # 500 characters as sent, 300 once collapsed
        assert WebSearch(query=("e\u0301" * MAX_QUERY_LENGTH)).query == "\u00e9" * MAX_QUERY_LENGTH
        with pytest.raises(InvalidRequestError):
            WebSearch(query="a" * (MAX_QUERY_LENGTH + 1))


class TestSearchBounds:
    def test_count_is_1_to_20_and_8_by_default(self) -> None:
        """WEB-02: 1 to 20 results."""
        assert WebSearch(query="x").count == 8
        assert WebSearch(query="x", count=1).count == 1
        assert WebSearch(query="x", count=MAX_RESULTS).count == MAX_RESULTS
        for count in (0, -1, MAX_RESULTS + 1):
            with pytest.raises(InvalidRequestError):
                WebSearch(query="x", count=count)

    def test_freshness_is_one_of_four(self) -> None:
        """WEB-02: a filter on how recent a page is."""
        assert [f.value for f in Freshness] == ["day", "week", "month", "year"]
        assert WebSearch(query="x").freshness is None

    @pytest.mark.parametrize("field", ["include_domains", "exclude_domains"])
    def test_at_most_ten_domains_to_include_and_ten_to_exclude(self, field: str) -> None:
        """WEB-02: at most ten domains to include and ten to exclude."""
        ten = tuple(f"site{n}.example.com" for n in range(MAX_DOMAINS))
        assert getattr(WebSearch(query="x", **{field: ten}), field) == ten
        with pytest.raises(InvalidRequestError):
            WebSearch(query="x", **{field: (*ten, "one.example.org")})

    @pytest.mark.parametrize("field", ["include_domains", "exclude_domains"])
    def test_a_domain_of_another_module_is_checked_too(self, field: str) -> None:
        """WEB-02: the rules hold for every caller, not only for the route."""
        assert getattr(WebSearch(query="x", **{field: ("WWW.Example.COM.",)}), field) == ("example.com",)
        with pytest.raises(InvalidRequestError):
            WebSearch(query="x", **{field: ("https://example.com/",)})


class TestDomainNames:
    @pytest.mark.parametrize(
        ("given", "kept"),
        [
            ("example.com", "example.com"),
            ("  Docs.Example.COM  ", "docs.example.com"),
            ("www.example.com.", "example.com"),
            ("b\u00fccher.de", "xn--bcher-kva.de"),
            ("xn--bcher-kva.de", "xn--bcher-kva.de"),
        ],
    )
    def test_a_host_name_is_lower_case_ascii_without_www(self, given: str, kept: str) -> None:
        """WEB-02."""
        assert normalize_domain(given) == kept

    @pytest.mark.parametrize(
        "given",
        [
            "",
            "example",
            "https://example.com",
            "example.com/path",
            "example.com:443",
            "user@example.com",
            "*.example.com",
            "exa mple.com",
            "a..com",
            "-a.com",
            "a-.com",
            "a_b.com",
            "a" * 64 + ".com",
            ".".join(["a" * 60] * 5),
        ],
    )
    def test_anything_else_is_refused(self, given: str) -> None:
        """WEB-02: a scheme, a path, a port or a wildcard is not a domain, and is not guessed at."""
        with pytest.raises(InvalidRequestError):
            normalize_domain(given)


class TestAddresses:
    @pytest.mark.parametrize(
        "url",
        [
            "http://example.com",
            "https://example.com/a/b?c=1#d",
            "https://www.example.com:8443/a",
            "https://[2001:db8::1]/a",
            "https://b\u00fccher.de/seite",
        ],
    )
    def test_an_http_address_with_a_host_is_kept_as_it_came(self, url: str) -> None:
        """WEB-04."""
        assert result(url).url == url

    def test_surrounding_space_is_not_part_of_it(self) -> None:
        """WEB-04."""
        assert result("  https://example.com/a \n").url == "https://example.com/a"

    @pytest.mark.parametrize(
        "url",
        [
            None,
            5,
            "",
            "   ",
            "example.com/a",
            "/a/b",
            "//example.com/a",
            "https://",
            "https:///a",
            "javascript:alert(1)",
            "JAVASCRIPT:alert(1)",
            "java\nscript:alert(1)",
            "data:text/html;base64,PHNjcmlwdD4=",
            "vbscript:msgbox(1)",
            "file:///etc/passwd",
            "ftp://example.com/a",
            "mailto:someone@example.com",
            "https://user:secret@example.com/",
            "https://user@example.com/",
            "https://:secret@example.com/",
            "https://@example.com/",
            "https://example.com\\@evil.example/",
            "https://exa mple.com/",
            "https://exa\tmple.com/",
            "https://example.com/a b",
            "https://example.com:99999/",
            "https://example.com:x/",
            "https://[::1/",
            "https://<script>/",
            "https://example.com/" + "a" * 3000,
        ],
    )
    def test_anything_else_is_dropped(self, url: object) -> None:
        """WEB-04: a result is kept only with an http(s) URL that has a host and no credentials."""
        assert dropped(url)

    def test_a_result_cannot_be_made_with_a_bad_address(self) -> None:
        """WEB-04: an adapter cannot pass one on by building a result itself."""
        with pytest.raises(ValueError):
            SearchResult(title="t", url="javascript:alert(1)", snippet="", site="", published_at=None)

    @pytest.mark.parametrize(
        ("url", "site"),
        [
            ("https://example.com/a", "example.com"),
            ("https://WWW.Example.com:8443/a", "example.com"),
            ("https://docs.example.com/a", "docs.example.com"),
            ("https://[2001:db8::1]/a", "2001:db8::1"),
            ("https://www2.example.com/", "www2.example.com"),
        ],
    )
    def test_the_site_is_the_host_without_www(self, url: str, site: str) -> None:
        """WEB-04."""
        assert result(url).site == site


class TestText:
    def test_markup_is_removed_and_entities_are_read(self) -> None:
        """WEB-04: titles and snippets become plain text."""
        assert plain_text("<strong>Fast</strong> &amp; <em>small</em><br/>code &#39;here&#x27;", 100) == (
            "Fast & small code 'here'"
        )
        assert plain_text('<a href="javascript:alert(1)" onclick="x()">link</a>', 100) == "link"
        assert plain_text("before<script>alert(1)</script><style>p{}</style><!-- a note -->after", 100) == (
            "before after"
        )
        assert plain_text("<p>one</p><p>two</p>", 100) == "one two"

    def test_what_only_looks_like_markup_is_text(self) -> None:
        """WEB-04: the page shows text only, so nothing needs to be removed that is not markup."""
        assert plain_text("Vec<T> and a < b > c", 100) == "Vec<T> and a < b > c"
        assert plain_text("&lt;b&gt;literal&lt;/b&gt;", 100) == "<b>literal</b>"
        assert plain_text("a <strongly worded> note", 100) == "a <strongly worded> note"

    def test_control_and_reordering_characters_are_removed(self) -> None:
        """WEB-04: what reorders or hides the text around it has no place in a result."""
        assert plain_text("a\x00b\x1b[31mc\u202e\u2066d\u200fe&#8238;f", 100) == "ab[31mcdef"
        assert plain_text("x\ud800y", 100) == "xy"

    def test_whitespace_is_one_space(self) -> None:
        """WEB-04."""
        assert plain_text("  a \n\n\t b\u00a0\u2028c ", 100) == "a b c"

    def test_it_is_cut_at_the_limit(self) -> None:
        """WEB-04: bounded length, 300 characters of title and 1,000 of snippet."""
        assert MAX_TITLE_LENGTH == 300 and MAX_SNIPPET_LENGTH == 1_000
        cut = plain_text("x" * 500, 300)
        assert len(cut) == 300 and cut.endswith("\u2026")
        assert plain_text("x" * 300, 300) == "x" * 300
        kept = result("https://example.com", title="t" * 500, snippet="s" * 5000)
        assert (len(kept.title), len(kept.snippet)) == (300, 1_000)

    @pytest.mark.parametrize("value", [None, 5, ["a"], {"a": 1}, b"bytes"])
    def test_what_is_not_text_is_empty(self, value: object) -> None:
        """WEB-04."""
        assert plain_text(value, 100) == ""

    def test_a_page_without_a_title_is_named_after_its_site(self) -> None:
        """WEB-04: a result is never shown as a link without a name."""
        for title in (None, "", "   ", "<b></b>"):
            built = SearchResult.from_provider(
                url="https://www.example.com/a", title=title, snippet=None, published=None
            )
            assert built is not None
            assert (built.title, built.snippet) == ("example.com", "")


class TestDates:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            ("2025-04-12T14:22:41", datetime(2025, 4, 12, 14, 22, 41, tzinfo=UTC)),  # no zone: UTC (Brave)
            ("2025-04-12T14:22:41.000Z", datetime(2025, 4, 12, 14, 22, 41, tzinfo=UTC)),  # Exa
            ("2025-04-12T16:22:41+02:00", datetime(2025, 4, 12, 14, 22, 41, tzinfo=UTC)),
            ("2025-04-12", datetime(2025, 4, 12, tzinfo=UTC)),
            ("Tue, 11 Mar 2025 17:00:00 GMT", datetime(2025, 3, 11, 17, 0, tzinfo=UTC)),  # Tavily
        ],
    )
    def test_the_providers_forms_are_read_as_utc(self, value: str, expected: datetime) -> None:
        """WEB-04."""
        assert parse_published(value) == expected

    @pytest.mark.parametrize(
        "value",
        [None, "", "  ", "yesterday", "2 days ago", "13/45/2025", 1_700_000_000, "0001-01-01T00:00:00+05:00"],
    )
    def test_anything_else_has_no_date(self, value: object) -> None:
        """WEB-04: a date that cannot be read is absent, never guessed."""
        assert parse_published(value) is None


class TestFiltering:
    def urls(self, results: tuple[SearchResult, ...]) -> list[str]:
        return [r.url for r in results]

    def test_included_domains_match_the_host_and_its_subdomains_only(self) -> None:
        """WEB-02: a filter the provider lacks is applied to what it returned."""
        found = [
            result("https://example.com/a"),
            result("https://docs.example.com/b"),
            result("https://www.example.com/c"),
            result("https://notexample.com/d"),
            result("https://example.com.evil.test/e"),
        ]
        search = WebSearch(query="x", include_domains=("example.com",))
        assert self.urls(filter_results(found, search)) == [r.url for r in found[:3]]

    def test_excluded_domains_are_dropped(self) -> None:
        """WEB-02."""
        found = [result("https://a.test/1"), result("https://sub.b.test/2"), result("https://c.test/3")]
        search = WebSearch(query="x", exclude_domains=("a.test", "b.test"))
        assert self.urls(filter_results(found, search)) == ["https://c.test/3"]

    def test_a_domain_in_another_script_is_compared_in_its_ascii_form(self) -> None:
        """WEB-02."""
        found = [result("https://b\u00fccher.de/1"), result("https://xn--bcher-kva.de/2"), result("https://c.de/3")]
        search = WebSearch(query="x", include_domains=("b\u00fccher.de",))
        assert self.urls(filter_results(found, search)) == ["https://b\u00fccher.de/1", "https://xn--bcher-kva.de/2"]

    def test_duplicates_are_found_without_fragment_and_tracking_parameters(self) -> None:
        """WEB-04: duplicates are dropped, and the first one wins."""
        found = [
            result("https://example.com/a?id=1&utm_source=x#top", title="first"),
            result("https://EXAMPLE.com:443/a?utm_medium=y&id=1&gclid=2&fbclid=3", title="same"),
            result("https://example.com/a?id=1#other", title="same too"),
            result("https://example.com/a?id=2", title="another page"),
            result("http://example.com/a?id=1", title="another scheme"),
            result("https://example.com", title="root"),
            result("https://example.com/", title="the same root"),
        ]
        assert [r.title for r in filter_results(found, WebSearch(query="x", count=20))] == [
            "first",
            "another page",
            "another scheme",
            "root",
        ]

    def test_no_more_than_count_are_returned(self) -> None:
        """WEB-02."""
        found = [result(f"https://example.com/{n}") for n in range(10)]
        assert len(filter_results(found, WebSearch(query="x", count=3))) == 3

    def test_nothing_in_gives_nothing_out(self) -> None:
        """WEB-02."""
        assert filter_results([], WebSearch(query="x")) == ()
