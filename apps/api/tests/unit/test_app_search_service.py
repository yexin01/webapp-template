"""One search over every source (FIND-01, FIND-03, FIND-05): the permission, the count, then each source the caller
may read, one after the other, each in a read of its own. The route and the tool both search through this service.
The sources here are fakes: what the real ones read is in tests/integration/test_app_search_sources.py."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import pytest

from app.kernel.authorization import ADMIN_ONLY, ALL_ROLES, Permission
from app.kernel.errors import DependencyUnavailableError, ForbiddenError, RateLimitedError
from app.kernel.search_sources import Found, SearchSource, SearchSources
from app.kernel.tenancy import ContextKind, Role, TenantContext
from app.modules.app_search import service as app_search_service
from app.modules.app_search.domain import Search
from app.modules.app_search.service import SEARCH_BUDGET_SECONDS, SOURCE_TIMEOUT_MS, AppSearchService

USER = uuid.uuid4()
WHEN = datetime(2026, 12, 25, 9, 30, tzinfo=UTC)
READ = Permission("thing:read", personal=True, org_roles=ALL_ROLES)
MANAGE = Permission("thing:manage", personal=True, org_roles=ADMIN_ONLY)
SECRET = "quarterly salaries"


def personal() -> TenantContext:
    return TenantContext(user_id=USER, external_user_id="user_a", kind=ContextKind.PERSONAL)


def organization(role: Role) -> TenantContext:
    return TenantContext(USER, "user_a", ContextKind.ORGANIZATION, uuid.uuid4(), "org_x", role)


class Limiter:
    """Counts hits, and refuses once ``used_up``."""

    def __init__(self, used_up: bool = False) -> None:
        self.hits: list[tuple[str, int, int]] = []
        self.used_up = used_up

    def hit(self, bucket: str, limit: int, window_seconds: int) -> None:
        self.hits.append((bucket, limit, window_seconds))
        if self.used_up:
            raise RateLimitedError(retry_after_seconds=42)


class Blocks:
    """The two blocks a source is asked in, as the service is given them: they record what is open."""

    def __init__(self) -> None:
        self.open: list[tuple[str, object]] = []
        self.seen: list[tuple[str, object]] = []

    @contextmanager
    def _block(self, name: str, value: object) -> Iterator[None]:
        self.open.append((name, value))
        self.seen.append((name, value))
        try:
            yield
        finally:
            self.open.remove((name, value))

    def read_only(self, work: str) -> Any:
        return self._block("read_only", work)

    def statement_timeout(self, milliseconds: int) -> Any:
        return self._block("statement_timeout", milliseconds)


class Clock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


class Asked:
    """A source's function: it records each call, then answers ``rows`` or raises ``error``."""

    def __init__(self, *titles: str, error: Exception | None = None, during: Callable[[], None] = lambda: None) -> None:
        self.rows = [Found(uuid.uuid4(), title, WHEN) for title in titles]
        self.error = error
        self.during = during
        self.calls: list[tuple[TenantContext, str, int]] = []

    def __call__(self, ctx: TenantContext, query: str, limit: int) -> Sequence[Found]:
        self.calls.append((ctx, query, limit))
        self.during()
        if self.error is not None:
            raise self.error
        return self.rows[:limit]


def source(kind: str, search: Any, permission: Permission = READ, path: str = "/things") -> SearchSource:
    return SearchSource(kind=kind, label=kind.capitalize(), permission=permission, search=search, path=path)


def service(
    *sources: SearchSource, limiter: Limiter | None = None, blocks: Blocks | None = None, clock: Clock | None = None
) -> AppSearchService:
    registry = SearchSources()
    registry.register(sources)
    blocks = blocks or Blocks()
    return AppSearchService(
        registry,
        limiter or Limiter(),  # type: ignore[arg-type]
        searches_per_user_per_minute=7,
        read_only=blocks.read_only,
        statement_timeout=blocks.statement_timeout,
        **({"now": clock} if clock else {}),
    )


def test_a_search_answers_one_group_for_each_source_in_the_order_they_were_declared() -> None:
    """FIND-01, FIND-04: the groups keep the order of the composition, and each hit is of its source's kind and page."""
    projects, files = Asked("Roadmap", "Road trip"), Asked("roads.pdf")
    search = service(source("projects", projects, path="/dashboard"), source("files", files, path="/files/{id}"))

    groups = search.search(personal(), Search(query="road"))

    assert [(g.kind, g.label, g.more, g.failed) for g in groups] == [
        ("projects", "Projects", False, False),
        ("files", "Files", False, False),
    ]
    assert [(h.kind, h.title, h.path) for h in groups[0].hits] == [
        ("projects", "Roadmap", "/dashboard"),
        ("projects", "Road trip", "/dashboard"),
    ]
    (file_hit,) = groups[1].hits
    assert file_hit.path == f"/files/{files.rows[0].id}"
    assert file_hit.updated_at == WHEN


def test_each_source_is_asked_with_the_callers_context_the_normalized_query_and_one_hit_more() -> None:
    """FIND-02, FIND-03: the context is the caller's, unchanged; one row more than asked tells whether there are more."""
    asked = Asked("a", "b", "c", "d")
    ctx = organization(Role.MEMBER)

    (group,) = service(source("things", asked)).search(ctx, Search(query="  two\u200b  words ", limit=3))

    assert asked.calls == [(ctx, "two words", 4)]
    assert [h.title for h in group.hits] == ["a", "b", "c"]
    assert group.more is True


def test_a_source_that_found_no_more_than_asked_says_so() -> None:
    (group,) = service(source("things", Asked("a", "b", "c"))).search(personal(), Search(query="ab", limit=3))
    assert (len(group.hits), group.more) == (3, False)


def test_a_source_that_returns_more_than_it_was_asked_for_is_cut() -> None:
    def eager(ctx: TenantContext, query: str, limit: int) -> list[Found]:
        return [Found(uuid.uuid4(), f"t{n}", WHEN) for n in range(50)]

    (group,) = service(source("things", eager)).search(personal(), Search(query="ab", limit=2))
    assert ([h.title for h in group.hits], group.more) == (["t0", "t1"], True)


def test_only_the_kinds_named_are_asked() -> None:
    """FIND-03: `kinds` narrows the search; a kind nobody declares has no group and is no error."""
    projects, files = Asked("p"), Asked("f")
    search = service(source("projects", projects), source("files", files))

    groups = search.search(personal(), Search(query="ab", kinds=("files", "invoices")))

    assert [g.kind for g in groups] == ["files"]
    assert projects.calls == []


def test_a_kind_the_caller_may_not_read_has_no_group_and_is_not_asked() -> None:
    """FIND-01, FIND-02: the permission that reads the rows decides, per source: the group is absent, not empty."""
    open_to_all, admins_only = Asked("a"), Asked("b")
    search = service(source("notes", open_to_all), source("secrets", admins_only, MANAGE))

    as_member = search.search(organization(Role.MEMBER), Search(query="ab"))
    as_admin = search.search(organization(Role.ADMIN), Search(query="ab"))

    assert [g.kind for g in as_member] == ["notes"]
    assert [g.kind for g in as_admin] == ["notes", "secrets"]
    assert len(admins_only.calls) == 1  # the admin's search alone
    # Asked for by name, it is still absent.
    assert search.search(organization(Role.MEMBER), Search(query="ab", kinds=("secrets",))) == ()


def test_no_source_at_all_answers_no_group() -> None:
    limiter = Limiter()
    assert service(limiter=limiter).search(personal(), Search(query="ab")) == ()
    assert len(limiter.hits) == 1  # still a search


@pytest.mark.parametrize(
    "error",
    [RuntimeError("boom"), DependencyUnavailableError("slow"), ForbiddenError(), ValueError("bad"), KeyError("x")],
    ids=lambda e: type(e).__name__,
)
def test_a_source_that_raises_fails_alone(error: Exception) -> None:
    """FIND-05: its group says it failed and has no hits; the kinds before and after it answer."""
    before, after = Asked("first"), Asked("last")
    search = service(source("before", before), source("broken", Asked(error=error)), source("after", after))

    groups = search.search(personal(), Search(query="ab"))

    assert [(g.kind, g.failed, [h.title for h in g.hits]) for g in groups] == [
        ("before", False, ["first"]),
        ("broken", True, []),
        ("after", False, ["last"]),
    ]
    assert groups[1].more is False


def test_a_source_that_answers_no_rows_at_all_fails_alone() -> None:
    """FIND-05: what is not a list of rows is a failure of that source, not a 500."""
    search = service(source("broken", lambda ctx, query, limit: None), source("fine", Asked("ok")))
    assert [(g.kind, g.failed) for g in search.search(personal(), Search(query="ab"))] == [
        ("broken", True),
        ("fine", False),
    ]


def test_a_row_that_leaves_no_path_of_this_application_fails_its_source() -> None:
    """FIND-01, SEC-14: the path is checked again when a hit is built, and one bad hit is not shown beside good ones."""

    def climbing(ctx: TenantContext, query: str, limit: int) -> list[Found]:
        return [Found(uuid.uuid4(), "fine", WHEN), Found("..", "up and out", WHEN)]

    search = service(source("things", climbing, path="/things/{id}"), source("fine", Asked("ok")))

    broken, fine = search.search(personal(), Search(query="ab"))
    assert (broken.failed, broken.hits) == (True, ())
    assert fine.failed is False


def test_a_failed_source_is_logged_by_kind_and_error_type_and_never_with_the_query(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """FIND-03, FIND-05: the log names the kind and the type of the error. The error's own words may quote a
    statement or its parameters, so they are not logged, and neither is a traceback."""
    error = RuntimeError(f"could not run SELECT ... ILIKE '%{SECRET}%'")
    search = service(source("broken", Asked(error=error)))

    with caplog.at_level(logging.DEBUG):
        search.search(personal(), Search(query=SECRET))

    (record,) = [r for r in caplog.records if r.getMessage() == "app_search_source_failed"]
    assert record.levelno == logging.WARNING
    assert (record.kind, record.error_type) == ("broken", "RuntimeError")  # type: ignore[attr-defined]
    assert record.exc_info is None
    for logged in caplog.records:
        assert SECRET not in logged.getMessage()
        assert not any(SECRET in str(value) for value in vars(logged).values())


def test_the_log_names_the_databases_error_code_when_there_is_one(caplog: pytest.LogCaptureFixture) -> None:
    """A statement that the server cancelled reaches the service as the kernel's error, caused by the driver's:
    the code (57014 for a timeout) tells an operator which of the two happened."""

    class CancelledError(Exception):
        sqlstate = "57014"

    error = DependencyUnavailableError("The database is unavailable.")
    error.__cause__ = CancelledError()
    with caplog.at_level(logging.WARNING):
        service(source("slow", Asked(error=error))).search(personal(), Search(query="ab"))

    (record,) = [r for r in caplog.records if r.getMessage() == "app_search_source_failed"]
    assert (record.error_type, record.cause_type, record.sqlstate) == (  # type: ignore[attr-defined]
        "DependencyUnavailableError",
        "CancelledError",
        "57014",
    )


def test_each_source_is_asked_in_a_read_only_block_with_the_two_second_timeout() -> None:
    """FIND-05: the kernel shortens the statement timeout of every transaction opened in the block, and refuses a
    write (``statement_timeout``, ``read_only_transactions``). The blocks close before the next source is asked."""
    blocks = Blocks()
    inside: list[list[tuple[str, object]]] = []
    first = Asked("a", during=lambda: inside.append(list(blocks.open)))
    second = Asked("b", during=lambda: inside.append(list(blocks.open)))

    service(source("first", first), source("second", second), blocks=blocks).search(personal(), Search(query="ab"))

    assert SOURCE_TIMEOUT_MS == 2_000
    assert inside == [
        [("read_only", "Search source first"), ("statement_timeout", 2_000)],
        [("read_only", "Search source second"), ("statement_timeout", 2_000)],
    ]
    assert blocks.open == []


def test_the_blocks_close_when_a_source_raises() -> None:
    blocks = Blocks()
    service(source("broken", Asked(error=RuntimeError("boom"))), blocks=blocks).search(personal(), Search(query="ab"))
    assert blocks.open == []
    assert len(blocks.seen) == 2


def test_a_search_that_has_run_too_long_asks_no_further_source() -> None:
    """FIND-05: every source may take two seconds for a statement, so many slow ones could hold a request long.
    Past the search's own time, the sources not asked yet are answered as failed."""
    clock = Clock()

    def slow() -> None:
        clock.now += SEARCH_BUDGET_SECONDS + 0.1

    quick, stuck, late, later = Asked("q"), Asked("s", during=slow), Asked("l"), Asked("m")
    search = service(
        source("quick", quick), source("stuck", stuck), source("late", late), source("later", later), clock=clock
    )

    groups = search.search(personal(), Search(query="ab"))

    assert [(g.kind, g.failed) for g in groups] == [
        ("quick", False),
        ("stuck", False),  # it answered, however late
        ("late", True),
        ("later", True),
    ]
    assert late.calls == []
    assert later.calls == []


def test_a_search_counts_once_against_the_users_minute_before_any_source_is_asked() -> None:
    """FIND-03: one count for a search, however many sources it asks, in a bucket of the user."""
    limiter = Limiter()
    order: list[str] = []
    first = Asked("a", during=lambda: order.append(f"source after {len(limiter.hits)} count"))
    search = service(source("first", first), source("second", Asked("b")), limiter=limiter)

    search.search(personal(), Search(query="ab"))

    assert limiter.hits == [(f"app_search:user:{USER}", 7, 60)]
    assert order == ["source after 1 count"]


def test_the_count_is_the_users_in_every_context() -> None:
    """FIND-03: the personal context and each organization share one allowance."""
    limiter = Limiter()
    search = service(source("things", Asked("a")), limiter=limiter)
    search.search(personal(), Search(query="ab"))
    search.search(organization(Role.MEMBER), Search(query="ab"))
    assert {bucket for bucket, _, _ in limiter.hits} == {f"app_search:user:{USER}"}
    assert len(limiter.hits) == 2


def test_a_search_past_the_limit_asks_no_source() -> None:
    """FIND-03: the refusal carries the wait, and nothing was read."""
    asked = Asked("a")
    search = service(source("things", asked), limiter=Limiter(used_up=True))
    with pytest.raises(RateLimitedError) as refused:
        search.search(personal(), Search(query="ab"))
    assert refused.value.retry_after_seconds == 42
    assert asked.calls == []


def test_the_permission_comes_before_the_count(monkeypatch: pytest.MonkeyPatch) -> None:
    """FIND-03: a caller without `search:run` uses no allowance and reads nothing."""
    monkeypatch.setattr(app_search_service, "SEARCH_RUN", Permission("search:run", personal=False))
    limiter, asked = Limiter(), Asked("a")
    with pytest.raises(ForbiddenError):
        service(source("things", asked), limiter=limiter).search(personal(), Search(query="ab"))
    assert limiter.hits == []
    assert asked.calls == []
