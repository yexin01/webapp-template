"""The order before cost, for every caller (SCH-03): permission, a place, the user's limit, the day's budget, then the
index. The routes, the tool and other modules all go through this service, and a lookup counts as a search."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable

import pytest

from app.kernel.authorization import Permission
from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    ForbiddenError,
    InvalidRequestError,
    NotConfiguredError,
    RateLimitedError,
)
from app.kernel.tenancy import ContextKind, Role, TenantContext
from app.modules.scholar import service as scholar_service
from app.modules.scholar.domain import NOT_A_DOI, SCHOLAR_RUN, CitationStyle, Work, WorkSearch
from app.modules.scholar.service import ScholarService

USER = uuid.uuid4()
QUERY = "CANARYQUERY rare diseases of a neighbour"
DOI = "10.5555/abc.1"
CALLS = ("search", "lookup")


def context() -> TenantContext:
    return TenantContext(user_id=USER, external_user_id="user_a", kind=ContextKind.PERSONAL)


def work(number: int, **fields: object) -> Work:
    made = Work.from_index(id=f"w{number}", title=f"t{number}", **fields)  # type: ignore[arg-type]
    assert made is not None
    return made


class Limiter:
    """Counts hits, and refuses a bucket whose limit is used up."""

    def __init__(self, used_up: str = "") -> None:
        self.hits: list[tuple[str, int, int]] = []
        self.used_up = used_up

    def hit(self, bucket: str, limit: int, window_seconds: int) -> None:
        self.hits.append((bucket, limit, window_seconds))
        if self.used_up and bucket.startswith(self.used_up):
            raise RateLimitedError(retry_after_seconds=42)


class Index:
    name = "fake"

    def __init__(
        self,
        failure: Exception | None = None,
        during: Callable[[], None] = lambda: None,
        at_once: int | None = None,
        works: tuple[Work, ...] | None = None,
    ) -> None:
        self.searches: list[WorkSearch] = []
        self.lookups: list[str] = []
        self.failure = failure
        self.during = during
        self.max_concurrent = at_once
        self.works = works if works is not None else (work(1), work(2), work(3))

    def search(self, search: WorkSearch) -> tuple[Work, ...]:
        self.searches.append(search)
        self.during()
        if self.failure:
            raise self.failure
        return self.works

    def lookup(self, doi: str) -> Work | None:
        self.lookups.append(doi)
        self.during()
        if self.failure:
            raise self.failure
        return None if doi == "10.5555/missing" else work(9, doi=doi)

    @property
    def calls(self) -> int:
        return len(self.searches) + len(self.lookups)


def service(index: Index | None, limiter: Limiter | None = None, places: int = 2) -> ScholarService:
    return ScholarService(
        index,
        limiter or Limiter(),  # type: ignore[arg-type]
        searches_per_user_per_minute=3,
        searches_per_user_per_day=4,
        searches_global_per_day=5,
        max_concurrent_searches=places,
    )


def run(searching: ScholarService, call: str) -> object:
    if call == "search":
        return searching.search(context(), WorkSearch(query="x"))
    if call == "lookup":
        return searching.lookup(context(), DOI)
    return searching.citations(context(), [work(1)], CitationStyle.APA)


THE_BUCKETS = [(f"scholar:user:{USER}", 3, 60), (f"scholar:user-day:{USER}", 4, 86_400), ("scholar:global", 5, 86_400)]


def test_the_users_limit_and_the_days_budget_come_before_the_index() -> None:
    """SCH-03."""
    limiter = Limiter()
    found = service(Index(), limiter).search(context(), WorkSearch(query="x", count=2))
    assert [w.id for w in found] == ["w1", "w2"]
    assert limiter.hits == THE_BUCKETS


def test_a_lookup_counts_as_a_search() -> None:
    """SCH-03: against the same minute, the same day and everyone's same day."""
    limiter, index = Limiter(), Index()
    found = service(index, limiter).lookup(context(), DOI)
    assert found is not None
    assert (found.doi, index.lookups) == (DOI, [DOI])
    assert limiter.hits == THE_BUCKETS


@pytest.mark.parametrize(
    ("used_up", "error"),
    [
        ("scholar:user", RateLimitedError),
        ("scholar:user-day", BudgetExceededError),
        ("scholar:global", BudgetExceededError),
    ],
)
@pytest.mark.parametrize("call", CALLS)
def test_past_a_limit_nothing_is_called(call: str, used_up: str, error: type[RateLimitedError]) -> None:
    """SCH-03: past the minute it is RATE_LIMITED; past a day, their own or everyone's, BUDGET_EXCEEDED."""
    index = Index()
    with pytest.raises(error) as raised:
        run(service(index, Limiter(used_up)), call)
    assert type(raised.value) is error
    assert (raised.value.retry_after_seconds, index.calls) == (42, 0)


def test_a_user_past_their_limit_spends_none_of_the_days() -> None:
    """SCH-03."""
    limiter = Limiter("scholar:user")
    with pytest.raises(RateLimitedError):
        service(Index(), limiter).search(context(), WorkSearch(query="x"))
    assert [bucket.split(":")[1] for bucket, *_ in limiter.hits] == ["user"]


def test_a_user_past_their_day_spends_none_of_everyones_and_is_told_whose_day_it_is() -> None:
    """SCH-03."""
    limiter = Limiter("scholar:user-day")
    with pytest.raises(BudgetExceededError) as raised:
        service(Index(), limiter).lookup(context(), DOI)
    assert [bucket.split(":")[1] for bucket, *_ in limiter.hits] == ["user", "user-day"]
    assert str(raised.value) == "Your searches for scholarly works are used up for today. Try again later."


class OnceADay(Limiter):
    """Everyone's day is used up, and what is said once a day was not said yet."""

    def hit(self, bucket: str, limit: int, window_seconds: int) -> None:
        self.hits.append((bucket, limit, window_seconds))
        if bucket == "scholar:global" or (bucket == "scholar:exhausted" and self.used_up == "said"):
            raise RateLimitedError(retry_after_seconds=42)
        if bucket == "scholar:exhausted":
            self.used_up = "said"


def test_a_used_up_day_is_said_once_however_many_it_refuses(caplog: pytest.LogCaptureFixture) -> None:
    """SCH-03: one warning a day for the operator, with nothing of what was searched."""
    caplog.set_level(logging.DEBUG)
    limiter = OnceADay()
    searching = service(Index(), limiter)
    for call in ("search", "lookup", "search"):
        with pytest.raises(BudgetExceededError) as raised:
            run(searching, call)
        assert str(raised.value) == "The usage budget for this feature is used up. Try again later."
    said = [record for record in caplog.records if record.getMessage() == "scholar_budget_exhausted"]
    assert len(said) == 1
    assert (vars(said[0])["scope"], vars(said[0])["retry_after_seconds"]) == ("global", 42)
    assert ("scholar:exhausted", 1, 86_400) in limiter.hits


@pytest.mark.parametrize("call", CALLS)
@pytest.mark.parametrize("other", CALLS)
def test_a_call_in_flight_takes_a_place_and_a_taken_place_uses_no_quota(call: str, other: str) -> None:
    """SCH-03: at most SCHOLAR_MAX_CONCURRENT_SEARCHES calls at once, searches and lookups together."""
    limiter = Limiter()
    refused: list[RateLimitedError] = []
    searching = service(Index(during=lambda: again()), limiter, places=1)

    def again() -> None:
        with pytest.raises(RateLimitedError) as raised:
            run(searching, other)
        refused.append(raised.value)

    assert run(searching, call)
    assert [r.retry_after_seconds for r in refused] == [1]
    assert type(refused[0]) is RateLimitedError  # a short wait ends it: not a budget
    assert len(limiter.hits) == 3  # the first call's own


@pytest.mark.parametrize(
    ("setting", "index_takes", "places"),
    [(4, None, 4), (4, 1, 1), (4, 3, 3), (2, 3, 2), (1, None, 1), (4, 0, 1)],
)
def test_no_more_calls_are_in_flight_than_the_index_takes_from_one_caller(
    setting: int, index_takes: int | None, places: int
) -> None:
    """SCH-03: Crossref takes one call at a time from a caller it does not know. The smaller of the two bounds
    holds, and never none."""
    depth = 0
    deepest = 0
    refused = 0

    def nested() -> None:
        nonlocal depth, deepest, refused
        depth += 1
        deepest = max(deepest, depth)
        try:
            if depth <= 5:
                searching.search(context(), WorkSearch(query="x"))
        except RateLimitedError:
            refused += 1
        finally:
            depth -= 1

    searching = service(Index(during=nested, at_once=index_takes), places=setting)
    searching.search(context(), WorkSearch(query="x"))
    assert (deepest, refused) == (places, 1)


@pytest.mark.parametrize(
    "failure", [DependencyUnavailableError(), InvalidRequestError(), BudgetExceededError(1), RuntimeError("boom")]
)
@pytest.mark.parametrize("call", CALLS)
def test_a_call_the_index_refused_counted_and_gives_its_place_back(call: str, failure: Exception) -> None:
    """SCH-03: a refused call still counts, and the next one finds a place."""
    limiter = Limiter()
    index = Index(failure=failure)
    searching = service(index, limiter, places=1)
    for _ in range(2):
        with pytest.raises(type(failure)):
            run(searching, call)
    assert (index.calls, len(limiter.hits)) == (2, 6)


@pytest.mark.parametrize("call", [*CALLS, "citations"])
def test_the_permission_comes_first(call: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """SCH-02: each of the three needs scholar:run, checked before anything is counted or called."""

    def refuse(_ctx: TenantContext, permission: Permission) -> None:
        assert permission is SCHOLAR_RUN
        raise ForbiddenError()

    monkeypatch.setattr(scholar_service, "authorize", refuse)
    limiter, index = Limiter(), Index()
    with pytest.raises(ForbiddenError):
        run(service(index, limiter), call)
    with pytest.raises(ForbiddenError):  # before the pack is found to be off, and before a DOI is found to be none
        service(None, limiter).lookup(context(), "not a doi")
    assert (limiter.hits, index.calls) == ([], 0)


def test_everyone_signed_in_may_search() -> None:
    """SCH-02: in the personal context and in every organization role."""
    assert (SCHOLAR_RUN.name, SCHOLAR_RUN.personal, SCHOLAR_RUN.org_roles) == ("scholar:run", True, frozenset(Role))


@pytest.mark.parametrize("call", [*CALLS, "citations"])
def test_a_disabled_pack_calls_nothing_and_counts_nothing(call: str) -> None:
    """SCH-01: SCHOLAR_MODE=disabled answers 503 and uses no quota, for citations too: the pack is off."""
    limiter = Limiter()
    disabled = service(None, limiter)
    with pytest.raises(NotConfiguredError):
        run(disabled, call)
    assert (limiter.hits, disabled.provider) == ([], "")


def test_the_provider_is_named() -> None:
    assert service(Index()).provider == "fake"


# -- A lookup (SCH-02) ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "pasted",
    [
        "10.5555/ABC.1",
        "doi:10.5555/abc.1",
        "DOI: 10.5555/Abc.1",
        "https://doi.org/10.5555/abc.1",
        "http://dx.doi.org/10.5555/ABC.1",
        "  10.5555/abc.1.  ",
        "https://doi.org/10.5555/abc.1)",
        "10.5555%2Fabc.1",
    ],
)
def test_a_doi_is_looked_up_in_its_one_form_however_it_was_pasted(pasted: str) -> None:
    """SCH-02: the index is asked for one spelling of a DOI."""
    index = Index()
    service(index).lookup(context(), pasted)
    assert index.lookups == [DOI]


@pytest.mark.parametrize(
    "text", ["", "not a doi", "10.5555", "11.5555/abc", "10.5555/a b", "x" * 5_000, "10.5555/../x"]
)
def test_what_is_no_doi_costs_nothing(text: str) -> None:
    """SCH-02, SCH-03: refused before a place is taken, before anything is counted, and before the index is called."""
    limiter, index = Limiter(), Index()
    with pytest.raises(InvalidRequestError) as raised:
        service(index, limiter, places=1).lookup(context(), text)
    assert str(raised.value) == NOT_A_DOI  # one message, which repeats nothing of what was sent
    assert (limiter.hits, index.calls) == ([], 0)
    assert service(index, limiter, places=1).lookup(context(), DOI) is not None  # and it kept no place


def test_a_doi_that_nobody_registered_is_no_work_and_was_counted() -> None:
    """SCH-03: the index was asked."""
    limiter, index = Limiter(), Index()
    assert service(index, limiter).lookup(context(), "10.5555/missing") is None
    assert (index.lookups, len(limiter.hits)) == (["10.5555/missing"], 3)


# -- What a search returns (SCH-02, SCH-04) ------------------------------------------------------------------------


def test_what_the_index_found_is_filtered_for_every_caller() -> None:
    """SCH-02, SCH-04: the years, the free copies, each work once and no more than asked for, whatever the index
    did with the filters it was sent."""
    works = (
        work(1, year=2018),
        work(2, year=2020, doi="10.5555/SAME"),
        work(3, year=2021, doi="10.5555/same", open_access_url="https://example.org/3.pdf"),
        work(4, year=2022, open_access_url="https://example.org/4.pdf"),
        work(4, year=2022, open_access_url="https://example.org/4.pdf"),
        work(5),
        work(6, year=2023),
        work(7, year=2023),
    )
    searching = service(Index(works=works))
    recent = searching.search(context(), WorkSearch(query="x", year_from=2020, count=3))
    assert [w.id for w in recent] == ["w2", "w4", "w6"]
    free = searching.search(context(), WorkSearch(query="x", open_access=True))
    assert [w.id for w in free] == ["w3", "w4"]


def test_the_index_is_given_the_search_as_it_was_asked() -> None:
    """SCH-02."""
    index = Index()
    search = WorkSearch(query="red kites", count=7, year_from=2019, open_access=True)
    service(index).search(context(), search)
    assert index.searches == [search]


# -- Citations (SCH-03, SCH-05) ------------------------------------------------------------------------------------


def test_citations_call_no_index_and_count_nothing() -> None:
    """SCH-03: writing a citation costs no one anything."""
    limiter, index = Limiter(), Index()
    text = service(index, limiter).citations(context(), [work(1, year=2021), work(2)], CitationStyle.APA)
    assert text == "t1. (2021).\nt2. (n.d.)."
    assert (limiter.hits, index.calls) == ([], 0)


def test_citations_need_no_place_among_the_calls_in_flight() -> None:
    """SCH-03: every place taken by searches, a citation is still written."""
    written: list[str] = []
    searching = service(Index(during=lambda: written.append(cite())), places=1)

    def cite() -> str:
        return searching.citations(context(), [work(1)], CitationStyle.BIBTEX)

    searching.search(context(), WorkSearch(query="x"))
    assert len(written) == 1
    assert written[0].startswith("@")


@pytest.mark.parametrize("count", [0, 51])
def test_citations_are_of_one_to_fifty_works(count: int) -> None:
    """SCH-02."""
    with pytest.raises(InvalidRequestError):
        service(Index()).citations(context(), [work(n) for n in range(count)], CitationStyle.RIS)


@pytest.mark.parametrize("style", list(CitationStyle))
def test_every_style_is_written(style: CitationStyle) -> None:
    """SCH-05."""
    assert service(Index()).citations(context(), [work(1, year=2021)], style)


# -- Privacy (SCH-06) ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("used_up", ["", "scholar:user", "scholar:user-day", "scholar:global"])
def test_the_service_writes_down_nothing_of_what_was_asked(used_up: str, caplog: pytest.LogCaptureFixture) -> None:
    """SCH-06: neither the query nor the DOI is in a log line or an error of the service's own."""
    caplog.set_level(logging.DEBUG)
    searching = service(Index(), Limiter(used_up))
    shown = ""
    for call in (
        lambda: searching.search(context(), WorkSearch(query=QUERY)),
        lambda: searching.lookup(context(), "10.5555/canarydoi.123"),
        lambda: searching.lookup(context(), f"not a doi {QUERY}"),
    ):
        try:
            call()
        except (RateLimitedError, InvalidRequestError) as exc:
            shown += f"{exc} {exc!r} {vars(exc)}"
    written = shown + "".join(f"{record.getMessage()} {vars(record)}" for record in caplog.records)
    for secret in ("CANARY", "rare", "neighbour", "canarydoi"):
        assert secret not in written
