"""The scholarly indexes' adapters (SCH-01, SCH-03, SCH-04, SCH-06): what each index receives, what is made of its
answer, how its failures are told apart, and that neither the key, the operator's contact address, the query nor the DOI
is ever written down.

Every call goes to a stub on the loopback address or to a fake transport: the evidence is mocked, and what the indexes
really answer is taken from their documentation (docs/limitations.md).
"""

from __future__ import annotations

import json
import logging
import random
import re
import time
import traceback
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    DomainError,
    InvalidRequestError,
    ProviderRejectedError,
)
from app.kernel.text import one_line
from app.modules.scholar.adapters import (
    CrossrefIndex,
    HttpScholarIndex,
    MockIndex,
    OpenAlexIndex,
    SemanticScholarIndex,
    crossref,
    mock,
    openalex,
    semantic_scholar,
)
from app.modules.scholar.adapters import http as adapter_http
from app.modules.scholar.domain import Author, Work, WorkSearch, WorkSort, WorkType, filter_works
from app.modules.scholar.domain import works as domain_works
from tests.stub_server import Recorded, stub_server

KEY = "canary-scholar-key-not-real-000"
CONTACT = "canary.operator@example.com"
QUERY = "CANARYQUERY rare diseases of a neighbour"
DOI = "10.5555/canarydoi.123"
ORCID = "0000-0001-2345-6789"  # its check fits; ORCID gives out no iD this low
SECRETS = ("CANARY", "rare", "neighbour", KEY, "canary.operator", "canarydoi", "index.invalid")

INDEXES = {"openalex": OpenAlexIndex, "crossref": CrossrefIndex, "semantic_scholar": SemanticScholarIndex}
CALLS = ("search", "lookup")


def index(provider: str, url: str = "https://index.invalid", **options: Any) -> Any:
    """An adapter for ``url`` that waits for nothing between attempts."""
    options = {
        "sleep": lambda _s: None,
        "jitter": lambda delay: delay,
        "api_key": KEY,
        "contact_email": CONTACT,
    } | options
    return INDEXES[provider](timeout_seconds=options.pop("timeout", 10.0), base_url=url, **options)


class Streaming(httpx.MockTransport):
    """A fake transport whose answers are streams, as a server's are: the adapter reads the bytes as they arrive."""

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        response = super().handle_request(request)
        if not response.is_stream_consumed:
            return response
        return httpx.Response(response.status_code, headers=response.headers, stream=httpx.ByteStream(response.content))


def answering(provider: str, handler: Callable[[httpx.Request], httpx.Response], **options: Any) -> Any:
    """An adapter whose client answers through ``handler``, and is otherwise as the adapter made it: with its headers,
    and following a redirect or not as it would."""
    built = index(provider, **options)
    built._client = httpx.Client(
        base_url="https://index.invalid",
        headers=built._client.headers,
        follow_redirects=built._client.follow_redirects,
        transport=Streaming(handler),
    )
    return built


def run(built: Any, call: str) -> Any:
    return built.search(WorkSearch(query=QUERY)) if call == "search" else built.lookup(DOI)


def fails(provider: str, response: Callable[[], httpx.Response], call: str = "search") -> tuple[DomainError, int]:
    """The error a search, or a lookup, raises when every answer is ``response``, and how many calls were made."""
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return response()

    with pytest.raises(DomainError) as raised:
        run(answering(provider, handler), call)
    return raised.value, calls


def answer(provider: str, records: list[Any]) -> dict[str, Any]:
    """A search's answer with ``records``, in the provider's envelope."""
    if provider == "openalex":
        return {"meta": {"count": len(records), "timed_out": False}, "results": records}
    if provider == "crossref":
        return {
            "status": "ok",
            "message-type": "work-list",
            "message": {"total-results": len(records), "items": records},
        }
    return {"total": len(records), "offset": 0, "data": records}


def one(provider: str, record: Any) -> Any:
    """A lookup's answer with ``record``, in the provider's envelope."""
    return {"status": "ok", "message-type": "work", "message": record} if provider == "crossref" else record


def found(provider: str, record: dict[str, Any]) -> Work:
    """The work an adapter makes of one record that a search returned."""
    body = answer(provider, [record])
    [work] = answering(provider, lambda _r: httpx.Response(200, json=body)).search(WorkSearch(query="x"))
    assert isinstance(work, Work)
    return work


def sent(request: Recorded) -> tuple[str, dict[str, str]]:
    """The path of a recorded request and its parameters, as a server reads them."""
    url = httpx.URL(f"http://stub{request.path}")
    return url.path, dict(url.params)


OPENALEX_WORK = {
    "id": "https://openalex.org/W1",
    "doi": "https://doi.org/10.5555/ABC.1",
    "display_name": "A <i>first</i> work &amp; more",
    "type": "article",
    "publication_date": "2021-03-09",
    "publication_date_precision": "day",
    "publication_year": 2021,
    "biblio": {"volume": "12", "issue": "3", "first_page": "101", "last_page": "118"},
    "abstract_inverted_index": {"About": [0], "the": [1], "work.": [2]},
    "authorships": [
        {
            "author": {
                "id": "https://openalex.org/A1",
                "display_name": "Ada Quillfeather",
                "orcid": f"https://orcid.org/{ORCID}",
            },
            "raw_author_name": "A. Quillfeather",
        },
        {"author": {"display_name": None}, "raw_author_name": "Bram van der Tindle"},
    ],
    "is_authors_truncated": False,
    "primary_location": {
        "landing_page_url": "https://example.com/a",
        "source": {"display_name": "Journal of Imaginary Results", "host_organization_name": "Imaginary Press"},
    },
    "open_access": {"is_oa": True, "oa_url": "https://example.org/a.pdf"},
    "cited_by_count": 42,
    "is_retracted": False,
    "is_pulled": False,
}
CROSSREF_WORK = {
    "DOI": "10.5555/ABC.1",
    "title": ["A <i>first</i> work &amp; more"],
    "author": [
        {"given": "Ada", "family": "Quillfeather", "ORCID": f"https://orcid.org/{ORCID}", "sequence": "first"},
        {"name": "Society for Imaginary Research", "sequence": "additional"},
    ],
    "issued": {"date-parts": [[2021, 3, 9]]},
    "container-title": ["Journal of Imaginary Results"],
    "type": "journal-article",
    "abstract": "<jats:title>Abstract</jats:title><jats:p>About the <jats:italic>work</jats:italic>.</jats:p>",
    "URL": "https://doi.org/10.5555/abc.1",
    "is-referenced-by-count": 42,
    "page": "101-118",
    "volume": "12",
    "issue": "3",
    "publisher": "Imaginary Press",
    "license": [{"URL": "https://creativecommons.org/licenses/by/4.0/", "content-version": "vor", "delay-in-days": 0}],
}
SEMANTIC_SCHOLAR_WORK = {
    "paperId": "paper1",
    "externalIds": {"DOI": "10.5555/ABC.1", "CorpusId": 1},
    "url": "https://www.semanticscholar.org/paper/paper1",
    "title": "A <i>first</i> work &amp; more",
    "abstract": "About the work.",
    "venue": "Journal of Imaginary Results",
    "year": 2021,
    "publicationDate": "2021-03-09",
    "citationCount": 42,
    "openAccessPdf": {"url": "https://example.org/a.pdf", "status": "GREEN"},
    "publicationTypes": ["JournalArticle"],
    "journal": {"name": "J. Imag. Res.", "volume": "12", "pages": "101 - 118"},
    "authors": [{"authorId": "1", "name": "Ada Quillfeather"}, {"authorId": None, "name": "Bram van der Tindle"}],
}
WORKS = {"openalex": OPENALEX_WORK, "crossref": CROSSREF_WORK, "semantic_scholar": SEMANTIC_SCHOLAR_WORK}
# The least a record is a work with: what tells it from another.
SECOND = {
    "openalex": {"id": "https://openalex.org/W2", "display_name": "Second"},
    "crossref": {"DOI": "10.5555/second", "title": ["Second"]},
    "semantic_scholar": {"paperId": "paper2", "title": "Second"},
}
NO_ID = {
    "openalex": {"display_name": "No id"},
    "crossref": {"title": ["No id"]},
    "semantic_scholar": {"title": "No id"},
}


def shared(work: Work) -> tuple[object, ...]:
    """What every index says of the first work."""
    return (
        work.title,
        work.doi,
        work.url,
        work.authors[0].name,
        work.year,
        work.published,
        work.venue,
        work.type,
        work.abstract,
        work.cited_by,
        work.volume,
        work.pages,
    )


FIRST = (
    "A first work & more",
    "10.5555/abc.1",
    "https://doi.org/10.5555/abc.1",
    "Ada Quillfeather",
    2021,
    "2021-03-09",
    "Journal of Imaginary Results",
    WorkType.ARTICLE,
    "About the work.",
    42,
    "12",
    "101-118",
)


@pytest.mark.parametrize("provider", INDEXES)
def test_an_answer_becomes_works_of_one_shape(provider: str) -> None:
    """SCH-01, SCH-04: each adapter brings its index's records to one shape, as plain text, and leaves out what is
    no record or has nothing to tell it from another."""
    records = [WORKS[provider], NO_ID[provider], "not an object", None, 7, SECOND[provider]]
    with stub_server(lambda _r: (200, answer(provider, records))) as stub:
        first, second = index(provider, stub.url).search(WorkSearch(query=QUERY))
    assert shared(first) == FIRST
    assert (second.title, second.authors, second.year, second.published, second.abstract, second.cited_by) == (
        "Second",
        (),
        None,
        None,
        "",
        None,
    )


@pytest.mark.parametrize("provider", INDEXES)
def test_a_lookup_s_answer_becomes_the_same_work(provider: str) -> None:
    """SCH-01: a work that was looked up is the work a search finds."""
    with stub_server(lambda _r: (200, one(provider, WORKS[provider]))) as stub:
        looked_up = index(provider, stub.url).lookup("10.5555/abc.1")
    assert looked_up == found(provider, WORKS[provider])
    assert shared(looked_up) == FIRST


@pytest.mark.parametrize(
    ("name", "at_once", "host", "path"),
    [
        ("openalex", None, "api.openalex.org", "/"),
        ("crossref", 1, "api.crossref.org", "/"),
        ("semantic_scholar", None, "api.semanticscholar.org", "/graph/v1/"),
    ],
)
def test_every_adapter_is_an_index_by_the_port(name: str, at_once: int | None, host: str, path: str) -> None:
    """SCH-01: a name, the index's own bound on calls at once, a search and a lookup. No key is needed to make one,
    and the address it calls is its index's, written in the code (tests/architecture/test_http_clients.py)."""
    built = INDEXES[name](timeout_seconds=1)
    try:
        assert (built.name, built.max_concurrent) == (name, at_once)
        assert callable(built.search)
        assert callable(built.lookup)
        address = built._client.base_url
        assert (address.scheme, address.host, address.path) == ("https", host, path)
        assert built._client.follow_redirects is False
    finally:
        built.close()


def test_the_mock_is_an_index_by_the_port_too() -> None:
    """SCH-01."""
    built = MockIndex()
    assert (built.name, built.max_concurrent) == ("mock", None)
    assert not hasattr(built, "close")  # nothing to close: it calls nothing


class TestOpenAlex:
    def request_for(self, search: WorkSearch, **options: Any) -> Recorded:
        with stub_server(lambda _r: (200, {"meta": {}, "results": []})) as stub:
            assert index("openalex", stub.url, **options).search(search) == ()
        [request] = stub.requests
        return request

    def test_what_is_sent(self) -> None:
        """SCH-01, SCH-06: the key in a header, and the operator's address nowhere: OpenAlex wants none."""
        request = self.request_for(WorkSearch(query="red kites & more", count=3))
        path, params = sent(request)
        assert (request.method, path) == ("GET", "/works")
        assert params == {
            "search": "red kites & more",
            "per_page": "3",
            "select": (
                "id,doi,display_name,type,publication_date,publication_date_precision,publication_year,biblio,"
                "abstract_inverted_index,authorships,primary_location,open_access,cited_by_count,is_retracted,is_pulled,"
                "is_authors_truncated"
            ),
        }
        assert request.headers["authorization"] == f"Bearer {KEY}"
        assert request.headers["accept"] == "application/json"
        assert request.headers["accept-encoding"] == "identity"
        assert "canary.operator" not in f"{request.path} {request.headers}"
        assert KEY not in request.path

    def test_without_a_key_none_is_sent(self) -> None:
        """SCH-01: a key is optional."""
        request = self.request_for(WorkSearch(query="x"), api_key="")
        assert "authorization" not in request.headers

    def test_the_filters_are_openalex_s_own(self) -> None:
        """SCH-02: whole years, and only works that are free to read."""
        _, params = sent(self.request_for(WorkSearch(query="x", year_from=2019, year_to=2021, open_access=True)))
        assert (
            params["filter"] == "from_publication_date:2019-01-01,to_publication_date:2021-12-31,open_access.is_oa:true"
        )
        _, params = sent(self.request_for(WorkSearch(query="x", year_to=1999)))
        assert params["filter"] == "to_publication_date:1999-12-31"
        assert "filter" not in sent(self.request_for(WorkSearch(query="x")))[1]

    @pytest.mark.parametrize(
        ("sort", "word"),
        [
            (WorkSort.RELEVANCE, None),
            (WorkSort.NEWEST, "publication_date:desc"),
            (WorkSort.MOST_CITED, "cited_by_count:desc"),
        ],
    )
    def test_the_order_is_openalex_s_own(self, sort: WorkSort, word: str | None) -> None:
        """SCH-02: relevance is what a search has without a word about its order."""
        assert sent(self.request_for(WorkSearch(query="x", sort=sort)))[1].get("sort") == word

    def test_a_lookup_asks_for_the_work_by_its_doi(self) -> None:
        """SCH-02: one work has all of its authors, and no word about a list that was cut."""
        with stub_server(lambda _r: (200, OPENALEX_WORK)) as stub:
            index("openalex", stub.url).lookup("10.5555/abc.123")
        [request] = stub.requests
        target, _, _ = request.path.partition("?")
        _, params = sent(request)
        assert (request.method, target) == ("GET", "/works/doi:10.5555/abc.123")
        assert set(params) == {"select"}
        assert "is_authors_truncated" not in params["select"]
        assert params["select"].startswith("id,doi,display_name,")

    @pytest.mark.parametrize(
        ("status", "body", "headers", "error", "calls"),
        [
            (400, {"error": "Invalid query parameters"}, {}, InvalidRequestError, 1),
            (401, {"error": "Invalid or missing API key"}, {}, ProviderRejectedError, 1),
            (403, {"error": "key_not_activated"}, {}, ProviderRejectedError, 1),
            (404, {"error": "Not Found"}, {}, ProviderRejectedError, 1),  # of a search: the path is the adapter's
            (429, {"reason": "daily_budget"}, {"retry-after": "7200"}, BudgetExceededError, 1),
            (429, {"reason": "daily_budget"}, {}, BudgetExceededError, 1),
            (429, {"reason": "requests_per_second"}, {"retry-after": "1"}, DependencyUnavailableError, 3),
            (429, {"reason": "broad_boolean_query"}, {"retry-after": "1"}, DependencyUnavailableError, 3),
            (429, {"reason": "first_dollar"}, {"retry-after": "30"}, DependencyUnavailableError, 1),  # too long a wait
            (429, {"reason": "first_dollar"}, {"retry-after": "300"}, BudgetExceededError, 1),
            (429, {}, {"retry-after": "3600"}, BudgetExceededError, 1),  # free keys that share a day
            (429, {}, {}, DependencyUnavailableError, 3),
            (
                429,
                {"reason": QUERY},
                {"x-ratelimit-reset": "40000"},
                DependencyUnavailableError,
                3,
            ),  # every answer has it
            (500, {}, {}, DependencyUnavailableError, 1),  # the search may have been taken, and billed
            (503, {}, {"retry-after": "1"}, DependencyUnavailableError, 3),
            (504, {"reason": "api_slow"}, {}, DependencyUnavailableError, 1),
            (504, {"reason": "query_timeout"}, {}, InvalidRequestError, 1),
            (302, {}, {"location": "https://elsewhere.invalid/"}, ProviderRejectedError, 1),
            (418, {}, {}, DependencyUnavailableError, 1),
        ],
    )
    def test_what_each_answer_means(
        self, status: int, body: dict[str, Any], headers: dict[str, str], error: type[DomainError], calls: int
    ) -> None:
        """SCH-03: a day that is spent is a budget error, not an outage, and a pace is waited for."""
        raised, made = fails(
            "openalex", lambda: httpx.Response(status, json={"message": QUERY, **body}, headers=headers)
        )
        assert (type(raised), made) == (error, calls)

    @pytest.mark.parametrize(
        ("headers", "wait"),
        [
            ({"retry-after": "7200"}, 7_200),
            ({"x-ratelimit-reset": "40000"}, 40_000),
            ({"retry-after": "60", "x-ratelimit-reset": "40000"}, 60),
            ({}, 3_600),
            ({"retry-after": "soon"}, 3_600),
            ({"retry-after": "9" * 400}, 3_600),
            ({"retry-after": "0"}, 3_600),
        ],
    )
    def test_a_spent_day_says_when_it_refills(self, headers: dict[str, str], wait: int) -> None:
        """SCH-03: the answer carries what OpenAlex said about when to try again."""
        raised, _ = fails("openalex", lambda: httpx.Response(429, json={"reason": "daily_budget"}, headers=headers))
        assert isinstance(raised, BudgetExceededError)
        assert raised.retry_after_seconds == wait

    def test_a_looked_up_doi_is_not_told_to_be_simpler(self) -> None:
        """SCH-03: a lookup that took too long is an outage: there is no query to shorten."""
        raised, made = fails("openalex", lambda: httpx.Response(504, json={"reason": "query_timeout"}), "lookup")
        assert (type(raised), made) == (DependencyUnavailableError, 3)

    def test_a_search_that_stopped_early_with_nothing_is_an_outage(self) -> None:
        """SCH-03: "nothing found" is said only by a search that finished."""
        body = {"meta": {"timed_out": True}, "results": []}
        raised, made = fails("openalex", lambda: httpx.Response(200, json=body))
        assert (type(raised), made) == (DependencyUnavailableError, 1)

    def test_a_search_that_stopped_early_with_works_returns_them(self) -> None:
        body = {"meta": {"timed_out": True}, "results": [OPENALEX_WORK]}
        [work] = answering("openalex", lambda _r: httpx.Response(200, json=body)).search(WorkSearch(query="x"))
        assert work.id == "https://openalex.org/W1"

    def test_what_only_openalex_says_of_a_work(self) -> None:
        """SCH-04."""
        work = found("openalex", OPENALEX_WORK)
        assert work.id == "https://openalex.org/W1"
        assert work.authors == (Author(name="Ada Quillfeather", orcid=ORCID), Author(name="Bram van der Tindle"))
        assert (work.issue, work.publisher, work.retracted) == ("3", "Imaginary Press", False)
        assert work.open_access_url == "https://example.org/a.pdf"

    @pytest.mark.parametrize(
        ("precision", "published"),
        [
            ("day", "2021-03-09"),
            ("month", "2021-03"),
            ("year", "2021"),
            (None, "2021"),
            ("hour", "2021"),
            (["day"], "2021"),
        ],
    )
    def test_a_date_is_as_exact_as_its_record_says(self, precision: object, published: str) -> None:
        """SCH-04: OpenAlex pads a date it knows by the year or the month to a full one."""
        record = OPENALEX_WORK | {"publication_date_precision": precision}
        assert found("openalex", record).published == published

    def test_without_a_date_the_year_is_the_date(self) -> None:
        record = OPENALEX_WORK | {"publication_date": None}
        assert (found("openalex", record).published, found("openalex", record).year) == ("2021", 2021)

    @pytest.mark.parametrize(
        ("word", "kind"),
        [
            ("article", WorkType.ARTICLE),
            ("review", WorkType.ARTICLE),
            ("letter", WorkType.ARTICLE),
            ("editorial", WorkType.ARTICLE),
            ("book-review", WorkType.ARTICLE),
            ("data-paper", WorkType.ARTICLE),
            ("software-paper", WorkType.ARTICLE),
            ("conference-paper", WorkType.ARTICLE),
            ("preprint", WorkType.PREPRINT),
            ("book", WorkType.BOOK),
            ("book-chapter", WorkType.CHAPTER),
            ("reference-entry", WorkType.CHAPTER),
            ("dataset", WorkType.DATASET),
            ("dissertation", WorkType.THESIS),
            ("peer-review", WorkType.OTHER),
            ("paratext", WorkType.OTHER),
            ("retraction", WorkType.OTHER),
            ("a kind added tomorrow", WorkType.OTHER),
            (None, WorkType.OTHER),
            (["article"], WorkType.OTHER),
        ],
    )
    def test_each_kind_is_one_of_the_seven(self, word: object, kind: WorkType) -> None:
        """SCH-04: what fits none is ``other``."""
        assert found("openalex", OPENALEX_WORK | {"type": word}).type is kind

    def test_of_a_list_that_was_cut_the_last_author_is_not_the_work_s_last(self) -> None:
        """SCH-04: a search lists a work's first hundred authors, and says so."""
        authorships = [{"author": {"display_name": f"Author {n}"}} for n in range(100)]
        cut = found("openalex", OPENALEX_WORK | {"authorships": authorships, "is_authors_truncated": True})
        assert (len(cut.authors), cut.authors_left_out, cut.last_author) == (50, 50, None)
        whole = found("openalex", OPENALEX_WORK | {"authorships": authorships[:60], "is_authors_truncated": False})
        assert (len(whole.authors), whole.authors_left_out, whole.last_author) == (50, 10, Author(name="Author 59"))

    def test_a_copy_is_free_only_where_openalex_says_so(self) -> None:
        """SCH-04."""
        closed = {"is_oa": False, "oa_url": "https://example.org/a.pdf"}
        assert found("openalex", OPENALEX_WORK | {"open_access": closed}).open_access_url is None
        assert (
            found(
                "openalex", OPENALEX_WORK | {"open_access": {"is_oa": "yes", "oa_url": "https://example.org/a"}}
            ).open_access_url
            is None
        )
        assert (
            found(
                "openalex", OPENALEX_WORK | {"open_access": {"is_oa": True, "oa_url": "ftp://example.org/a"}}
            ).open_access_url
            is None
        )

    def test_a_work_without_a_doi_is_where_its_record_says(self) -> None:
        """SCH-04: the page of the work, when it may be shown."""
        assert found("openalex", OPENALEX_WORK | {"doi": None}).url == "https://example.com/a"
        location = {"landing_page_url": "javascript:alert(1)"}
        assert found("openalex", OPENALEX_WORK | {"doi": None, "primary_location": location}).url is None

    def test_an_abstract_that_is_no_sane_index_is_left_out(self) -> None:
        """SCH-04: the work stays."""
        work = found("openalex", OPENALEX_WORK | {"abstract_inverted_index": {"a": [0], "b": [0]}})
        assert (work.abstract, work.title) == ("", "A first work & more")

    @pytest.mark.parametrize(
        ("marks", "retracted"),
        [
            ({"is_retracted": True, "is_pulled": True}, True),
            ({"is_retracted": False, "is_pulled": True}, True),  # withdrawn or removed
            ({"is_retracted": True, "is_pulled": False}, True),  # replaced by a corrected version
            ({"is_retracted": False, "is_pulled": False}, False),
            ({"is_retracted": False}, None),
            ({"is_pulled": False}, None),
            ({}, None),
            ({"is_retracted": "false", "is_pulled": 0}, None),
        ],
    )
    def test_a_work_that_was_retracted_withdrawn_or_removed_is_marked(
        self, marks: dict[str, Any], retracted: bool | None
    ) -> None:
        """SCH-04: a lookup shows a work that searches leave out, and ``is_pulled`` is also true of a work its
        publisher, host or authors withdrew or removed."""
        record = {name: value for name, value in OPENALEX_WORK.items() if name not in ("is_retracted", "is_pulled")}
        built = answering("openalex", lambda _r: httpx.Response(200, json=record | marks))
        assert built.lookup("10.5555/abc.1").retracted is retracted


# What Crossref's Swagger document (version 4.11.3, read on 2026-12-25) lists as the fields ``select`` takes.
CROSSREF_SELECTABLE = (
    "DOI ISBN ISSN URL abstract accepted alternative-id approved archive article-number assertion author chair "
    "clinical-trial-number container-title content-created content-domain contributor created degree deposited "
    "editor event funder group-title indexed is-referenced-by-count issn-type issue issued license link member "
    "original-title page posted prefix published published-online published-print publisher publisher-location "
    "reference references-count relation resource score short-container-title short-title standards-body "
    "subject subtitle title translator type update-policy update-to updated-by volume"
)


class TestCrossref:
    def request_for(self, search: WorkSearch, **options: Any) -> Recorded:
        with stub_server(lambda _r: (200, answer("crossref", []))) as stub:
            assert index("crossref", stub.url, **options).search(search) == ()
        [request] = stub.requests
        return request

    def test_what_is_sent(self) -> None:
        """SCH-01, SCH-06: the key and the operator's address in headers, so that neither is in an address."""
        request = self.request_for(WorkSearch(query="red kites & more", count=3))
        path, params = sent(request)
        assert (request.method, path) == ("GET", "/works")
        assert params == {
            "query": "red kites & more",
            "rows": "3",
            "select": (
                "DOI,title,subtitle,author,issued,container-title,type,abstract,URL,is-referenced-by-count,page,"
                "article-number,volume,issue,publisher,updated-by,license"
            ),
        }
        assert request.headers["user-agent"] == f"scholar-pack/1.0 (mailto:{CONTACT})"
        assert request.headers["crossref-api-key"] == f"Bearer {KEY}"
        assert request.headers["accept-encoding"] == "identity"
        assert "canary.operator" not in request.path
        assert "mailto" not in request.path
        assert KEY not in request.path

    def test_every_field_asked_for_is_one_the_reference_lists(self) -> None:
        """SCH-01: a field Crossref does not know would refuse every search. The list is the Swagger document's, read
        on 2026-12-25."""
        assert set(crossref._FIELDS.split(",")) <= set(CROSSREF_SELECTABLE.split())

    @pytest.mark.parametrize(
        ("key", "contact", "at_once", "agent"),
        [
            ("", "", 1, "scholar-pack/1.0"),
            ("", CONTACT, 3, f"scholar-pack/1.0 (mailto:{CONTACT})"),
            (KEY, "", None, "scholar-pack/1.0"),
            (KEY, CONTACT, None, f"scholar-pack/1.0 (mailto:{CONTACT})"),
        ],
    )
    def test_who_calls_decides_how_many_calls_crossref_takes_at_once(
        self, key: str, contact: str, at_once: int | None, agent: str
    ) -> None:
        """SCH-01, SCH-03: one from a caller it does not know, three from one that names an address, any number with a
        key. Neither is needed."""
        built = index("crossref", api_key=key, contact_email=contact)
        assert built.max_concurrent == at_once
        request = self.request_for(WorkSearch(query="x"), api_key=key, contact_email=contact)
        assert request.headers["user-agent"] == agent
        assert request.headers.get("crossref-api-key") == (f"Bearer {key}" if key else None)

    def test_the_filters_are_crossref_s_own(self) -> None:
        """SCH-02: whole years. Crossref says which works have a licence, not which are free to read, so more are asked
        for than are wanted, and a hundred when they are put in an order here."""
        search = WorkSearch(query="x", count=5, year_from=2019, year_to=2021, open_access=True)
        _, params = sent(self.request_for(search))
        assert params["filter"] == "from-pub-date:2019-01-01,until-pub-date:2021-12-31,has-license:true"
        assert params["rows"] == "15"
        _, params = sent(self.request_for(WorkSearch(query="x", count=25, open_access=True)))
        assert (params["filter"], params["rows"]) == ("has-license:true", "75")
        newest = WorkSearch(query="x", count=25, open_access=True, sort=WorkSort.NEWEST)
        assert sent(self.request_for(newest))[1]["rows"] == "100"
        assert "filter" not in sent(self.request_for(WorkSearch(query="x")))[1]

    @pytest.mark.parametrize(
        ("sort", "ids"),
        [
            (WorkSort.RELEVANCE, ["10.5555/a", "10.5555/b"]),
            (WorkSort.NEWEST, ["10.5555/c", "10.5555/b", "10.5555/a", "10.5555/d"]),
            (WorkSort.MOST_CITED, ["10.5555/b", "10.5555/c", "10.5555/a", "10.5555/d"]),
        ],
    )
    def test_no_order_is_sent_and_it_is_made_here_of_the_hundred_most_relevant(
        self, sort: WorkSort, ids: list[str]
    ) -> None:
        """SCH-02: a query matches a work that holds any one of its words, and ``sort`` replaces the order by
        relevance: the newest or most cited of all of those would be works on anything. A work without a date, or a
        count, comes last."""
        records = [
            {"DOI": "10.5555/a", "issued": {"date-parts": [[2019, 5, 1]]}, "is-referenced-by-count": 5},
            {"DOI": "10.5555/b", "issued": {"date-parts": [[2021]]}, "is-referenced-by-count": 90},
            {"DOI": "10.5555/c", "issued": {"date-parts": [[2021, 3, 9]]}, "is-referenced-by-count": 7},
            {"DOI": "10.5555/d"},
        ]
        with stub_server(lambda _r: (200, answer("crossref", records))) as stub:
            works = index("crossref", stub.url).search(WorkSearch(query="x", count=2, sort=sort))
        [request] = stub.requests
        _, params = sent(request)
        assert [work.id for work in works] == ids
        assert not {"sort", "order"} & params.keys()
        assert params["rows"] == ("2" if sort is WorkSort.RELEVANCE else "100")

    def test_a_lookup_writes_the_slash_of_a_doi_as_an_escape(self) -> None:
        """SCH-02: as the reference's example does."""
        with stub_server(lambda _r: (200, one("crossref", CROSSREF_WORK))) as stub:
            index("crossref", stub.url).lookup("10.5555/abc.123")
        [request] = stub.requests
        assert (request.method, request.path) == ("GET", "/works/10.5555%2Fabc.123")

    def test_a_doi_that_became_another_s_alias_is_no_work_and_nothing_is_followed(self) -> None:
        """SCH-01: Crossref answers such a DOI with a redirect, which would carry the key along."""
        with stub_server(lambda _r: (200, {})) as elsewhere:
            headers = {"location": f"{elsewhere.url}/works/10.5555%2Fother"}
            built = answering("crossref", lambda _r: httpx.Response(301, headers=headers))
            assert built.lookup(DOI) is None
        assert elsewhere.requests == []

    @pytest.mark.parametrize(
        ("status", "error", "calls"),
        [
            (400, InvalidRequestError, 1),
            (401, ProviderRejectedError, 1),  # a Metadata Plus key that is wrong
            (403, ProviderRejectedError, 1),  # a caller that Crossref blocked
            (404, ProviderRejectedError, 1),
            (301, ProviderRejectedError, 1),  # of a search: an index that moved
            (429, DependencyUnavailableError, 3),
            (500, DependencyUnavailableError, 1),
            (503, DependencyUnavailableError, 3),
            (418, DependencyUnavailableError, 1),
        ],
    )
    def test_what_each_status_means(self, status: int, error: type[DomainError], calls: int) -> None:
        """SCH-03: Crossref's own limit is an outage after two more attempts."""
        body = {"status": "error", "message": [{"type": "parameter-not-allowed", "message": QUERY}]}
        raised, made = fails("crossref", lambda: httpx.Response(status, json=body))
        assert (type(raised), made) == (error, calls)

    def test_what_only_crossref_says_of_a_work(self) -> None:
        """SCH-04: a name is given in its parts, and an organization as one name."""
        work = found("crossref", CROSSREF_WORK)
        assert work.id == "10.5555/ABC.1"
        assert work.authors == (
            Author(name="Ada Quillfeather", family="Quillfeather", given="Ada", orcid=ORCID),
            Author(name="Society for Imaginary Research"),
        )
        assert (work.issue, work.publisher, work.retracted) == ("3", "Imaginary Press", False)
        assert work.open_access_url == "https://doi.org/10.5555/abc.1"

    @pytest.mark.parametrize(
        ("titles", "title"),
        [
            ({"title": ["Red kites"], "subtitle": ["A field study"]}, "Red kites: A field study"),
            ({"title": ["Red kites?"], "subtitle": ["A field study"]}, "Red kites? A field study"),
            ({"title": ["Red kites:"], "subtitle": ["a field study"]}, "Red kites: a field study"),
            ({"title": ["Red kites: a field study"], "subtitle": ["A Field Study"]}, "Red kites: a field study"),
            ({"title": ["Red kites", "Milans royaux"]}, "Red kites"),
            ({"title": [], "subtitle": ["Only this"]}, "Only this"),
            ({"title": ["Red kites"], "subtitle": [7]}, "Red kites"),
            ({"title": "Red kites"}, ""),
            ({"title": [["Red kites"]]}, ""),
            ({}, ""),
        ],
    )
    def test_a_title_is_the_first_with_its_subtitle(self, titles: dict[str, Any], title: str) -> None:
        """SCH-04: Crossref gives both as lists."""
        record = {"DOI": "10.5555/x", **titles}
        assert found("crossref", record).title == title

    @pytest.mark.parametrize(
        ("issued", "published"),
        [
            ({"date-parts": [[2021, 3, 9]]}, "2021-03-09"),
            ({"date-parts": [[2021, 3]]}, "2021-03"),
            ({"date-parts": [[2021]]}, "2021"),
            ({"date-parts": [[2021, 13, 9]]}, "2021"),
            ({"date-parts": [[2021, 2, 30]]}, "2021-02"),
            ({"date-parts": [[2021, 3, 9, 12]]}, "2021-03-09"),
            ({"date-parts": [[None]]}, None),
            ({"date-parts": [[]]}, None),
            ({"date-parts": []}, None),
            ({"date-parts": [["2021"]]}, None),
            ({"date-parts": "2021"}, None),
            ("2021-03-09", None),
            (None, None),
        ],
    )
    def test_a_date_is_as_exact_as_its_parts(self, issued: object, published: str | None) -> None:
        """SCH-04: many works are dated by their year alone, and a date is never guessed."""
        work = found("crossref", {"DOI": "10.5555/x", "issued": issued})
        assert (work.published, work.year) == (published, int(published[:4]) if published else None)

    @pytest.mark.parametrize(
        ("author", "made"),
        [
            (
                {"given": "Bram", "family": "van der Tindle"},
                Author(name="Bram van der Tindle", family="van der Tindle", given="Bram"),
            ),
            (
                {"given": "Cleo", "family": "Marrowby", "suffix": "Jr."},
                Author(name="Cleo Marrowby Jr.", family="Marrowby", given="Cleo", suffix="Jr."),
            ),
            ({"family": "Marrowby"}, Author(name="Marrowby", family="Marrowby")),
            ({"name": "Society for Imaginary Research"}, Author(name="Society for Imaginary Research")),
            ({"given": "Cleo"}, Author(name="Cleo")),
            (
                {"family": "Marrowby", "ORCID": "http://orcid.org/0000-0001-2345-6788"},
                Author(name="Marrowby", family="Marrowby"),
            ),
        ],
    )
    def test_a_name_stays_in_the_parts_crossref_gives(self, author: dict[str, Any], made: Author) -> None:
        """SCH-04: a name is never divided here, and an ORCID iD that is none is left out."""
        assert found("crossref", {"DOI": "10.5555/x", "author": [author, "nobody", {}, None]}).authors == (made,)

    @pytest.mark.parametrize(
        ("licences", "free"),
        [
            (
                [{"URL": "https://creativecommons.org/licenses/by/4.0/", "content-version": "vor", "delay-in-days": 0}],
                True,
            ),
            (
                [
                    {
                        "URL": "http://creativecommons.org/licenses/by-nc/3.0",
                        "content-version": "vor",
                        "delay-in-days": 0,
                    }
                ],
                True,
            ),
            (
                [
                    {"URL": "https://example.com/terms", "content-version": "tdm", "delay-in-days": 0},
                    {
                        "URL": "https://creativecommons.org/publicdomain/zero/1.0/",
                        "content-version": "vor",
                        "delay-in-days": 0,
                    },
                ],
                True,
            ),
            (
                [{"URL": "https://creativecommons.org/licenses/by/4.0/", "content-version": "am", "delay-in-days": 0}],
                False,
            ),
            (
                [{"URL": "https://creativecommons.org/licenses/by/4.0/", "content-version": "tdm", "delay-in-days": 0}],
                False,
            ),
            (
                [
                    {
                        "URL": "https://creativecommons.org/licenses/by/4.0/",
                        "content-version": "vor",
                        "delay-in-days": 365,
                    }
                ],
                False,
            ),
            ([{"URL": "https://creativecommons.org/licenses/by/4.0/", "content-version": "vor"}], False),
            (
                [
                    {
                        "URL": "https://creativecommons.org/licenses/by/4.0/",
                        "content-version": "vor",
                        "delay-in-days": False,
                    }
                ],
                False,
            ),
            ([{"URL": "https://example.com/terms", "content-version": "vor", "delay-in-days": 0}], False),
            (
                [{"URL": "https://creativecommons.org.example.com/by", "content-version": "vor", "delay-in-days": 0}],
                False,
            ),
            ([{"URL": "https://notcreativecommons.org/by", "content-version": "vor", "delay-in-days": 0}], False),
            (
                [{"URL": "https://example.com/creativecommons.org/by", "content-version": "vor", "delay-in-days": 0}],
                False,
            ),
            (
                [{"URL": "https://creativecommons.org@example.com/by", "content-version": "vor", "delay-in-days": 0}],
                False,
            ),
            ([{"URL": 7, "content-version": "vor", "delay-in-days": 0}], False),
            (["https://creativecommons.org/licenses/by/4.0/"], False),
            ("https://creativecommons.org/licenses/by/4.0/", False),
            ([], False),
        ],
    )
    def test_a_work_is_free_to_read_under_a_creative_commons_licence_from_its_first_day(
        self, licences: object, free: bool
    ) -> None:
        """SCH-04: Crossref has no word for free to read. A licence for mining, for the accepted manuscript or from a
        later day does not say that the work can be read where its DOI leads; then nothing is claimed."""
        work = found("crossref", {"DOI": "10.5555/x", "license": licences})
        assert work.open_access_url == ("https://doi.org/10.5555/x" if free else None)

    @pytest.mark.parametrize(
        ("notices", "retracted"),
        [
            ([{"type": "retraction", "DOI": "10.5555/notice", "source": "publisher"}], True),
            ([{"type": "correction"}, {"type": "retraction", "source": "retraction-watch"}], True),
            ([{"type": "withdrawal", "source": "publisher"}], True),
            ([{"type": "removal", "source": "publisher"}], True),
            ([{"type": "expression_of_concern"}], False),
            ([{"type": "correction"}, {"type": "erratum"}], False),
            ([{"type": "partial_retraction"}], False),
            ([{"type": ["retraction"]}], False),
            (["retraction"], False),
            ("retraction", False),
            (None, False),
        ],
    )
    def test_a_notice_of_retraction_says_that_the_work_was_retracted(self, notices: object, retracted: bool) -> None:
        """SCH-04: a retraction, a withdrawal or a removal marks the work; a correction or a concern does not."""
        assert found("crossref", {"DOI": "10.5555/x", "updated-by": notices}).retracted is retracted

    @pytest.mark.parametrize(
        ("abstract", "text"),
        [
            ("<jats:title>Abstract</jats:title><jats:p>Kites soar.</jats:p>", "Kites soar."),
            ("  <title> ABSTRACT </title>Kites soar.", "Kites soar."),
            ("<jats:p>Kites soar.</jats:p>", "Kites soar."),
            (
                "<jats:sec><jats:title>Background</jats:title><jats:p>Kites soar.</jats:p></jats:sec>",
                "Background Kites soar.",
            ),
            ("<jats:p>An abstract of kites.</jats:p>", "An abstract of kites."),
            (7, ""),
        ],
    )
    def test_the_heading_before_an_abstract_is_left_out(self, abstract: object, text: str) -> None:
        """SCH-04: only the one that says "Abstract"."""
        assert found("crossref", {"DOI": "10.5555/x", "abstract": abstract}).abstract == text

    @pytest.mark.parametrize(
        ("word", "kind"),
        [
            ("journal-article", WorkType.ARTICLE),
            ("proceedings-article", WorkType.ARTICLE),
            ("posted-content", WorkType.PREPRINT),
            ("book", WorkType.BOOK),
            ("monograph", WorkType.BOOK),
            ("edited-book", WorkType.BOOK),
            ("reference-book", WorkType.BOOK),
            ("book-chapter", WorkType.CHAPTER),
            ("book-section", WorkType.CHAPTER),
            ("book-part", WorkType.CHAPTER),
            ("reference-entry", WorkType.CHAPTER),
            ("dataset", WorkType.DATASET),
            ("dissertation", WorkType.THESIS),
            ("journal", WorkType.OTHER),
            ("peer-review", WorkType.OTHER),
            ("report", WorkType.OTHER),
            ("a kind added tomorrow", WorkType.OTHER),
            (None, WorkType.OTHER),
            ({"id": "book"}, WorkType.OTHER),
        ],
    )
    def test_each_kind_is_one_of_the_seven(self, word: object, kind: WorkType) -> None:
        """SCH-04: what fits none is ``other``."""
        assert found("crossref", {"DOI": "10.5555/x", "type": word}).type is kind

    def test_an_article_s_number_stands_where_it_has_no_pages(self) -> None:
        """SCH-05: a citation of a work without pages names its number."""
        assert found("crossref", {"DOI": "10.5555/x", "article-number": "e0261234"}).pages == "e0261234"
        assert found("crossref", {"DOI": "10.5555/x", "page": "1-9", "article-number": "e0261234"}).pages == "1-9"
        assert found("crossref", {"DOI": "10.5555/x", "page": 7, "article-number": "e0261234"}).pages == "e0261234"

    def test_a_work_whose_doi_is_none_keeps_its_place_and_its_record_s_address(self) -> None:
        """SCH-04: Crossref's id of a work is its DOI, in whatever form."""
        work = found(
            "crossref", {"DOI": "not a doi", "URL": "https://example.com/a", "license": CROSSREF_WORK["license"]}
        )
        assert (work.id, work.doi, work.url, work.open_access_url) == ("not a doi", None, "https://example.com/a", None)

    @pytest.mark.parametrize("body", [{}, {"message": None}, {"message": []}, {"message": "work"}, {"status": "ok"}])
    def test_a_lookup_s_answer_without_a_work_is_an_outage(self, body: dict[str, Any]) -> None:
        """SCH-03: never "no such work"."""
        raised, made = fails("crossref", lambda: httpx.Response(200, json=body), "lookup")
        assert (type(raised), made) == (DependencyUnavailableError, 1)


class TestSemanticScholar:
    def request_for(self, search: WorkSearch, **options: Any) -> Recorded:
        with stub_server(lambda _r: (200, answer("semantic_scholar", []))) as stub:
            assert index("semantic_scholar", stub.url, **options).search(search) == ()
        [request] = stub.requests
        return request

    def test_what_is_sent(self) -> None:
        """SCH-01, SCH-06: the key in a header, and the operator's address nowhere: Semantic Scholar asks for none."""
        request = self.request_for(WorkSearch(query="red kites & more", count=3))
        path, params = sent(request)
        assert (request.method, path) == ("GET", "/paper/search")
        assert params == {
            "query": "red kites & more",
            "fields": (
                "paperId,externalIds,url,title,abstract,venue,year,publicationDate,citationCount,openAccessPdf,"
                "publicationTypes,journal,authors"
            ),
            "limit": "3",
        }
        assert request.headers["x-api-key"] == KEY
        assert request.headers["accept-encoding"] == "identity"
        assert "canary.operator" not in f"{request.path} {request.headers}"
        assert KEY not in request.path

    def test_without_a_key_none_is_sent(self) -> None:
        """SCH-01: a key is optional."""
        assert "x-api-key" not in self.request_for(WorkSearch(query="x"), api_key="").headers

    def test_the_path_follows_the_version_of_the_api(self) -> None:
        """SCH-01: the index's address ends in a path, which every call keeps."""

        def respond(request: Recorded) -> tuple[int, Any]:
            return 200, SEMANTIC_SCHOLAR_WORK if "/paper/DOI:" in request.path else answer("semantic_scholar", [])

        with stub_server(respond) as stub:
            built = index("semantic_scholar", f"{stub.url}/graph/v1")
            built.search(WorkSearch(query="x"))
            built.lookup("10.5555/abc.123")
        search, lookup = stub.requests
        assert search.path.startswith("/graph/v1/paper/search?")
        assert lookup.path.startswith("/graph/v1/paper/DOI:10.5555/abc.123?fields=")

    @pytest.mark.parametrize(
        ("typed", "words"),
        [
            ("covid-19 long-term", "covid 19 long term"),
            ("state\u2010of\u2011the-art", "state of the art"),
            ("- red -- kites -", "red kites"),
            ("red kites", "red kites"),
        ],
    )
    def test_a_hyphen_is_sent_as_a_space(self, typed: str, words: str) -> None:
        """SCH-02: "Hyphenated query terms yield no matches"."""
        assert sent(self.request_for(WorkSearch(query=typed)))[1]["query"] == words

    def test_a_query_of_hyphens_finds_nothing_and_calls_nothing(self) -> None:
        """SCH-02: nothing would be left to look for."""
        with stub_server(lambda _r: (200, answer("semantic_scholar", [SEMANTIC_SCHOLAR_WORK]))) as stub:
            assert index("semantic_scholar", stub.url).search(WorkSearch(query="- -- \u2010")) == ()
        assert stub.requests == []

    @pytest.mark.parametrize(
        ("years", "word"),
        [
            ({"year_from": 2019, "year_to": 2021}, "2019-2021"),
            ({"year_from": 2019}, "2019-"),
            ({"year_to": 2021}, "-2021"),
            ({"year_from": 2020, "year_to": 2020}, "2020"),
            ({}, None),
        ],
    )
    def test_the_years_are_in_its_words(self, years: dict[str, int], word: str | None) -> None:
        """SCH-02."""
        assert sent(self.request_for(WorkSearch(query="x", **years)))[1].get("year") == word

    def test_only_papers_with_a_public_copy_are_asked_for_by_a_parameter_without_a_value(self) -> None:
        """SCH-02: it "does not accept any values"."""
        request = self.request_for(WorkSearch(query="x", open_access=True))
        assert sent(request)[1]["openAccessPdf"] == ""
        assert "openAccessPdf" not in sent(self.request_for(WorkSearch(query="x")))[1]

    @pytest.mark.parametrize(
        ("sort", "ids"),
        [
            (WorkSort.RELEVANCE, ["a", "b"]),
            (WorkSort.NEWEST, ["c", "b", "a", "d"]),
            (WorkSort.MOST_CITED, ["b", "c", "a", "d"]),
        ],
    )
    def test_an_order_it_lacks_is_made_here_of_its_hundred_most_relevant(self, sort: WorkSort, ids: list[str]) -> None:
        """SCH-02: no parameter of the search orders its papers. A paper without a date, or a count, comes last. In
        its own order two are asked for, and of an answer with more the first two are read."""
        papers = [
            {"paperId": "a", "publicationDate": "2019-05-01", "citationCount": 5},
            {"paperId": "b", "year": 2021, "citationCount": 90},
            {"paperId": "c", "publicationDate": "2021-03-09", "citationCount": 7},
            {"paperId": "d"},
        ]
        with stub_server(lambda _r: (200, answer("semantic_scholar", papers))) as stub:
            works = index("semantic_scholar", stub.url).search(WorkSearch(query="x", count=2, sort=sort))
        [request] = stub.requests
        assert [work.id for work in works] == ids
        assert sent(request)[1]["limit"] == ("2" if sort is WorkSort.RELEVANCE else "100")
        assert "sort" not in sent(request)[1]

    def test_a_lookup_asks_for_the_paper_by_its_doi(self) -> None:
        """SCH-02."""
        with stub_server(lambda _r: (200, SEMANTIC_SCHOLAR_WORK)) as stub:
            index("semantic_scholar", stub.url).lookup("10.5555/abc.123")
        [request] = stub.requests
        target, _, _ = request.path.partition("?")
        assert (request.method, target) == ("GET", "/paper/DOI:10.5555/abc.123")
        assert set(sent(request)[1]) == {"fields"}

    @pytest.mark.parametrize(
        ("status", "error", "calls"),
        [
            (400, InvalidRequestError, 1),
            (401, ProviderRejectedError, 1),
            (403, ProviderRejectedError, 1),
            (404, ProviderRejectedError, 1),  # of a search: the path is the adapter's
            (429, DependencyUnavailableError, 3),
            (500, DependencyUnavailableError, 1),
            (302, ProviderRejectedError, 1),
        ],
    )
    def test_what_each_status_means(self, status: int, error: type[DomainError], calls: int) -> None:
        """SCH-03: its rate limit gives no time to wait, and is an outage after two more attempts."""
        raised, made = fails(
            "semantic_scholar", lambda: httpx.Response(status, json={"error": QUERY, "message": QUERY})
        )
        assert (type(raised), made) == (error, calls)

    @pytest.mark.parametrize("body", [{"total": 0, "offset": 0}, {"total": 0, "offset": 0, "data": []}, {"data": []}])
    def test_a_search_that_found_nothing_is_empty(self, body: dict[str, Any]) -> None:
        """SCH-01."""
        assert (
            answering("semantic_scholar", lambda _r: httpx.Response(200, json=body)).search(WorkSearch(query="x")) == ()
        )

    @pytest.mark.parametrize(
        "body",
        [{}, {"total": 5}, {"data": "none"}, {"total": "0"}, {"total": False}, {"total": 0.0}, {"message": "x"}],
        ids=[
            "empty",
            "papers without a list",
            "text for a list",
            "a count that is text",
            "no count",
            "a fraction",
            "a message",
        ],
    )
    def test_an_answer_that_is_not_a_search_is_an_outage(self, body: dict[str, Any]) -> None:
        """SCH-03: an error is never read as "nothing found"."""
        raised, made = fails("semantic_scholar", lambda: httpx.Response(200, json=body))
        assert (type(raised), made) == (DependencyUnavailableError, 1)

    def test_what_only_semantic_scholar_says_of_a_work(self) -> None:
        """SCH-04: no word about a retraction, so none is claimed."""
        work = found("semantic_scholar", SEMANTIC_SCHOLAR_WORK)
        assert work.id == "paper1"
        assert work.authors == (Author(name="Ada Quillfeather"), Author(name="Bram van der Tindle"))
        assert (work.issue, work.publisher, work.retracted) == ("", "", None)
        assert work.open_access_url == "https://example.org/a.pdf"

    def test_without_a_doi_a_paper_is_at_its_page_of_the_index(self) -> None:
        """SCH-04."""
        work = found("semantic_scholar", SEMANTIC_SCHOLAR_WORK | {"externalIds": {"CorpusId": 1}})
        assert (work.doi, work.url) == (None, "https://www.semanticscholar.org/paper/paper1")

    @pytest.mark.parametrize(
        ("pdf", "address"),
        [
            ({"url": "https://example.org/a.pdf"}, "https://example.org/a.pdf"),
            ({"url": "", "status": None}, None),
            ({"url": "javascript:alert(1)"}, None),
            ({"status": "CLOSED"}, None),
            ("https://example.org/a.pdf", None),
            (None, None),
        ],
    )
    def test_a_copy_is_free_where_it_names_one(self, pdf: object, address: str | None) -> None:
        """SCH-04."""
        assert found("semantic_scholar", SEMANTIC_SCHOLAR_WORK | {"openAccessPdf": pdf}).open_access_url == address

    @pytest.mark.parametrize(
        ("kinds", "kind"),
        [
            (["JournalArticle"], WorkType.ARTICLE),
            (["Journal Article", "Review"], WorkType.ARTICLE),
            (["Review"], WorkType.ARTICLE),
            (["CaseReport"], WorkType.ARTICLE),
            (["ClinicalTrial"], WorkType.ARTICLE),
            (["MetaAnalysis"], WorkType.ARTICLE),
            (["Study"], WorkType.ARTICLE),
            (["Editorial"], WorkType.ARTICLE),
            (["LettersAndComments"], WorkType.ARTICLE),
            (["Conference"], WorkType.ARTICLE),
            (["Book"], WorkType.BOOK),
            (["BookSection"], WorkType.CHAPTER),
            (["Book Section"], WorkType.CHAPTER),
            (["Dataset"], WorkType.DATASET),
            (["News"], WorkType.OTHER),
            (["News", "Book"], WorkType.BOOK),
            (["a kind added tomorrow"], WorkType.OTHER),
            ([None, 7, ["Book"]], WorkType.OTHER),
            ([], WorkType.OTHER),
            (None, WorkType.OTHER),
            ("JournalArticle", WorkType.OTHER),
        ],
    )
    def test_each_kind_is_one_of_the_seven(self, kinds: object, kind: WorkType) -> None:
        """SCH-04: the first of a paper's kinds that is one of them; the document writes them in two ways."""
        assert found("semantic_scholar", SEMANTIC_SCHOLAR_WORK | {"publicationTypes": kinds}).type is kind

    def test_the_venue_is_the_journal_s_name_where_it_names_no_venue(self) -> None:
        """SCH-04."""
        assert found("semantic_scholar", SEMANTIC_SCHOLAR_WORK | {"venue": ""}).venue == "J. Imag. Res."
        assert found("semantic_scholar", SEMANTIC_SCHOLAR_WORK | {"venue": None, "journal": None}).venue == ""

    def test_a_paper_dated_by_its_year_alone_has_that_date(self) -> None:
        """SCH-04."""
        work = found("semantic_scholar", SEMANTIC_SCHOLAR_WORK | {"publicationDate": None})
        assert (work.published, work.year) == ("2021", 2021)


# -- What every adapter's calls share ------------------------------------------------------------------------------


class TestCalls:
    """Retries within one timeout, no redirects, bounded answers."""

    @pytest.mark.parametrize(
        ("headers", "calls"),
        [
            ({"retry-after": "1"}, 3),
            ({"retry-after": "5"}, 3),
            ({"retry-after": "6"}, 1),  # too long to wait for
            ({"retry-after": "soon"}, 3),  # no guidance
            ({}, 3),
        ],
    )
    @pytest.mark.parametrize("call", CALLS)
    def test_a_retry_waits_only_as_long_as_it_can(self, call: str, headers: dict[str, str], calls: int) -> None:
        """SCH-03: at most two retries."""
        _, made = fails("crossref", lambda: httpx.Response(429, headers=headers), call)
        assert made == calls

    def test_a_wait_is_the_one_the_index_asked_for_or_grows(self) -> None:
        """SCH-03."""
        asked: list[float] = []
        for headers in ({"retry-after": "2"}, {}):
            built = answering(
                "crossref", lambda _r, headers=headers: httpx.Response(503, headers=headers), sleep=asked.append
            )
            with pytest.raises(DependencyUnavailableError):
                built.search(WorkSearch(query="x"))
        assert asked == [2.0, 2.0, 0.5, 1.0]

    def test_retries_share_one_timeout(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """SCH-03: SCHOLAR_TIMEOUT_SECONDS bounds a search, not each of its attempts."""
        now = [1_000.0]
        monkeypatch.setattr(adapter_http, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=lambda _s: None))
        timeouts: list[float] = []

        def handler(request: httpx.Request) -> httpx.Response:
            timeouts.append(request.extensions["timeout"]["read"])
            if len(timeouts) == 1:
                now[0] += 7.0  # the first attempt used 7 s of the 10 s
                return httpx.Response(503, headers={"retry-after": "1"})
            return httpx.Response(200, json=answer("crossref", []))

        def sleep(seconds: float) -> None:
            now[0] += seconds

        answering("crossref", handler, sleep=sleep).search(WorkSearch(query="x"))
        assert timeouts == [pytest.approx(10.0), pytest.approx(2.0)]

    def test_a_retry_that_cannot_fit_is_not_made(self) -> None:
        """SCH-03."""
        calls = 0

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(429, headers={"retry-after": "5"})

        with pytest.raises(DependencyUnavailableError):
            answering("crossref", handler, timeout=3.0).search(WorkSearch(query="x"))
        assert calls == 1

    @pytest.mark.parametrize(
        ("date", "calls", "waits"),
        [
            ("Wed, 21 Oct 2015 07:28:00 GMT", 3, [0.0, 0.0]),  # passed: nothing left to wait for
            ("Fri, 01 Jan 2100 00:00:00 GMT", 1, []),  # too long to wait for
        ],
    )
    @pytest.mark.parametrize("call", CALLS)
    def test_a_wait_given_as_a_date_is_read(self, call: str, date: str, calls: int, waits: list[float]) -> None:
        """SCH-03: ``Retry-After`` may be a date."""
        asked: list[float] = []
        made = 0

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal made
            made += 1
            return httpx.Response(429, headers={"retry-after": date})

        with pytest.raises(DependencyUnavailableError):
            run(answering("crossref", handler, sleep=asked.append), call)
        assert (made, asked) == (calls, waits)

    @pytest.mark.parametrize("call", CALLS)
    def test_connecting_to_one_address_has_a_bound_of_its_own(self, call: str, monkeypatch: pytest.MonkeyPatch) -> None:
        """SCH-03: a name's addresses are tried one after another, so a silent one leaves time for the next."""
        monkeypatch.setattr(adapter_http, "time", SimpleNamespace(monotonic=lambda: 1_000.0, sleep=lambda _s: None))
        timeouts: list[dict[str, float]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            timeouts.append(request.extensions["timeout"])
            return httpx.Response(404) if call == "lookup" else httpx.Response(200, json=answer("crossref", []))

        run(answering("crossref", handler), call)
        assert timeouts == [{"connect": 3.0, "read": 10.0, "write": 10.0, "pool": 10.0}]

    def test_an_answer_that_takes_longer_than_the_timeout_is_given_up(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """SCH-03: the body is checked against the deadline between its pieces."""
        now = [1_000.0]
        monkeypatch.setattr(adapter_http, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=lambda _s: None))
        read = 0

        class Trickle(httpx.SyncByteStream):
            def __iter__(self) -> Iterator[bytes]:
                nonlocal read
                for _ in range(1_000):
                    read += 1
                    now[0] += 1.0
                    yield b" "

        with pytest.raises(DependencyUnavailableError):
            answering("crossref", lambda _r: httpx.Response(200, stream=Trickle())).search(WorkSearch(query="x"))
        assert read <= 12

    @pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
    @pytest.mark.parametrize("call", CALLS)
    @pytest.mark.parametrize("provider", INDEXES)
    def test_a_search_is_sent_again_only_where_the_index_did_not_take_it(
        self, provider: str, call: str, status: int
    ) -> None:
        """SCH-03: OpenAlex bills a search, so one that may have been taken is not sent again. A lookup costs nothing."""
        _, made = fails(provider, lambda: httpx.Response(status, json={}), call)
        assert made == (3 if call == "lookup" or status in (429, 503) else 1)

    @pytest.mark.parametrize(
        ("error", "sent"),
        [
            (httpx.ConnectError, False),
            (httpx.ConnectTimeout, False),
            (httpx.PoolTimeout, False),
            (httpx.ReadTimeout, True),
            (httpx.ReadError, True),
            (httpx.WriteError, True),
            (httpx.WriteTimeout, True),
            (httpx.RemoteProtocolError, True),
        ],
    )
    @pytest.mark.parametrize("call", CALLS)
    def test_a_network_failure_is_tried_again_where_that_costs_nothing_and_is_then_an_outage(
        self, call: str, error: type[httpx.TransportError], sent: bool
    ) -> None:
        """SCH-03, SCH-06: a search whose request may have reached the index is not sent again. An index that is down
        affects only what searches."""
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            raise error(f"failed for {request.url}", request=request)

        with pytest.raises(DependencyUnavailableError):
            run(answering("openalex", handler), call)
        assert calls == (1 if call == "search" and sent else 3)

    @pytest.mark.parametrize("provider", INDEXES)
    def test_a_redirect_is_not_followed(self, provider: str) -> None:
        """A redirect would send the query, and the key, somewhere else."""
        with stub_server(lambda _r: (200, {})) as elsewhere:
            location = {"location": f"{elsewhere.url}/stolen"}
            raised, calls = fails(provider, lambda: httpx.Response(302, headers=location))
            if provider != "crossref":
                looked_up, lookups = fails(provider, lambda: httpx.Response(301, headers=location), "lookup")
                assert (type(looked_up), lookups) == (ProviderRejectedError, 1)
        assert (type(raised), calls, elsewhere.requests) == (ProviderRejectedError, 1, [])

    @pytest.mark.parametrize("status", [200, 404, 429])
    @pytest.mark.parametrize("encoding", ["gzip", "br", "deflate", "gzip, identity"])
    @pytest.mark.parametrize("call", CALLS)
    def test_a_compressed_answer_is_refused_without_being_read(self, call: str, status: int, encoding: str) -> None:
        """A few kilobytes can unpack to gigabytes before a count of bytes sees them: nothing is unpacked."""

        class MustNotBeRead(httpx.SyncByteStream):
            def __iter__(self) -> Iterator[bytes]:
                raise AssertionError("the compressed answer was read")

        raised, calls = fails(
            "openalex",
            lambda: httpx.Response(status, headers={"content-encoding": encoding}, stream=MustNotBeRead()),
            call,
        )
        assert (type(raised), calls) == (DependencyUnavailableError, 1)

    def test_an_answer_that_says_identity_is_read(self) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            headers = {"content-encoding": "identity"}
            return httpx.Response(200, headers=headers, stream=httpx.ByteStream(b'{"results": []}'))

        assert answering("openalex", handler).search(WorkSearch(query="x")) == ()

    @pytest.mark.parametrize("call", CALLS)
    def test_an_answer_too_large_is_not_read_whole(self, call: str) -> None:
        """An index's answer is a megabyte or two; one that sends more is not believed."""
        read = 0

        class Endless(httpx.SyncByteStream):
            def __iter__(self) -> Iterator[bytes]:
                nonlocal read
                for _ in range(10_000):
                    read += 65_536
                    yield b"x" * 65_536

        raised, calls = fails("openalex", lambda: httpx.Response(200, stream=Endless()), call)
        assert (type(raised), calls) == (DependencyUnavailableError, 1)
        assert read <= adapter_http.MAX_RESPONSE_BYTES + 65_536

    @pytest.mark.parametrize(
        "content",
        [
            b"<html>not json</html>",
            b"",
            b"[" * 100_000,
            b'{"results": "none"}',
            b"[1, 2]",
            b'"text"',
            b"1" * 5_000,
            b"null",
        ],
    )
    @pytest.mark.parametrize("provider", INDEXES)
    def test_an_answer_of_another_shape_is_an_outage(self, provider: str, content: bytes) -> None:
        """SCH-06: never "nothing found"."""
        raised, _ = fails(provider, lambda: httpx.Response(200, content=content))
        assert type(raised) is DependencyUnavailableError

    def test_the_client_is_closed_with_the_adapter(self) -> None:
        built = index("openalex")
        built.close()
        assert built._client.is_closed


# -- A DOI in a path (SCH-02) --------------------------------------------------------------------------------------

# DOIs with the characters real ones have, in their one form: the old serial item identifiers of publishers hold
# brackets, colons, angle brackets and a semicolon.
SPECIAL_DOIS = [
    "10.5555/a/b/c",
    "10.5555//a",
    "10.5555/a//b/",
    "10.5555/a#b",
    "10.5555/a?b=c",
    "10.5555/100%done",
    "10.5555/a%2fb",
    "10.5555/%2e%2e/b",
    "10.5555/a<b>c",
    "10.5555/a;b",
    "10.5555/(a)b",
    "10.5555/(sici)1097-4571(199205)43:4<284::aid-test3>3.0.co;2-0",
    "10.5555/caf\u00e9",
    "10.5555/\u6f22\u5b57",
    "10.5555/\U0001f600",
    '10.5555/a"b',
    "10.5555/a{b}c",
    "10.5555/a\\b",
    "10.5555/a^b`c|d",
    "10.5555/a+b&c=d",
    "10.5555/a@b:c",
    "10.5555/...",
    "10.5555/a/.b/..c",
]
LOOKUP_PATHS = {"openalex": "/works/doi:", "crossref": "/works/", "semantic_scholar": "/paper/DOI:"}
_WRITTEN_AS_IT_IS = re.compile(r"[A-Za-z0-9._~/-]|%[0-9A-F]{2}")


def _read_by_a_server(text: str) -> str:
    """``text`` with its escapes read once, as the server that gets the address reads them."""
    return re.sub(r"(?:%[0-9A-F]{2})+", lambda run: bytes.fromhex(run[0].replace("%", "")).decode("utf-8"), text)


class TestADoiInAPath:
    @pytest.mark.parametrize("doi", SPECIAL_DOIS)
    @pytest.mark.parametrize("provider", INDEXES)
    def test_whatever_a_doi_holds_it_is_the_end_of_the_path_and_nothing_else(self, provider: str, doi: str) -> None:
        """SCH-02: what the index receives, byte for byte. Nothing of a DOI ends the path, starts a query, climbs out
        of the path or is an escape that its writer chose."""
        with stub_server(lambda _r: (404, {})) as stub:
            assert index(provider, stub.url).lookup(doi) is None
        [request] = stub.requests
        target, _, _query = request.path.partition("?")
        assert "#" not in request.path
        assert target.startswith(LOOKUP_PATHS[provider])
        written = target[len(LOOKUP_PATHS[provider]) :]
        assert "".join(_WRITTEN_AS_IT_IS.findall(written)) == written
        assert _read_by_a_server(written) == doi
        assert ("/" in written) is (provider != "crossref")

    @pytest.mark.parametrize(
        "text",
        [
            "10.5555/../../admin",
            "10.5555/a/../b",
            "10.5555/./a",
            "10.5555/a/..",
            "../works",
            "10.5555/A",
            "10.5555/a b",
            "10.5555/a\nb",
            "https://doi.org/10.5555/a",
            "10.5555/" + "a" * 300,
            "",
        ],
    )
    @pytest.mark.parametrize("provider", INDEXES)
    def test_what_is_no_doi_in_its_one_form_is_never_written_into_a_path(self, provider: str, text: str) -> None:
        """SCH-02: the service gives an adapter a DOI in its one form. Should anything else ever reach one, it is
        refused before a call: ``..`` would name another path of the index."""
        with stub_server(lambda _r: (200, {})) as stub, pytest.raises(InvalidRequestError):
            index(provider, stub.url).lookup(text)
        assert stub.requests == []


class TestLookup:
    @pytest.mark.parametrize("provider", INDEXES)
    def test_a_doi_that_nobody_registered_is_no_work(self, provider: str) -> None:
        """SCH-01: a 404 is an answer, not a failure, and is asked once."""
        calls = 0

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(404, json={"error": "Not Found", "message": DOI})

        assert answering(provider, handler).lookup(DOI) is None
        assert calls == 1

    @pytest.mark.parametrize("status", [500, 502, 503, 504, 429])
    @pytest.mark.parametrize("provider", INDEXES)
    def test_an_index_that_is_down_is_not_a_doi_that_nobody_registered(self, provider: str, status: int) -> None:
        """SCH-03: the difference between "no such work" and "ask again later"."""
        raised, made = fails(provider, lambda: httpx.Response(status), "lookup")
        assert (type(raised), made) == (DependencyUnavailableError, 3)

    @pytest.mark.parametrize(
        ("status", "error"), [(400, InvalidRequestError), (401, ProviderRejectedError), (403, ProviderRejectedError)]
    )
    @pytest.mark.parametrize("provider", INDEXES)
    def test_a_refused_lookup_says_what_was_refused(self, provider: str, status: int, error: type[DomainError]) -> None:
        """SCH-03: the DOI, not "the query"."""
        raised, made = fails(provider, lambda: httpx.Response(status, json={"error": DOI}), "lookup")
        assert (type(raised), made) == (error, 1)
        if error is InvalidRequestError:
            assert str(raised) == "The scholarly index refused this DOI."

    @pytest.mark.parametrize("provider", INDEXES)
    def test_a_refused_search_says_to_ask_for_less(self, provider: str) -> None:
        raised, _ = fails(provider, lambda: httpx.Response(400))
        assert str(raised) == "The scholarly index refused the query. Try a shorter or simpler one."

    @pytest.mark.parametrize("provider", INDEXES)
    def test_a_work_without_what_tells_it_from_another_is_an_outage(self, provider: str) -> None:
        """SCH-03: the index has the work, so the answer is neither "no such work" nor a work."""
        body = one(provider, NO_ID[provider])
        raised, made = fails(provider, lambda: httpx.Response(200, json=body), "lookup")
        assert (type(raised), made) == (DependencyUnavailableError, 1)


# -- A record that does not fit (SCH-04) ---------------------------------------------------------------------------

UNFIT = "UNFITCANARY"


def titled(provider: str, number: int, title: str) -> dict[str, Any]:
    if provider == "openalex":
        return {"id": f"https://openalex.org/W{number}", "display_name": title}
    if provider == "crossref":
        return {"DOI": f"10.5555/w{number}", "title": [title]}
    return {"paperId": f"w{number}", "title": title}


def named(provider: str, number: int, name: str) -> dict[str, Any]:
    record = titled(provider, number, "Fine")
    if provider == "openalex":
        return record | {"authorships": [{"author": {"display_name": name}}]}
    if provider == "crossref":
        return record | {"author": [{"family": name}]}
    return record | {"authors": [{"name": name}]}


@pytest.fixture
def two_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    """A kernel whose rule for a line takes out a word that this pack's cleaning leaves in: the next difference
    between the two, of whatever kind. ``Work`` and ``Author`` then refuse what was cleaned for them."""
    monkeypatch.setattr(domain_works, "one_line", lambda text, limit: one_line(text.replace(UNFIT, ""), limit))


def left_out(caplog: pytest.LogCaptureFixture) -> list[tuple[object, object, object]]:
    return [
        (vars(record)["provider"], vars(record)["count"], vars(record)["parts"])
        for record in caplog.records
        if record.getMessage() == "scholar_records_left_out"
    ]


class TestARecordThatDoesNotFit:
    """Defence in depth: ``Work.from_index`` raises nothing (tests/unit/test_scholar_domain.py), and should it ever,
    one stranger's record does not fail the search it came in."""

    @pytest.mark.parametrize("provider", INDEXES)
    def test_it_is_left_out_and_the_search_answers_with_the_others(
        self, provider: str, two_rules: None, caplog: pytest.LogCaptureFixture, log_output: Callable[[], str]
    ) -> None:
        records = [
            titled(provider, 1, "First"),
            titled(provider, 2, f"A title {UNFIT} of a stranger"),
            titled(provider, 3, "Third"),
        ]
        body = answer(provider, records)
        works = answering(provider, lambda _r: httpx.Response(200, json=body)).search(WorkSearch(query=QUERY))
        assert [work.title for work in works] == ["First", "Third"]
        assert left_out(caplog) == [(provider, 1, "title")]
        assert UNFIT not in log_output()
        assert "stranger" not in log_output()

    @pytest.mark.parametrize("provider", INDEXES)
    def test_each_is_counted_and_its_part_named_once(
        self, provider: str, two_rules: None, caplog: pytest.LogCaptureFixture, log_output: Callable[[], str]
    ) -> None:
        """What is logged is a code: the provider, how many, and which parts. Never the record's text."""
        records = [
            titled(provider, 1, f"{UNFIT} one"),
            named(provider, 2, f"{UNFIT} Quillfeather"),
            titled(provider, 3, "Third"),
            titled(provider, 4, f"{UNFIT} two"),
        ]
        body = answer(provider, records)
        works = answering(provider, lambda _r: httpx.Response(200, json=body)).search(WorkSearch(query=QUERY))
        assert [work.title for work in works] == ["Third"]
        assert left_out(caplog) == [(provider, 3, "author.name,title")]
        assert UNFIT not in log_output()
        assert "Quillfeather" not in log_output()

    @pytest.mark.parametrize("provider", INDEXES)
    def test_a_lookup_s_only_record_is_an_outage_and_not_a_missing_work(
        self, provider: str, two_rules: None, caplog: pytest.LogCaptureFixture, log_output: Callable[[], str]
    ) -> None:
        body = one(provider, titled(provider, 1, f"A title {UNFIT} of a stranger"))
        raised, made = fails(provider, lambda: httpx.Response(200, json=body), "lookup")
        assert (type(raised), made) == (DependencyUnavailableError, 1)
        assert left_out(caplog) == [(provider, 1, "title")]
        shown = "".join(traceback.format_exception(raised)) + str(raised) + repr(raised)
        assert raised.__context__ is None
        assert UNFIT not in log_output() + shown
        assert "scholar_request_failed" in log_output()

    def test_a_search_of_fitting_records_logs_nothing(self, caplog: pytest.LogCaptureFixture) -> None:
        body = answer("openalex", [OPENALEX_WORK])
        answering("openalex", lambda _r: httpx.Response(200, json=body)).search(WorkSearch(query="x"))
        assert left_out(caplog) == []

    def test_an_error_that_names_no_part_is_counted_as_unknown(
        self, caplog: pytest.LogCaptureFixture, log_output: Callable[[], str]
    ) -> None:
        """Any ``ValueError`` of a record's making, and nothing of its message."""
        made = Work.from_index(id="kept")

        def read(record: dict[str, Any]) -> Work | None:
            if record.get("bad"):
                raise ValueError(f"cannot read {UNFIT}")
            return made

        works = index("openalex")._works([{"bad": True}, {}, {"bad": True}], read, most=3)
        assert works == (made,)
        assert left_out(caplog) == [("openalex", 2, "unknown")]
        assert UNFIT not in log_output()

    def test_an_error_that_is_no_record_s_is_not_hidden(self) -> None:
        """Only what says that a value does not fit: a mistake of the code is seen."""

        def read(_record: dict[str, Any]) -> Work | None:
            raise KeyError("a mistake")

        with pytest.raises(KeyError):
            index("openalex")._works([{}], read, most=1)


# -- An answer of more records than were asked for (SCH-04) --------------------------------------------------------


class TestAnAnswerOfMoreThanWasAskedFor:
    """An answer may be 8,000,000 bytes, which is room for tens of thousands of short records, and making a work of
    each takes seconds of a thread. No more records are read than the index was asked for."""

    @pytest.mark.parametrize("provider", INDEXES)
    def test_no_more_records_are_read_than_were_asked_for(self, provider: str) -> None:
        body = answer(provider, [titled(provider, number, f"Work {number}") for number in range(1, 501)])
        built = answering(provider, lambda _r: httpx.Response(200, json=body))
        works = built.search(WorkSearch(query=QUERY, count=3))
        assert [work.title for work in works] == ["Work 1", "Work 2", "Work 3"]

    @pytest.mark.parametrize("provider", INDEXES)
    def test_what_is_no_record_counts_among_those_read(self, provider: str) -> None:
        """Otherwise an answer of junk before its works would be read to its end."""
        records = [None, "text", 7, *(titled(provider, number, f"Work {number}") for number in range(1, 501))]
        body = answer(provider, records)
        built = answering(provider, lambda _r: httpx.Response(200, json=body))
        assert [work.title for work in built.search(WorkSearch(query=QUERY, count=5))] == ["Work 1", "Work 2"]

    def test_crossref_is_read_as_far_as_it_was_asked_when_free_works_are_chosen_here(self) -> None:
        """Three times the works wanted are asked for then (the adapter's own rule), and as many are read."""
        free = [{"URL": "https://creativecommons.org/licenses/by/4.0/", "content-version": "vor", "delay-in-days": 0}]
        records = [titled("crossref", number, f"Work {number}") | {"license": free} for number in range(1, 501)]
        body = answer("crossref", records)
        built = answering("crossref", lambda _r: httpx.Response(200, json=body))
        works = built.search(WorkSearch(query=QUERY, count=2, open_access=True))
        assert [work.title for work in works] == [f"Work {number}" for number in range(1, 7)]

    @pytest.mark.parametrize("provider", ["crossref", "semantic_scholar"])
    def test_as_far_as_a_hundred_are_read_when_the_order_is_made_here(self, provider: str) -> None:
        def dated(number: int) -> dict[str, Any]:
            year = 1000 + number
            return {"issued": {"date-parts": [[year]]}} if provider == "crossref" else {"year": year}

        records = [titled(provider, number, f"Work {number}") | dated(number) for number in range(1, 501)]
        body = answer(provider, records)
        built = answering(provider, lambda _r: httpx.Response(200, json=body))
        works = built.search(WorkSearch(query=QUERY, count=2, sort=WorkSort.NEWEST))
        assert len(works) == 100
        assert works[0].title == "Work 100"  # the newest of the hundred that were read, not of the five hundred

    @pytest.mark.parametrize(("place", "free"), [(50, True), (51, False)])
    def test_of_a_record_s_licences_crossref_s_first_fifty_are_read(self, place: int, free: bool) -> None:
        """Each licence's address is read, which takes time, and a record's list has no end of its own."""
        other = {"URL": "https://example.com/licence", "content-version": "vor", "delay-in-days": 0}
        open_one = other | {"URL": "https://creativecommons.org/licenses/by/4.0/"}
        record = titled("crossref", 1, "Work") | {"license": [other] * (place - 1) + [open_one]}
        assert (found("crossref", record).open_access_url is not None) is free

    @pytest.mark.parametrize("provider", INDEXES)
    def test_one_record_that_fills_an_answer_is_read_in_time(self, provider: str) -> None:
        """The member of a record that costs most to read, as long as an answer has room for."""
        if provider == "openalex":
            member = {"authorships": [{"author": {"display_name": f"Ada Quillfeather {n}"}} for n in range(120_000)]}
        elif provider == "crossref":
            licence = {"URL": "https://example.com/licence", "content-version": "vor", "delay-in-days": 0}
            member = {"license": [licence | {"start": {"timestamp": n}} for n in range(60_000)]}
        else:
            member = {"publicationTypes": [f"A kind of its own {n}" for n in range(250_000)]}
        content = json.dumps(answer(provider, [titled(provider, 1, "Work") | member])).encode()
        assert 4_000_000 < len(content) <= adapter_http.MAX_RESPONSE_BYTES
        built = answering(provider, lambda _r: httpx.Response(200, content=content))
        started = time.thread_time()
        works = built.search(WorkSearch(query=QUERY, count=1))
        assert time.thread_time() - started < 2.0
        assert [work.title for work in works] == ["Work"]

    @pytest.mark.parametrize("provider", INDEXES)
    def test_the_largest_answer_takes_the_time_of_what_was_asked_for(self, provider: str) -> None:
        """As many short records as an answer has room for. No deadline is checked while an answer is read, so its
        time is that of parsing it and of making twenty-five works, whatever the machine's other work."""
        records = [titled(provider, number, f"Work {number}") for number in range(1, 100_001)]
        content = json.dumps(answer(provider, records)).encode()
        assert 4_000_000 < len(content) <= adapter_http.MAX_RESPONSE_BYTES
        built = answering(provider, lambda _r: httpx.Response(200, content=content))
        started = time.thread_time()
        works = built.search(WorkSearch(query=QUERY, count=25))
        assert time.thread_time() - started < 2.0
        assert len(works) == 25


# -- An answer of any shape (SCH-04) -------------------------------------------------------------------------------

# Every name the adapters ask for or read: those of a record's root, which are the fields they ask for, and those
# under them.
_INNER_NAMES = (
    "results meta timed_out data total message items volume issue first_page last_page author raw_author_name "
    "orcid landing_page_url source host_organization_name is_oa oa_url given family suffix name ORCID date-parts "
    "content-version delay-in-days pages"
)
_NAMES = sorted(
    {
        *openalex._LIST_FIELDS.split(","),
        *crossref._FIELDS.split(","),
        *semantic_scholar._FIELDS.split(","),
        *_INNER_NAMES.split(),
    }
)
_LEAVES: tuple[object, ...] = (
    None,
    True,
    False,
    0,
    -1,
    7,
    2021,
    2**60,
    1.5,
    float("nan"),
    float("inf"),
    "",
    "text",
    "<b>x</b> &amp; <jats:title>Abstract</jats:title>",
    "10.5555/ABC.1",
    "https://doi.org/10.5555/abc.1",
    "https://example.com/a",
    "https://creativecommons.org/licenses/by/4.0/",
    "javascript:alert(1)",
    "2021-03-09",
    "retraction",
    "vor",
    "article",
    "day",
    f"https://orcid.org/{ORCID}",
    "x" * 5_000,
    "\ud800",
    "a\u3000\ufe0fb",
    "\x00\u202e",
)
_IDS = {"id": "https://openalex.org/W1", "DOI": "10.5555/abc.1", "paperId": "paper1"}


def _any_shape(drawn: random.Random, depth: int = 0) -> Any:
    kind = drawn.randrange(6 if depth < 4 else 3)
    if kind < 3:
        return drawn.choice(_LEAVES)
    if kind == 3:
        return [_any_shape(drawn, depth + 1) for _ in range(drawn.randrange(4))]
    return {drawn.choice(_NAMES): _any_shape(drawn, depth + 1) for _ in range(drawn.randrange(6))}


def _mutated(drawn: random.Random, value: Any) -> Any:
    """``value`` with some of its parts, at any depth, replaced by anything."""
    if drawn.random() < 0.12:
        return _any_shape(drawn, 2)
    if isinstance(value, dict):
        return {name: _mutated(drawn, part) for name, part in value.items()}
    if isinstance(value, list):
        return [_mutated(drawn, part) for part in value]
    return value


def _any_record(drawn: random.Random, provider: str) -> Any:
    """A record of ``provider`` in which anything stands anywhere: a good one with parts replaced, or one made of
    the names the adapters read with anything under them. Most have what tells a work from another, so that all of
    a work is made of them."""
    if drawn.random() < 0.5:
        return _mutated(drawn, WORKS[provider])
    record = {name: _any_shape(drawn, 1) for name in drawn.sample(_NAMES, drawn.randrange(len(_NAMES)))}
    return record | _IDS if drawn.random() < 0.8 else record


@pytest.mark.parametrize("provider", INDEXES)
def test_an_answer_of_any_shape_is_works_or_one_of_the_pack_s_errors(provider: str) -> None:
    """SCH-04, SCH-06: an index's answer is a stranger's. Whatever stands where a text, a number, a list or an object
    should, a search returns works or raises an error of the kernel's, and so does a lookup. Fixed seed."""
    drawn = random.Random(20261225)
    works = 0
    for round_ in range(400):
        if round_ % 2:
            body = answer(provider, [_any_record(drawn, provider) for _ in range(drawn.randrange(5))])
        else:
            body = one(provider, _any_record(drawn, provider)) if drawn.random() < 0.9 else _any_shape(drawn)
        content = json.dumps(body).encode()
        built = answering(provider, lambda _r, content=content: httpx.Response(200, content=content))
        for call in CALLS:
            try:
                result = run(built, call)
            except DomainError:
                continue
            made = result if call == "search" else (() if result is None else (result,))
            assert all(isinstance(work, Work) for work in made)
            works += len(made)
    assert works > 300  # most records are works: the draw reaches all that makes one


# -- The mock (SCH-01) ---------------------------------------------------------------------------------------------


class TestMock:
    def test_its_works_are_about_the_query_and_the_same_every_time(self) -> None:
        """SCH-01: the mock needs no key, calls nothing and answers deterministically."""
        kites = WorkSearch(query="red kites", echo_query=True)
        works = MockIndex().search(kites)
        assert works == MockIndex().search(kites)
        assert len(works) == 3
        assert all("red kites" in work.title for work in works)
        assert works != MockIndex().search(WorkSearch(query="otters", echo_query=True))

    def test_its_works_show_every_state_a_page_has(self) -> None:
        """SCH-01: one retracted, one without an abstract, one that is free to read; DOIs of the prefix for examples."""
        works = MockIndex().search(WorkSearch(query="x"))
        assert all(work.doi is not None and work.doi.startswith("10.5555/") for work in works)
        assert all(work.url == f"https://doi.org/{work.doi}" for work in works)
        assert [work.retracted for work in works] == [False, False, True]
        assert [bool(work.abstract) for work in works] == [True, False, True]
        assert [work.open_access_url is not None for work in works] == [True, False, False]
        assert {work.type for work in works} == {WorkType.ARTICLE, WorkType.PREPRINT}
        assert [work.published for work in works] == ["2024-03-15", "2021", "2019-11"]
        assert [len(work.authors) for work in works] == [3, 1, 2]
        assert works[0].authors[1] == Author(name="Bram van der Tindle", family="van der Tindle", given="Bram")
        assert works[1].authors == (Author(name="Society for Imaginary Research"),)
        assert all(author.orcid is None for work in works for author in work.authors)  # an iD is a real person's

    def test_it_repeats_the_query_only_for_a_caller_that_asks(self) -> None:
        """AST-05: a caller whose results a model reads gets back nothing the model wrote, without knowing to ask."""
        works = MockIndex().search(WorkSearch(query="red.example/kites"))
        assert len(works) == 3
        assert not any("kites" in f"{work.title} {work.abstract} {work.venue} {work.url}" for work in works)

    @pytest.mark.parametrize("query", ["nothing", "Nothing to see", "there is nothing here"])
    def test_a_query_with_nothing_in_it_finds_nothing(self, query: str) -> None:
        """So that the empty state can be seen."""
        assert MockIndex().search(WorkSearch(query=query)) == ()

    @pytest.mark.parametrize(
        ("sort", "ids"),
        [
            (WorkSort.RELEVANCE, ["mock-1", "mock-2", "mock-3"]),
            (WorkSort.NEWEST, ["mock-1", "mock-2", "mock-3"]),
            (WorkSort.MOST_CITED, ["mock-3", "mock-1", "mock-2"]),
        ],
    )
    def test_its_works_come_in_the_order_asked_for(self, sort: WorkSort, ids: list[str]) -> None:
        """SCH-02."""
        assert [work.id for work in MockIndex().search(WorkSearch(query="x", sort=sort))] == ids

    def test_what_a_search_asks_for_is_applied_to_its_works_as_to_an_index_s(self) -> None:
        """SCH-02: the years and the free copies are the service's to apply (``filter_works``)."""
        recent = WorkSearch(query="x", year_from=2020)
        assert [work.id for work in filter_works(MockIndex().search(recent), recent)] == ["mock-1", "mock-2"]
        free = WorkSearch(query="x", open_access=True)
        assert [work.id for work in filter_works(MockIndex().search(free), free)] == ["mock-1"]

    def test_a_long_query_is_cut_in_its_works(self) -> None:
        """SCH-04: the mock's text is bounded like an index's."""
        works = MockIndex().search(WorkSearch(query="x" * 400, echo_query=True))
        assert all(len(work.title) <= 120 and len(work.abstract) <= 200 for work in works)

    def test_a_query_that_reads_like_markup_is_text_in_its_works(self) -> None:
        """SCH-04: what the mock repeats is cleaned as an index's text is."""
        [first, *_] = MockIndex().search(WorkSearch(query="<b>kites</b> &amp; <script>x</script>", echo_query=True))
        assert first.title == "kites & : an overview"

    def test_one_doi_has_no_work_and_every_other_has_one(self) -> None:
        """SCH-01: so that "no such work" can be seen."""
        assert mock.MISSING == "10.5555/missing"
        assert MockIndex().lookup("10.5555/missing") is None
        made = MockIndex().lookup("10.1234/any.other")
        assert made == MockIndex().lookup("10.1234/any.other")
        assert (made.doi, made.url, made.id) == (
            "10.1234/any.other",
            "https://doi.org/10.1234/any.other",
            "mock:10.1234/any.other",
        )
        assert "10.1234" not in f"{made.title} {made.abstract}"

    def test_a_work_it_found_is_the_work_looked_up_by_its_doi(self) -> None:
        """SCH-01: what a search shows and what its DOI leads to agree."""
        for work in MockIndex().search(WorkSearch(query="anything else")):
            assert MockIndex().lookup(work.doi) == work


def test_the_modules_name_what_they_were_read_from() -> None:
    """R10: each adapter's docstring names the pages it relies on and the day they were read."""
    for module in (openalex, crossref, semantic_scholar):
        assert "read on 2026-12-25" in (module.__doc__ or "")
        assert "https://" in (module.__doc__ or "")
        assert "docs/limitations.md" in (module.__doc__ or "")


def test_the_base_is_no_index_by_itself() -> None:
    """SCH-01: what the adapters share has neither a search nor a lookup."""
    assert not hasattr(HttpScholarIndex, "search")
    assert not hasattr(HttpScholarIndex, "lookup")


# -- Privacy (SCH-06) ----------------------------------------------------------------------------------------------


@pytest.fixture
def log_output(caplog: pytest.LogCaptureFixture) -> Callable[[], str]:
    """Everything that is logged at DEBUG, as an operator chasing a problem would have it, but for httpx and httpcore:
    their lines name the address of each request, so an app sets both to WARNING, as this one does when it configures
    its logging (tests/unit/test_redaction.py)."""
    for library in ("httpx", "httpcore"):
        caplog.set_level(logging.WARNING, logger=library)
    caplog.set_level(logging.DEBUG)  # last: the level of the capture itself is the one that was set last
    formatter = logging.Formatter()
    # The message with its traceback, and every field a log call added.
    return lambda: "".join(f"{formatter.format(record)} {vars(record)}\n" for record in caplog.records)


class _Endless(httpx.SyncByteStream):
    def __iter__(self) -> Iterator[bytes]:
        for _ in range(10_000):
            yield QUERY.encode() * 4_096


class _Told(httpx.SyncByteStream):
    """A body that repeats what must not be written down, as a stream: httpx would unpack bytes at once."""

    def __iter__(self) -> Iterator[bytes]:
        yield f"{QUERY} {DOI} {KEY} {CONTACT}".encode()


# What an index, or the network before it, can answer, and whether the call then fails.
OUTCOMES = {
    "success": False,
    "nothing": False,
    "refused": True,
    "key refused": True,
    "blocked": True,
    "outage": True,
    "rate limited": True,
    "used up": True,
    "redirect": True,
    "network": True,
    "timeout": True,
    "protocol": True,
    "address": True,
    "compressed": True,
    "too large": True,
    "not json": True,
    "another shape": True,
}
USED_UP = {
    "openalex": (429, {"reason": "daily_budget"}),
    "crossref": (402, {}),
    "semantic_scholar": (402, {}),
}


def _outcome(provider: str, call: str, outcome: str, request: httpx.Request) -> httpx.Response:
    """What is answered for ``outcome``. Every free text of it repeats what must not be written down."""
    told = f"{QUERY} {DOI} {KEY} {CONTACT} {request.url}"
    said = {"error": told, "message": told, "reason": told, "status": "error"}
    if outcome == "network":
        raise httpx.ConnectError(f"cannot connect to {request.url} with {KEY} for {CONTACT}", request=request)
    if outcome == "timeout":
        raise httpx.ReadTimeout(f"timed out reading {request.url}", request=request)
    if outcome == "protocol":
        raise httpx.LocalProtocolError(f"Illegal header value {KEY} {CONTACT} for {request.url}", request=request)
    if outcome == "address":
        raise httpx.InvalidURL(f"Invalid URL component in {request.url}")
    if outcome == "success":
        body = one(provider, WORKS[provider]) if call == "lookup" else answer(provider, [WORKS[provider]])
        return httpx.Response(200, json=body)
    if outcome == "nothing":
        return httpx.Response(404, json=said) if call == "lookup" else httpx.Response(200, json=answer(provider, []))
    if outcome == "used up":
        status, reason = USED_UP[provider]
        return httpx.Response(status, json=said | reason, headers={"retry-after": "7200"})
    if outcome == "redirect":
        return httpx.Response(302, json=said, headers={"location": f"https://elsewhere.invalid/?q={QUERY}&key={KEY}"})
    if outcome == "compressed":
        return httpx.Response(200, headers={"content-encoding": "gzip"}, stream=_Told())
    if outcome == "too large":
        return httpx.Response(200, stream=_Endless())
    if outcome == "not json":
        return httpx.Response(200, content=f"<html>{told}</html>".encode())
    if outcome == "another shape":
        return httpx.Response(200, json=[told])
    status = {"refused": 400, "key refused": 401, "blocked": 403, "outage": 500, "rate limited": 429}[outcome]
    return httpx.Response(status, json=said, headers={"retry-after": "1"} if status == 429 else {})


@pytest.mark.parametrize("outcome", OUTCOMES)
@pytest.mark.parametrize("call", CALLS)
@pytest.mark.parametrize("provider", INDEXES)
def test_neither_the_key_nor_the_address_nor_what_was_asked_reaches_a_log_or_an_error(
    provider: str, call: str, outcome: str, log_output: Callable[[], str]
) -> None:
    """SCH-06: no log line, error or trace holds the query, the DOI, the key, the operator's contact address or the
    address of a call, on any path a call can fail by. httpx writes the address into its errors and keeps the request
    on them: none is the cause or the context of what is raised."""
    built = answering(provider, lambda request: _outcome(provider, call, outcome, request))
    raised: DomainError | None = None
    try:
        run(built, call)
    except DomainError as exc:
        raised = exc
    shown = ""
    if raised is not None:
        shown = "".join(traceback.format_exception(raised)) + str(raised) + repr(raised) + repr(vars(raised))
        assert raised.__cause__ is None
        assert raised.__context__ is None
    written = log_output() + shown + repr(WorkSearch(query=QUERY))
    assert bool(shown) is OUTCOMES[outcome]
    assert ("scholar_request_failed" in written) is OUTCOMES[outcome]
    for secret in SECRETS:
        assert secret not in written, f"{secret} was written for {provider}, {call}, {outcome}"


@pytest.mark.parametrize("provider", INDEXES)
def test_a_failure_is_logged_by_what_an_operator_needs(provider: str, caplog: pytest.LogCaptureFixture) -> None:
    """SCH-06: the provider, the status, and the index's reason where it is a word the adapter knows."""
    body = {"reason": "requests_per_second", "message": QUERY}
    fails(provider, lambda: httpx.Response(429, json=body, headers={"retry-after": "9"}))
    [record] = [record for record in caplog.records if record.getMessage() == "scholar_request_failed"]
    fields = vars(record)
    assert (fields["provider"], fields["http_status"]) == (provider, 429)
    assert fields["reason"] == ("requests_per_second" if provider == "openalex" else "")
    assert record.levelno == logging.WARNING


@pytest.mark.parametrize(
    ("error", "reason"),
    [(httpx.ConnectError, "ConnectError"), (httpx.ReadTimeout, "ReadTimeout"), (httpx.InvalidURL, "InvalidURL")],
)
def test_a_failure_before_any_answer_is_logged_by_its_kind(
    error: type[Exception], reason: str, caplog: pytest.LogCaptureFixture
) -> None:
    """SCH-06: the name of the error's type, never its message."""

    def handler(_request: httpx.Request) -> httpx.Response:
        raise error(f"failed with {KEY}")

    with pytest.raises(DependencyUnavailableError):
        answering("openalex", handler).search(WorkSearch(query="x"))
    [record] = [record for record in caplog.records if record.getMessage() == "scholar_request_failed"]
    assert vars(record)["reason"] == reason
    assert "http_status" not in vars(record)
