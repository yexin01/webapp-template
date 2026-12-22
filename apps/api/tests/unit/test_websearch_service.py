"""The order before cost, for every caller (WEB-03): permission, a place, the user's limit, the day's budget, then
the provider. The route, the tool and other modules all go through this service."""

from __future__ import annotations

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
from app.modules.websearch import service as websearch_service
from app.modules.websearch.domain import WEB_SEARCH_RUN, SearchResult, WebSearch
from app.modules.websearch.service import WebSearchService

USER = uuid.uuid4()


def context() -> TenantContext:
    return TenantContext(user_id=USER, external_user_id="user_a", kind=ContextKind.PERSONAL)


class Limiter:
    """Counts hits, and refuses a bucket whose limit is used up."""

    def __init__(self, used_up: str = "") -> None:
        self.hits: list[tuple[str, int, int]] = []
        self.used_up = used_up

    def hit(self, bucket: str, limit: int, window_seconds: int) -> None:
        self.hits.append((bucket, limit, window_seconds))
        if self.used_up and bucket.startswith(self.used_up):
            raise RateLimitedError(retry_after_seconds=42)


class Engine:
    name = "fake"

    def __init__(self, failure: Exception | None = None, during: Callable[[], None] = lambda: None) -> None:
        self.searches: list[WebSearch] = []
        self.failure = failure
        self.during = during

    def search(self, search: WebSearch) -> tuple[SearchResult, ...]:
        self.searches.append(search)
        self.during()
        if self.failure:
            raise self.failure
        made = SearchResult.from_provider
        found = (made(url=f"https://a.test/{n}", title=f"t{n}", snippet="", published=None) for n in (1, 2, 3))
        return tuple(r for r in found if r is not None)


def service(engine: Engine | None, limiter: Limiter | None = None, places: int = 2) -> WebSearchService:
    return WebSearchService(
        engine,
        limiter or Limiter(),  # type: ignore[arg-type]
        searches_per_user_per_minute=3,
        searches_per_user_per_day=4,
        searches_global_per_day=5,
        max_concurrent_searches=places,
    )


def test_the_users_limit_and_the_days_budget_come_before_the_provider() -> None:
    """WEB-03."""
    limiter = Limiter()
    found = service(Engine(), limiter).search(context(), WebSearch(query="x", count=2))
    assert [r.url for r in found] == ["https://a.test/1", "https://a.test/2"]
    assert limiter.hits == [
        (f"websearch:user:{USER}", 3, 60),
        (f"websearch:user-day:{USER}", 4, 86_400),
        ("websearch:global", 5, 86_400),
    ]


@pytest.mark.parametrize(
    ("used_up", "error"),
    [
        ("websearch:user", RateLimitedError),
        ("websearch:user-day", BudgetExceededError),
        ("websearch:global", BudgetExceededError),
    ],
)
def test_past_a_limit_nothing_is_called(used_up: str, error: type[RateLimitedError]) -> None:
    """WEB-03: past the minute it is RATE_LIMITED; past a day, their own or everyone's, BUDGET_EXCEEDED."""
    engine = Engine()
    with pytest.raises(error) as raised:
        service(engine, Limiter(used_up)).search(context(), WebSearch(query="x"))
    assert type(raised.value) is error
    assert (raised.value.retry_after_seconds, engine.searches) == (42, [])


def test_a_user_past_their_limit_spends_none_of_the_days() -> None:
    """WEB-03."""
    limiter = Limiter("websearch:user")
    with pytest.raises(RateLimitedError):
        service(Engine(), limiter).search(context(), WebSearch(query="x"))
    assert [bucket.split(":")[1] for bucket, *_ in limiter.hits] == ["user"]


def test_a_user_past_their_day_spends_none_of_everyones() -> None:
    """WEB-03."""
    limiter = Limiter("websearch:user-day")
    with pytest.raises(BudgetExceededError):
        service(Engine(), limiter).search(context(), WebSearch(query="x"))
    assert [bucket.split(":")[1] for bucket, *_ in limiter.hits] == ["user", "user-day"]


def test_a_call_in_flight_takes_a_place_and_a_taken_place_uses_no_quota() -> None:
    """WEB-03: at most WEBSEARCH_MAX_CONCURRENT_SEARCHES calls at once, whoever makes them."""
    limiter = Limiter()
    refused: list[RateLimitedError] = []
    searching = service(Engine(during=lambda: again()), limiter, places=1)

    def again() -> None:
        with pytest.raises(RateLimitedError) as raised:
            searching.search(context(), WebSearch(query="y"))
        refused.append(raised.value)

    assert searching.search(context(), WebSearch(query="x"))
    assert [r.retry_after_seconds for r in refused] == [1]
    assert len(limiter.hits) == 3  # the first search's own


@pytest.mark.parametrize(
    "failure", [DependencyUnavailableError(), InvalidRequestError(), BudgetExceededError(1), RuntimeError("boom")]
)
def test_a_search_the_provider_refused_counted_and_gives_its_place_back(failure: Exception) -> None:
    """WEB-03: a refused search still counts, and the next one finds a place."""
    limiter = Limiter()
    engine = Engine(failure=failure)
    searching = service(engine, limiter, places=1)
    for _ in range(2):
        with pytest.raises(type(failure)):
            searching.search(context(), WebSearch(query="x"))
    assert (len(engine.searches), len(limiter.hits)) == (2, 6)


def test_the_permission_comes_first(monkeypatch: pytest.MonkeyPatch) -> None:
    """WEB-02: a search needs websearch:run, checked before anything is counted or called."""

    def refuse(_ctx: TenantContext, permission: Permission) -> None:
        assert permission is WEB_SEARCH_RUN
        raise ForbiddenError()

    monkeypatch.setattr(websearch_service, "authorize", refuse)
    limiter, engine = Limiter(), Engine()
    with pytest.raises(ForbiddenError):
        service(engine, limiter).search(context(), WebSearch(query="x"))
    assert (limiter.hits, engine.searches) == ([], [])


def test_everyone_signed_in_may_search() -> None:
    """WEB-02: in the personal context and in every organization role."""
    assert (WEB_SEARCH_RUN.personal, WEB_SEARCH_RUN.org_roles) == (True, frozenset(Role))


def test_a_disabled_search_calls_nothing_and_counts_nothing() -> None:
    """WEB-01: WEBSEARCH_MODE=disabled answers 503 and uses no quota."""
    limiter = Limiter()
    disabled = service(None, limiter)
    with pytest.raises(NotConfiguredError):
        disabled.search(context(), WebSearch(query="x"))
    assert (limiter.hits, disabled.provider) == ([], "")


def test_the_provider_is_named() -> None:
    assert service(Engine()).provider == "fake"
