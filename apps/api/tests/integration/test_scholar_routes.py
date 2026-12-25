"""Scholarly works over HTTP: the permission, the bounds of a request, the order of the limits, what an index that
refuses, fails or is switched off answers, and what citations take and refuse (SCH-02, SCH-03, SCH-04, SCH-06). The
index is the mock or a fake: none is called here (the adapters have their own tests against a stub server)."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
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
from app.kernel.tenancy import Role
from app.modules.identity.domain import ExternalMembership
from app.modules.scholar.api import CitationStyle, ScholarService
from app.modules.scholar.domain import Author, Work, WorkPartError, WorkSearch, WorkSort
from app.modules.scholar.probe import PROBE_DOI
from tests.conftest import Harness

pytestmark = pytest.mark.db

ACME = "org_acme"
PERSONAL = "/api/v1/scholar"
ORGANIZATION = f"/api/v1/orgs/{ACME}/scholar"
BASES = pytest.mark.parametrize("base", [PERSONAL, ORGANIZATION], ids=["personal", "organization"])
OPERATORS = {"diagnostics_operator_ids": "user_ops"}
CHECK = "/api/v1/diagnostics/integrations/scholar/check"
# What no log line and no error may hold: it stands for what a person searched for, looked up or cited.
CANARY = "zebrafish-canary-7f3a"
CANNOT_BE_CITED = "Work {} of those sent cannot be cited: send it as a search returned it."
WORK = {"id": "w1", "title": "A title"}


class Index:
    """A fake index: it records what it was asked, and answers with ``works`` and ``found`` or raises ``error``."""

    name = "fake"
    max_concurrent = None

    def __init__(self, *works: Work, found: Work | None = None, error: DomainError | None = None) -> None:
        self.works, self.found, self.error = works, found, error
        self.searched: list[WorkSearch] = []
        self.looked_up: list[str] = []

    @property
    def calls(self) -> int:
        return len(self.searched) + len(self.looked_up)

    def search(self, search: WorkSearch) -> tuple[Work, ...]:
        self.searched.append(search)
        if self.error is not None:
            raise self.error
        return self.works

    def lookup(self, doi: str) -> Work | None:
        self.looked_up.append(doi)
        if self.error is not None:
            raise self.error
        return self.found


def work(name: str, **parts: Any) -> Work:
    made = Work.from_index(id=name, title=f"Work {name}", **parts)
    assert made is not None
    return made


def member(h: Harness, user: str = "user_alice") -> dict[str, str]:
    """A session of ``user``, a member of the organization: it passes the personal routes and the organization's."""
    h.directory.set(user, [ExternalMembership(ACME, Role.MEMBER)])
    return h.login(user)


def search(h: Harness, headers: dict[str, str], base: str = PERSONAL, **body: Any) -> httpx.Response:
    return h.client.post(f"{base}/search", json={"query": "sleep", **body}, headers=headers)


def lookup(
    h: Harness, headers: dict[str, str], base: str = PERSONAL, doi: str = "10.5555/mock.overview"
) -> httpx.Response:
    return h.client.post(f"{base}/lookup", json={"doi": doi}, headers=headers)


def cite(
    h: Harness, headers: dict[str, str], base: str = PERSONAL, *, works: list[Any], style: str = "apa"
) -> httpx.Response:
    return h.client.post(f"{base}/citations", json={"works": works, "style": style}, headers=headers)


CALLS = pytest.mark.parametrize("call", [search, lookup], ids=["search", "lookup"])


def answer(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["code"]


def logged(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Every line that was logged, with all that a handler could write of it: its fields and its exception."""
    return [f"{record.getMessage()} {vars(record)}" for record in caplog.records]


# --- A search, a lookup and citations, as the mock answers them (SCH-01, SCH-02) --------------------------------


def test_a_search_returns_works_about_the_query_and_names_the_index(harness: Harness) -> None:
    """SCH-01, SCH-02: a signed-in person searches and gets works with their authors, dates, venues and addresses."""
    response = search(harness, harness.login("user_alice"), query="Sleep and memory")
    assert response.status_code == 200
    body = response.json()
    assert body["provider"] == "mock"
    first, second, third = body["results"]
    assert first == {
        "id": "mock-1",
        "doi": "10.5555/mock.overview",
        "title": "Sleep and memory: an overview",
        "authors": [
            {"name": "Ada Quillfeather", "family": "Quillfeather", "given": "Ada", "suffix": "", "orcid": None},
            {"name": "Bram van der Tindle", "family": "van der Tindle", "given": "Bram", "suffix": "", "orcid": None},
            {"name": "Cleo Marrowby", "family": "Marrowby", "given": "Cleo", "suffix": "", "orcid": None},
        ],
        "authors_left_out": 0,
        "last_author": None,
        "year": 2024,
        "published": "2024-03-15",
        "venue": "Journal of Imaginary Results",
        "type": "article",
        "abstract": "What is known about Sleep and memory, in short. The mock index made this up.",
        "url": "https://doi.org/10.5555/mock.overview",
        "open_access_url": "https://example.org/mock/overview.pdf",
        "cited_by": 42,
        "retracted": False,
        "volume": "12",
        "issue": "3",
        "pages": "101-118",
        "publisher": "Imaginary Press",
    }
    # The states a page has to show: a work without an abstract, by an organization, and one that was retracted.
    assert (second["abstract"], second["type"], second["open_access_url"]) == ("", "preprint", None)
    assert second["authors"] == [
        {"name": "Society for Imaginary Research", "family": "", "given": "", "suffix": "", "orcid": None}
    ]
    assert (third["retracted"], third["published"], third["year"]) == (True, "2019-11", 2019)
    assert set(second) == set(third) == set(first)


def test_a_search_that_finds_nothing_answers_with_no_works(harness: Harness) -> None:
    """SCH-01: the mock's way to show the empty state."""
    response = search(harness, harness.login("user_alice"), query="Nothing about this")
    assert (response.status_code, response.json()) == (200, {"results": [], "provider": "mock"})


def test_a_lookup_returns_the_work_that_has_the_doi(harness: Harness) -> None:
    """SCH-02."""
    response = lookup(harness, harness.login("user_alice"), doi="https://doi.org/10.5555/MOCK.Closer-Look")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"work", "provider"}
    assert body["provider"] == "mock"
    assert (body["work"]["id"], body["work"]["doi"], body["work"]["retracted"]) == (
        "mock-3",
        "10.5555/mock.closer-look",
        True,
    )


def test_a_doi_that_the_mock_has_no_work_for_is_answered_with_404(harness: Harness) -> None:
    """SCH-01, SCH-02."""
    missing = lookup(harness, harness.login("user_alice"), doi="10.5555/missing")
    assert answer(missing) == (404, "NOT_FOUND")
    assert missing.json()["detail"] == "The scholarly index has no work with this DOI."


@BASES
@pytest.mark.parametrize(
    ("style", "media_type"),
    [
        ("bibtex", "application/x-bibtex"),
        ("ris", "application/x-research-info-systems"),
        ("csl-json", "application/vnd.citationstyles.csl+json"),
        ("apa", "text/plain"),
    ],
)
def test_the_works_of_a_search_are_cited_as_they_were_returned_in_each_style(
    make_harness: Callable[..., Harness], base: str, style: str, media_type: str
) -> None:
    """SCH-02, SCH-05: what a search returned goes back whole, every field of it, and comes out in the order sent."""
    h = make_harness()
    a = member(h)
    works = search(h, a, base).json()["results"]
    response = cite(h, a, base, works=works, style=style)
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"text", "media_type"}
    assert body["media_type"] == media_type
    text = body["text"]
    if style == "bibtex":
        entries = [line for line in text.splitlines() if line.startswith("@")]
        assert entries == ["@article{quillfeather2024sleep,", "@misc{research2021open,", "@article{marrowby2019a,"]
    elif style == "ris":
        kinds = [line for line in text.splitlines() if line.startswith("TY  - ")]
        assert kinds == ["TY  - JOUR", "TY  - GEN", "TY  - JOUR"]
        assert text.count("ER  - ") == 3
    elif style == "csl-json":
        assert [item["DOI"] for item in json.loads(text)] == [w["doi"] for w in works]
    else:
        first, second, third = text.splitlines()
        assert first == (
            "Quillfeather, A., van der Tindle, B., & Marrowby, C. (2024). sleep: an overview. "
            "Journal of Imaginary Results, 12(3), 101\u2013118. https://doi.org/10.5555/mock.overview"
        )
        assert second.startswith("Society for Imaginary Research. (2021).")
        assert third.startswith("Marrowby, C., & Quillfeather, A. (2019).")


def test_a_work_is_cited_from_its_id_alone_and_the_parts_left_out_are_left_out(harness: Harness) -> None:
    """SCH-02: only the id is required of a work that is sent back."""
    a = harness.login("user_alice")
    response = cite(harness, a, works=[{"id": "w1"}, {"id": "w2", "title": "On naming", "year": 2021}])
    assert response.status_code == 200
    assert response.json()["text"] == "[No title]. (n.d.).\nOn naming. (2021)."


# --- Who may (SCH-02, TEN-05) ---------------------------------------------------------------------------------


def test_a_member_of_an_organization_uses_the_pack_there_and_a_stranger_does_not(
    make_harness: Callable[..., Harness],
) -> None:
    """SCH-02, TEN-05: the organization's routes need a membership; a stranger is answered like a missing route."""
    h = make_harness()
    alice = member(h)
    h.directory.set("user_bob", [])
    bob = h.login("user_bob")
    for call in (search, lookup):
        assert call(h, alice, ORGANIZATION).status_code == 200
        assert answer(call(h, bob, ORGANIZATION)) == (404, "NOT_FOUND")
    assert cite(h, alice, ORGANIZATION, works=[WORK]).status_code == 200
    assert answer(cite(h, bob, ORGANIZATION, works=[WORK])) == (404, "NOT_FOUND")


@BASES
def test_each_operation_needs_a_signed_in_caller(harness: Harness, base: str) -> None:
    """SCH-02."""
    for operation, body in (
        ("search", {"query": "sleep"}),
        ("lookup", {"doi": "10.5555/mock.overview"}),
        ("citations", {"works": [WORK], "style": "apa"}),
    ):
        refused = harness.client.post(f"{base}/{operation}", json=body)
        assert answer(refused) == (401, "UNAUTHENTICATED")


@BASES
def test_a_session_that_someone_else_started_is_refused_before_anything_counts(
    make_harness: Callable[..., Harness], base: str
) -> None:
    """SCH-02, AUTH: an impersonated session is refused as a decision about the caller, and no index is asked."""
    index = Index(work("w1"))
    h = make_harness(scholar_index=index)
    member(h, "user_a")
    by_support = h.login("user_a", actor="user_support")
    for refused in (search(h, by_support, base), lookup(h, by_support, base), cite(h, by_support, base, works=[WORK])):
        assert answer(refused) == (403, "FORBIDDEN")
    assert index.calls == 0


# --- The bounds of a search (SCH-02) ----------------------------------------------------------------------------


def test_what_a_search_leaves_out_has_the_documented_defaults(make_harness: Callable[..., Harness]) -> None:
    """SCH-02: ten works, every year, free to read or not, in the index's own order; a page's search may be echoed."""
    index = Index()
    h = make_harness(scholar_index=index)
    a = h.login("user_a")
    assert search(h, a).status_code == 200
    asked = {
        "query": "  Two\n\twords ",
        "count": 25,
        "year_from": 1999,
        "year_to": 2001,
        "open_access": True,
        "sort": "most_cited",
    }
    assert search(h, a, **asked).status_code == 200
    first, second = index.searched
    assert first == WorkSearch(
        query="sleep",
        count=10,
        year_from=None,
        year_to=None,
        open_access=False,
        sort=WorkSort.RELEVANCE,
        echo_query=True,
    )
    assert second == WorkSearch(
        query="Two words",
        count=25,
        year_from=1999,
        year_to=2001,
        open_access=True,
        sort=WorkSort.MOST_CITED,
        echo_query=True,
    )


@pytest.mark.parametrize(
    "body",
    [
        {"query": ""},
        {"query": "   \t\n "},
        {"query": "\u200b\u2060"},
        {"query": "x" * 401},
        {"query": "x" * 4001},
        {"query": ["ok"]},
        {"query": "nul\x00byte"},
        {"query": "ok", "count": 0},
        {"query": "ok", "count": 26},
        {"query": "ok", "count": "many"},
        {"query": "ok", "year_from": 999},
        {"query": "ok", "year_to": 2101},
        {"query": "ok", "year_from": 2021, "year_to": 2020},
        {"query": "ok", "sort": "oldest"},
        {"query": "ok", "open_access": "perhaps"},
        {"query": "ok", "unknown": 1},
        {},
    ],
    ids=str,
)
def test_a_search_outside_the_bounds_is_refused_before_anything_counts(
    make_harness: Callable[..., Harness], body: dict[str, Any]
) -> None:
    """SCH-02, SCH-03: a 422 calls no index and uses no quota."""
    index = Index()
    h = make_harness({"scholar_searches_per_user_per_minute": 1}, scholar_index=index)
    a = h.login("user_a")
    refused = h.client.post(f"{PERSONAL}/search", json=body, headers=a)
    assert answer(refused) == (422, "VALIDATION_FAILED")
    assert index.calls == 0
    assert search(h, a).status_code == 200  # the one search of this minute was not used up


def test_a_query_of_exactly_400_characters_and_a_search_of_one_year_are_accepted(harness: Harness) -> None:
    """SCH-02: the bound counts the query after normalization, so padding spaces cost nothing."""
    a = harness.login("user_a")
    assert search(harness, a, query=" " * 50 + "x" * 400 + " " * 50).status_code == 200
    assert search(harness, a, year_from=2024, year_to=2024, count=25).status_code == 200
    assert search(harness, a, year_from=1000, year_to=2100, count=1).status_code == 200


def test_a_refused_request_repeats_neither_the_query_nor_the_doi(harness: Harness) -> None:
    """SCH-06: the error of a query that is too long, or of what is no DOI, carries none of it."""
    a = harness.login("user_a")
    refused = search(harness, a, query=f"{CANARY} " * 30)
    assert refused.status_code == 422
    assert CANARY not in refused.text
    refused = lookup(harness, a, doi=f"{CANARY} is no DOI")
    assert refused.status_code == 422
    assert CANARY not in refused.text
    assert "A DOI looks like 10.1234/abc" in refused.text  # what one looks like is said instead


# --- A DOI (SCH-02) -----------------------------------------------------------------------------------------------


def test_a_doi_is_taken_in_every_form_people_paste_and_asked_for_in_one(make_harness: Callable[..., Harness]) -> None:
    """SCH-02."""
    index = Index(found=work("w1", doi="10.5555/abc.123"))
    h = make_harness({"scholar_searches_per_user_per_minute": 600}, scholar_index=index)
    a = h.login("user_a")
    pasted = [
        "10.5555/abc.123",
        "10.5555/ABC.123",
        "doi:10.5555/abc.123",
        "DOI: 10.5555/abc.123",
        "https://doi.org/10.5555/ABC.123",
        "http://dx.doi.org/10.5555/abc.123",
        "https://doi.org/10.5555%2Fabc.123",
        "doi.org/10.5555/abc.123",
        "  10.5555/abc.123.  ",
        "10.5555/abc.123,",
    ]
    for form in pasted:
        found = lookup(h, a, doi=form)
        assert (found.status_code, found.json()["work"]["doi"]) == (200, "10.5555/abc.123"), form
    assert index.looked_up == ["10.5555/abc.123"] * len(pasted)


@pytest.mark.parametrize(
    ("pasted", "asked"),
    [
        ("https://doi.org/10.5555/a%252Fb", "10.5555/a%2fb"),
        ("10.5555/100%2541", "10.5555/100%41"),
        ("https://doi.org/10.5555/a%252e%252e/b", "10.5555/a%2e%2e/b"),
        ("10.5555/%252e%252e/x", "10.5555/%2e%2e/x"),
    ],
)
def test_the_escapes_of_a_doi_are_read_once(make_harness: Callable[..., Harness], pasted: str, asked: str) -> None:
    """SCH-02: a DOI that holds what reads as an escape is pasted as its address, where its percent sign is written as
    one. Read a second time it would be another work's DOI, or one that climbs out of the index's path."""
    index = Index(found=work("w1", doi=asked))
    h = make_harness(scholar_index=index)
    found = lookup(h, h.login("user_a"), doi=pasted)
    assert (found.status_code, found.json()["work"]["doi"]) == (200, asked)
    assert index.looked_up == [asked]


@pytest.mark.parametrize(
    "body",
    [
        {"doi": ""},
        {"doi": "   "},
        {"doi": "not a doi"},
        {"doi": "10.123/short"},
        {"doi": "11.5555/abc"},
        {"doi": "10.5555/"},
        {"doi": "10.5555/a b"},
        {"doi": "10.5555/.."},
        {"doi": "https://example.com/10.5555/abc"},
        {"doi": "10.5555/" + "x" * 300},
        {"doi": "x" * 4001},
        {"doi": 10.5555},
        {"doi": "10.5555/abc", "unknown": 1},
        {},
    ],
    ids=str,
)
def test_what_is_no_doi_is_refused_before_anything_counts(
    make_harness: Callable[..., Harness], body: dict[str, Any]
) -> None:
    """SCH-02, SCH-03: a 422 calls no index and uses no quota."""
    index = Index(found=work("w1"))
    h = make_harness({"scholar_searches_per_user_per_minute": 1}, scholar_index=index)
    a = h.login("user_a")
    refused = h.client.post(f"{PERSONAL}/lookup", json=body, headers=a)
    assert answer(refused) == (422, "VALIDATION_FAILED")
    assert index.calls == 0
    assert lookup(h, a).status_code == 200  # the one call of this minute was not used up


@BASES
def test_a_doi_that_no_work_has_is_answered_with_404_and_the_lookup_counts(
    make_harness: Callable[..., Harness], base: str
) -> None:
    """SCH-02, SCH-03: nobody registered it, which is no outage; the index was asked, so it counts as a search."""
    index = Index(found=None)
    h = make_harness({"scholar_searches_per_user_per_minute": 1}, scholar_index=index)
    a = member(h)
    missing = lookup(h, a, base, doi="10.5555/abc.123")
    assert answer(missing) == (404, "NOT_FOUND")
    assert missing.json()["detail"] == "The scholarly index has no work with this DOI."
    assert "abc.123" not in missing.text
    assert index.looked_up == ["10.5555/abc.123"]
    assert answer(lookup(h, a, base)) == (429, "RATE_LIMITED")


# --- Order before cost (SCH-03) -----------------------------------------------------------------------------------


def test_the_callers_minute_and_then_everyones_day_bound_searches_and_lookups_alike(
    make_harness: Callable[..., Harness],
) -> None:
    """SCH-03: a lookup counts as a search, and the caller's own limit is told apart from the day everyone shares."""
    index = Index(found=work("w1"))
    h = make_harness(
        {"scholar_searches_per_user_per_minute": 2, "scholar_searches_global_per_day": 3}, scholar_index=index
    )
    a, b = h.login("user_a"), h.login("user_b")
    responses = [search(h, a), lookup(h, a), search(h, a)]
    assert [r.status_code for r in responses] == [200, 200, 429]
    assert responses[2].json()["code"] == "RATE_LIMITED"
    assert 1 <= int(responses[2].headers["Retry-After"]) <= 60
    assert lookup(h, b).status_code == 200  # the day's count reaches 3
    exhausted = search(h, b)
    assert answer(exhausted) == (429, "BUDGET_EXCEEDED")
    assert int(exhausted.headers["Retry-After"]) > 60
    h.clock.advance(minutes=1)
    assert answer(lookup(h, a)) == (429, "BUDGET_EXCEEDED")  # the day outlasts the minute
    assert index.calls == 3  # nothing past a limit reached the index
    h.clock.advance(days=1)
    assert search(h, a).status_code == 200


def test_a_persons_day_is_their_own_and_comes_back_with_the_next_one(make_harness: Callable[..., Harness]) -> None:
    """SCH-03: one person cannot use up everyone's searches."""
    h = make_harness({"scholar_searches_per_user_per_day": 1})
    assert search(h, h.login("user_alice")).status_code == 200

    refused = lookup(h, h.login("user_alice"))

    assert answer(refused) == (429, "BUDGET_EXCEEDED")
    assert refused.json()["detail"] == "Your searches for scholarly works are used up for today. Try again later."
    assert int(refused.headers["retry-after"]) == 86_400 - int(h.clock.now().timestamp()) % 86_400  # until the day ends
    assert search(h, h.login("user_bob")).status_code == 200  # theirs is their own
    h.clock.advance(days=1)
    assert lookup(h, h.login("user_alice")).status_code == 200


def test_everyones_used_up_day_is_said_in_the_log_once_a_day(
    make_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture
) -> None:
    """SCH-03: whoever runs the app hears that nobody can search any more, and not once a request."""
    h = make_harness({"scholar_searches_global_per_day": 1})

    def lines() -> list[tuple[str, str]]:
        said = [r for r in caplog.records if r.getMessage() == "scholar_budget_exhausted"]
        return [(r.levelname, getattr(r, "scope", "")) for r in said]

    with caplog.at_level(logging.WARNING):
        assert search(h, h.login("user_alice")).status_code == 200
        assert lines() == []
        assert search(h, h.login("user_bob")).status_code == 429
        assert lookup(h, h.login("user_carol")).status_code == 429
        assert lines() == [("WARNING", "global")]

        h.clock.advance(days=1)
        assert lookup(h, h.login("user_alice")).status_code == 200
        assert search(h, h.login("user_bob")).status_code == 429
        assert lines() == [("WARNING", "global")] * 2


def test_the_limits_are_one_per_user_across_the_personal_and_organization_routes(
    make_harness: Callable[..., Harness],
) -> None:
    """SCH-03: an organization is no way around the caller's own limit, and neither is a lookup."""
    h = make_harness({"scholar_searches_per_user_per_minute": 1})
    alice = member(h)
    assert search(h, alice).status_code == 200
    for refused in (
        search(h, alice, ORGANIZATION),
        lookup(h, alice, ORGANIZATION),
        lookup(h, alice),
        search(h, alice),
    ):
        assert answer(refused) == (429, "RATE_LIMITED")


@CALLS
def test_a_call_with_no_free_place_is_refused_and_uses_no_quota(
    make_harness: Callable[..., Harness], call: Callable[..., httpx.Response]
) -> None:
    """SCH-03: the place among the calls in flight comes before the limits."""
    h = make_harness({"scholar_searches_per_user_per_minute": 1, "scholar_max_concurrent_searches": 1})
    headers = h.login("user_a")
    in_flight = h.container.scholar.service._in_flight
    assert in_flight.acquire(blocking=False)  # another call is in flight
    try:
        refused = call(h, headers)
        assert answer(refused) == (429, "RATE_LIMITED")
        assert refused.headers["Retry-After"] == "1"
    finally:
        in_flight.release()
    assert call(h, headers).status_code == 200


@BASES
@CALLS
@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (
            InvalidRequestError("The scholarly index refused the query. Try a shorter or simpler one."),
            400,
            "INVALID_REQUEST",
        ),
        (BudgetExceededError(3600), 429, "BUDGET_EXCEEDED"),
        (DependencyUnavailableError(), 503, "DEPENDENCY_UNAVAILABLE"),
        (ProviderRejectedError(), 503, "NOT_CONFIGURED"),
    ],
    ids=["refused request", "used-up plan", "outage", "refused key"],
)
def test_what_the_index_says_is_the_kernels_error_and_the_call_counts(
    make_harness: Callable[..., Harness],
    base: str,
    call: Callable[..., httpx.Response],
    error: DomainError,
    status: int,
    code: str,
) -> None:
    """SCH-03: a used-up plan is a budget error, not an outage, and a call the index refused counts."""
    h = make_harness({"scholar_searches_per_user_per_minute": 1}, scholar_index=Index(error=error))
    a = member(h)
    failed = call(h, a, base)
    assert answer(failed) == (status, code)
    assert failed.headers["content-type"].startswith("application/problem+json")
    assert answer(call(h, a, base)) == (429, "RATE_LIMITED")  # the failed call used the minute's one


def test_a_pack_that_is_switched_off_answers_503_and_leaves_the_rest_of_the_api_working(
    make_harness: Callable[..., Harness],
) -> None:
    """SCH-01, SCH-06, ENV-02: ``SCHOLAR_MODE=disabled`` calls nothing, and nothing else depends on it."""
    h = make_harness({"scholar_mode": "disabled"}, scholar_index=None)
    a = member(h)
    for base in (PERSONAL, ORGANIZATION):
        # Citations too, and before the works are looked at: the pack is off, whatever was sent.
        for refused in (
            search(h, a, base),
            lookup(h, a, base),
            cite(h, a, base, works=[WORK]),
            cite(h, a, base, works=[{"id": "\u200b"}]),
        ):
            assert answer(refused) == (503, "NOT_CONFIGURED")
    assert h.client.get("/api/v1/projects", headers=a).status_code == 200
    assert h.client.get("/api/v1/ready").status_code == 200


def test_an_index_that_is_down_does_not_fail_readiness(make_harness: Callable[..., Harness]) -> None:
    """SCH-06: an index that is down affects only what searches."""
    h = make_harness(scholar_index=Index(error=DependencyUnavailableError()))
    a = h.login("user_a")
    assert search(h, a).status_code == 503
    assert lookup(h, a).status_code == 503
    assert cite(h, a, works=[WORK]).status_code == 200  # citations ask no index
    assert h.client.get("/api/v1/ready").status_code == 200


# --- Works are data (SCH-04) --------------------------------------------------------------------------------------


def test_works_are_filtered_and_each_is_returned_once(make_harness: Callable[..., Harness]) -> None:
    """SCH-04: the filters an index may lack hold, the same work twice is one, and no more come back than asked."""
    index = Index(
        work("w1", doi="10.5555/a", year=2019),
        work("w2", doi="10.5555/a", year=2019),  # the same DOI
        work("w1", year=2019),  # the same id
        work("w3", year=2021, open_access_url="https://example.org/w3.pdf"),
        work("w4"),  # no year is known
        work("w5", year=2024, open_access_url="ftp://example.org/w5.pdf"),  # no address a page may link
    )
    h = make_harness(scholar_index=index)
    a = h.login("user_a")

    def found(**body: Any) -> list[str]:
        return [w["id"] for w in search(h, a, **body).json()["results"]]

    assert found() == ["w1", "w3", "w4", "w5"]
    assert found(year_from=2020) == ["w3", "w5"]
    assert found(year_to=2019) == ["w1"]
    assert found(year_from=2019, year_to=2021) == ["w1", "w3"]
    assert found(open_access=True) == ["w3"]
    assert found(count=2) == ["w1", "w3"]


def test_what_an_index_wrote_reaches_the_caller_as_plain_text_and_as_addresses_a_page_may_link(
    make_harness: Callable[..., Harness],
) -> None:
    """SCH-04: the markup of a title and an abstract is gone, and an address that is no http(s) one is not kept."""
    hostile = Work.from_index(
        id="w1",
        title="<i>Danio</i> <script>alert(1)</script>rerio &amp; friends",
        abstract="<jats:p>First.</jats:p><jats:p>Second.</jats:p>",
        venue="<b>Journal</b>",
        url="javascript:alert(1)",
        open_access_url="https://user:secret@example.org/paper.pdf",
    )
    assert hostile is not None
    h = make_harness(scholar_index=Index(hostile))
    [returned] = search(h, h.login("user_a")).json()["results"]
    assert (returned["title"], returned["abstract"], returned["venue"]) == (
        "Danio rerio & friends",
        "First. Second.",
        "Journal",
    )
    assert (returned["url"], returned["open_access_url"]) == (None, None)


# --- Citations (SCH-02, SCH-05) -----------------------------------------------------------------------------------


def test_citations_call_no_index_and_use_none_of_the_searches(make_harness: Callable[..., Harness]) -> None:
    """SCH-03: writing a citation costs no one anything."""
    index = Index(work("w1"))
    h = make_harness({"scholar_searches_per_user_per_minute": 1}, scholar_index=index)
    a = h.login("user_a")
    for _ in range(3):
        assert cite(h, a, works=[WORK]).status_code == 200
    assert index.calls == 0
    assert search(h, a).status_code == 200  # the one search of this minute is still there
    assert answer(search(h, a)) == (429, "RATE_LIMITED")
    assert cite(h, a, works=[WORK]).status_code == 200  # and searches that are used up stop no citation
    assert index.calls == 1


@BASES
def test_citations_are_counted_among_the_callers_writes_and_a_search_is_not(
    make_harness: Callable[..., Harness], base: str
) -> None:
    """SEC-09: citations have no limit of their own, so they share the one of every write."""
    h = make_harness({"writes_per_user_per_minute": 1})
    a = member(h)
    assert cite(h, a, base, works=[WORK]).status_code == 200
    refused = cite(h, a, base, works=[WORK])
    assert answer(refused) == (429, "RATE_LIMITED")
    assert int(refused.headers["Retry-After"]) >= 1
    assert search(h, a, base).status_code == 200  # a search has limits of its own
    assert lookup(h, a, base).status_code == 200


AUTHOR = {"name": "Ada Quillfeather"}


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({"works": [], "style": "apa"}, id="no works"),
        pytest.param({"works": [WORK] * 51, "style": "apa"}, id="51 works"),
        pytest.param({"works": WORK, "style": "apa"}, id="a work that is not in a list"),
        pytest.param({"works": ["w1"], "style": "apa"}, id="a work that is a text"),
        pytest.param({"works": [WORK]}, id="no style"),
        pytest.param({"style": "apa"}, id="nothing to cite"),
        pytest.param({"works": [WORK], "style": "mla"}, id="a style that is none of the four"),
        pytest.param({"works": [WORK], "style": "APA"}, id="a style in capitals"),
        pytest.param({"works": [WORK], "style": "apa", "unknown": 1}, id="an unknown field"),
        pytest.param({"works": [{}], "style": "apa"}, id="a work without an id"),
        pytest.param({"works": [{"id": ""}], "style": "apa"}, id="an empty id"),
        pytest.param({"works": [{"id": "   "}], "style": "apa"}, id="an id of spaces"),
        pytest.param({"works": [{"id": "x" * 201}], "style": "apa"}, id="an id of 201 characters"),
        pytest.param({"works": [{**WORK, "full_text": "x"}], "style": "apa"}, id="a field no work has"),
        pytest.param({"works": [{**WORK, "title": "x" * 501}], "style": "apa"}, id="a title of 501 characters"),
        pytest.param({"works": [{**WORK, "abstract": "x" * 3001}], "style": "apa"}, id="an abstract of 3001"),
        pytest.param({"works": [{**WORK, "doi": "10.5555/" + "x" * 300}], "style": "apa"}, id="a DOI of 308"),
        pytest.param(
            {"works": [{**WORK, "url": "https://example.org/" + "x" * 2048}], "style": "apa"}, id="an address"
        ),
        pytest.param({"works": [{**WORK, "year": 999}], "style": "apa"}, id="the year 999"),
        pytest.param({"works": [{**WORK, "year": "last year"}], "style": "apa"}, id="a year in words"),
        pytest.param({"works": [{**WORK, "published": "2021-03-15T10:00"}], "style": "apa"}, id="a date with a time"),
        pytest.param({"works": [{**WORK, "type": "poem"}], "style": "apa"}, id="a kind that is none of the seven"),
        pytest.param({"works": [{**WORK, "cited_by": -1}], "style": "apa"}, id="a negative count"),
        pytest.param({"works": [{**WORK, "authors_left_out": -1}], "style": "apa"}, id="fewer authors than none"),
        pytest.param({"works": [{**WORK, "retracted": "perhaps"}], "style": "apa"}, id="a flag that is no flag"),
        pytest.param({"works": [{**WORK, "authors": [AUTHOR] * 51}], "style": "apa"}, id="51 authors"),
        pytest.param({"works": [{**WORK, "authors": AUTHOR}], "style": "apa"}, id="an author that is not in a list"),
        pytest.param({"works": [{**WORK, "authors": [{"name": "x" * 201}]}], "style": "apa"}, id="a name of 201"),
        pytest.param(
            {"works": [{**WORK, "authors": [{**AUTHOR, "email": "ada@example.com"}]}], "style": "apa"},
            id="a field no author has",
        ),
        pytest.param({"works": [{**WORK, "last_author": {"suffix": "x" * 31}}], "style": "apa"}, id="a suffix of 31"),
        pytest.param({"works": [{**WORK, "title": "nul\x00byte"}], "style": "apa"}, id="a NUL character"),
        pytest.param({}, id="an empty body"),
    ],
)
def test_citations_outside_the_bounds_are_refused(harness: Harness, body: dict[str, Any]) -> None:
    """SCH-02: 1 to 50 works, each of the shape a search returns, in one of the four styles."""
    refused = harness.client.post(f"{PERSONAL}/citations", json=body, headers=harness.login("user_a"))
    assert answer(refused) == (422, "VALIDATION_FAILED")


def test_an_organizations_routes_have_the_same_bounds_and_what_they_refuse_counts_nowhere(
    make_harness: Callable[..., Harness],
) -> None:
    """SCH-02, SCH-03: under an organization a request is read as on the personal routes."""
    index = Index(found=work("w1"))
    h = make_harness({"scholar_searches_per_user_per_minute": 1}, scholar_index=index)
    alice = member(h)
    for operation, body in (
        ("search", {"query": "ok", "count": 26}),
        ("lookup", {"doi": "not a doi"}),
        ("citations", {"works": [WORK] * 51, "style": "apa"}),
    ):
        refused = h.client.post(f"{ORGANIZATION}/{operation}", json=body, headers=alice)
        assert answer(refused) == (422, "VALIDATION_FAILED"), operation
    assert index.calls == 0
    assert search(h, alice, ORGANIZATION).status_code == 200  # the one search of this minute was not used up


def test_fifty_works_with_fifty_authors_each_are_cited(harness: Harness) -> None:
    """SCH-02: the bounds themselves are inside."""
    authors = [{"family": f"Family{n}", "given": "Given"} for n in range(50)]
    works = [{"id": f"w{n}", "title": f"Title {n}", "year": 2000 + n, "authors": authors} for n in range(50)]
    response = cite(harness, harness.login("user_a"), works=works, style="bibtex")
    assert response.status_code == 200
    keys = [line for line in response.json()["text"].splitlines() if line.startswith("@")]
    assert len(keys) == len(set(keys)) == 50  # SCH-05: a key names one entry


@BASES
def test_a_work_that_is_none_is_the_callers_mistake_and_is_named_by_its_number(
    make_harness: Callable[..., Harness], base: str
) -> None:
    """SCH-02: an id of which nothing is left once it is cleaned names no work. A 400, and the number says which."""
    h = make_harness()
    a = member(h)
    refused = cite(h, a, base, works=[WORK, {"id": "\u200b\u2060", "title": CANARY}])
    assert answer(refused) == (400, "INVALID_REQUEST")
    assert refused.json()["detail"] == CANNOT_BE_CITED.format(2)
    assert CANARY not in refused.text


@pytest.mark.parametrize("maker", [Work, Author], ids=["the work", "one of its authors"])
@pytest.mark.parametrize(
    ("error", "part"),
    [
        (WorkPartError("title", "A title is one line of text."), "title"),
        (ValueError(f"cannot hold {CANARY}"), "unknown"),
    ],
    ids=["a part that is not what a work holds", "a refusal that names no part"],
)
def test_a_work_whose_making_raises_is_the_callers_mistake_and_never_a_server_error(
    make_harness: Callable[..., Harness],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    maker: type,
    error: ValueError,
    part: str,
) -> None:
    """The review of 49df13c5, ruling 2 (defence in depth): the rule that checks a work and the cleaning before it
    are two pieces of code. Should they ever disagree about what a caller sent, it is an ``InvalidRequestError``,
    said by the work's number and logged by the part's name: never a 500, and never the text."""

    def refusing(**parts: Any) -> None:
        raise error

    monkeypatch.setattr(maker, "from_caller", staticmethod(refusing))
    h = make_harness()
    a = h.login("user_a")
    sent = {"id": "w1", "title": CANARY, "authors": [{"name": CANARY}]}
    with caplog.at_level(logging.DEBUG):
        refused = cite(h, a, works=[WORK, sent] if maker is Author else [sent])
    assert answer(refused) == (400, "INVALID_REQUEST")
    assert refused.json()["detail"] == CANNOT_BE_CITED.format(2 if maker is Author else 1)
    assert CANARY not in refused.text
    said = [record for record in caplog.records if record.getMessage() == "scholar_cited_work_refused"]
    assert [(record.levelname, getattr(record, "part", None)) for record in said] == [("WARNING", part)]
    assert [line for line in logged(caplog) if CANARY in line] == []
    assert [record for record in caplog.records if record.levelno >= logging.ERROR] == []


def test_citations_longer_than_one_answer_may_be_are_refused(harness: Harness) -> None:
    """SCH-05: an escape is many times its character, so what fits a request may not fit an answer. A 400 that says
    what to do, not a megabyte nobody asked for."""
    authors = [{"family": "^" * 200, "given": "A"} for _ in range(50)]
    works = [{"id": f"w{n}", "title": "T", "authors": authors} for n in range(6)]
    refused = cite(harness, harness.login("user_a"), works=works, style="bibtex")
    assert answer(refused) == (400, "INVALID_REQUEST")
    assert refused.json()["detail"] == "These works are too long to cite at once: cite fewer of them."
    assert cite(harness, harness.login("user_a"), works=works[:1], style="bibtex").status_code == 200


# --- Privacy, other modules and readiness (SCH-06) ----------------------------------------------------------------


@pytest.mark.parametrize(
    "error",
    [None, InvalidRequestError("The scholarly index refused the query."), DependencyUnavailableError()],
    ids=["an answer", "a refusal", "an outage"],
)
def test_what_a_person_searches_for_looks_up_and_cites_reaches_no_log_line(
    make_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture, error: DomainError | None
) -> None:
    """SCH-06: the query, the DOI and the works are in no log line, whatever the index answers; and an error repeats
    none of them."""
    h = make_harness(scholar_index=Index(work("w1"), found=work("w1"), error=error))
    a = h.login("user_a")
    with caplog.at_level(logging.DEBUG):
        responses = [
            search(h, a, query=f"{CANARY} in the wild"),
            search(h, a, query=f"{CANARY} " * 100),  # refused: too long
            lookup(h, a, doi=f"10.5555/{CANARY}"),
            lookup(h, a, doi=f"{CANARY} is no DOI"),  # refused: no DOI
            cite(h, a, works=[{"id": "w1", "title": CANARY, "authors": [{"name": CANARY}]}]),
            cite(h, a, works=[{"id": "\u200b", "title": CANARY}]),  # refused: no work
        ]
    assert caplog.records  # something was logged, so the capture works
    assert [line for line in logged(caplog) if CANARY in line] == []
    for response in responses:
        if response.status_code >= 400:
            assert CANARY not in response.text


def test_another_module_searches_through_the_service_under_the_same_limits(
    make_harness: Callable[..., Harness],
) -> None:
    """SCH-06: what ``api.py`` offers is the service the routes use, with the permission and the limits of a route."""
    h = make_harness({"scholar_searches_per_user_per_minute": 2})
    service = h.container.scholar.service
    assert isinstance(service, ScholarService)
    ctx = h.context("user_a")
    works = service.search(ctx, WorkSearch(query="sleep"))
    assert [found.id for found in works] == ["mock-1", "mock-2", "mock-3"]
    assert works[0].title == "your search: an overview"  # the mock repeats a query only to a page (the route)
    assert service.lookup(ctx, "https://doi.org/10.5555/MOCK.overview") == works[0]
    assert len(service.citations(ctx, works, CitationStyle.APA).splitlines()) == 3
    assert answer(search(h, h.login("user_a"))) == (429, "RATE_LIMITED")  # the two calls above were the minute's


# --- The check an operator runs (SCH-01, SCH-06) ------------------------------------------------------------------


def test_the_diagnostics_check_looks_one_fixed_doi_up_and_says_what_it_costs(
    make_harness: Callable[..., Harness],
) -> None:
    """SCH-06: the check runs only when an operator asks, in sandbox, and counts against the limits as a search."""
    index = Index(found=work("w1", doi=PROBE_DOI))
    h = make_harness(
        {**OPERATORS, "scholar_mode": "sandbox", "scholar_searches_per_user_per_minute": 1}, scholar_index=index
    )
    ops = h.login("user_ops")
    assert index.calls == 0  # nothing is asked before an operator asks
    result = h.client.post(CHECK, headers=ops).json()
    assert result["outcome"] == "passed"
    assert result["summary"] == (
        f"The scholarly index answered a lookup of the DOI {PROBE_DOI}. The check counts against the limits as one "
        "search, and against the index's allowance."
    )
    assert (index.looked_up, index.searched) == ([PROBE_DOI], [])
    assert answer(search(h, ops)) == (429, "RATE_LIMITED")  # the check was the operator's one search of the minute


def test_the_diagnostics_check_of_the_mock_is_skipped_and_asks_nothing(make_harness: Callable[..., Harness]) -> None:
    """SCH-06, ENV-02: the mock calls nothing."""
    index = Index(found=work("w1"))
    h = make_harness(OPERATORS, scholar_index=index)
    result = h.client.post(CHECK, headers=h.login("user_ops")).json()
    assert result["outcome"] == "skipped"
    assert index.calls == 0


def test_an_index_without_the_checks_doi_fails_the_diagnostics_check(make_harness: Callable[..., Harness]) -> None:
    """SCH-01: an address that moved answers "no such work" to everything, which is not a pass."""
    h = make_harness({**OPERATORS, "scholar_mode": "sandbox"}, scholar_index=Index(found=None))
    result = h.client.post(CHECK, headers=h.login("user_ops")).json()
    assert (result["outcome"], result["error_code"]) == ("failed", "not_found")
    assert PROBE_DOI in result["summary"]
    assert "counts against the limits as one search" in result["summary"]


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (ProviderRejectedError(), "not_configured"),
        (DependencyUnavailableError(), "dependency_unavailable"),
        (BudgetExceededError(3600), "budget_exceeded"),
    ],
    ids=["refused key", "outage", "used-up plan"],
)
def test_what_the_index_refuses_fails_the_diagnostics_check_with_its_code(
    make_harness: Callable[..., Harness], error: DomainError, code: str
) -> None:
    """SCH-06."""
    h = make_harness({**OPERATORS, "scholar_mode": "sandbox"}, scholar_index=Index(error=error))
    result = h.client.post(CHECK, headers=h.login("user_ops")).json()
    assert (result["outcome"], result["error_code"]) == ("failed", code)
