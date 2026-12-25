"""What the assistant may find through ``search_app`` (FIND-06, AST-04, AST-05): what its user may read in the
context of the run, as kinds, titles and paths. It only reads, counts as a search of the user's, is declared
untrusted, never gives the query back, and returns no more than the assistant keeps of a result."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from pydantic import ValidationError

from app.kernel.authorization import is_allowed
from app.kernel.errors import RateLimitedError
from app.kernel.model_tools import MAX_RESULT_CHARACTERS, ModelTool, model_tool_problems
from app.kernel.notices import MAX_LINK_LENGTH
from app.kernel.search_sources import MAX_KIND_LENGTH, MAX_TITLE_LENGTH, Found, SearchSource
from app.kernel.tenancy import Role, TenantContext
from app.modules.app_search.domain import MAX_LIMIT, SEARCH_RUN
from app.modules.app_search.tools import SearchTheApp
from app.modules.identity.domain import ExternalMembership
from app.modules.projects.domain import PROJECT_READ
from tests.conftest import Harness, superuser_query
from tests.model_tool_rules import MARKER, assert_never_repeats_arguments, assert_result_is_kept_whole

pytestmark = pytest.mark.db

ALICE, BOB = "user_alice", "user_bob"
ACME = "org_acme"


def the_tool(harness: Harness) -> ModelTool:
    [tool] = [tool for tool in harness.container.model_tools() if tool.name == "search_app"]
    return tool


def create(harness: Harness, name: str, user: str = ALICE, org: str | None = None) -> None:
    path = "/api/v1/projects" if org is None else f"/api/v1/orgs/{org}/projects"
    assert harness.client.post(path, json={"name": name}, headers=harness.login(user)).status_code == 201


def add_source(
    harness: Harness, kind: str, search: Callable[[TenantContext, str, int], list[Found]], path: str = "/dashboard"
) -> None:
    harness.container.app_search.sources.register(
        [SearchSource(kind=kind, label=kind.capitalize(), permission=PROJECT_READ, search=search, path=path)]
    )


def found(harness: Harness, user: str = ALICE, org: str | None = None, **arguments: Any) -> dict[str, Any]:
    arguments.setdefault("query", "road")
    result = the_tool(harness).run(harness.context(user, org), SearchTheApp(**arguments))
    return result.model_dump()  # type: ignore[no-any-return]


def test_it_finds_what_its_user_may_read_as_kinds_titles_and_paths(harness: Harness) -> None:
    create(harness, "Roadmap 2027")
    create(harness, "Budget")
    create(harness, "Roadmap of Bob", BOB)

    assert found(harness) == {
        "left_out": 0,
        "more_kinds": [],
        "failed_kinds": [],
        "results": [{"kind": "projects", "title": "Roadmap 2027", "path": "/dashboard"}],
    }
    assert found(harness, query="unicorn")["results"] == []


def test_in_an_organization_it_finds_the_organizations_rows_and_not_the_users_own(harness: Harness) -> None:
    """FIND-02: the context of the run, as for a request."""
    harness.directory.set(ALICE, [ExternalMembership(ACME, Role.MEMBER)])
    create(harness, "Roadmap of Alice")
    create(harness, "Roadmap of Acme", org=ACME)

    assert [row["title"] for row in found(harness)["results"]] == ["Roadmap of Alice"]
    assert [row["title"] for row in found(harness, org=ACME)["results"]] == ["Roadmap of Acme"]


def test_it_needs_the_permission_of_a_search_and_what_it_reads_is_declared_untrusted(harness: Harness) -> None:
    harness.directory.set(ALICE, [ExternalMembership(ACME, Role.ADMIN)])
    harness.directory.set(BOB, [ExternalMembership(ACME, Role.MEMBER)])
    tool = the_tool(harness)

    assert tool.requirement is SEARCH_RUN
    for ctx in (harness.context(ALICE), harness.context(ALICE, ACME), harness.context(BOB, ACME)):
        assert is_allowed(ctx, tool.requirement)
    # A title is written by whoever named the row, another member of the organization among them.
    assert tool.untrusted
    assert model_tool_problems([tool]) == []


def test_it_only_reads(harness: Harness) -> None:
    create(harness, "Roadmap")
    counted = (
        "SELECT (SELECT count(*) FROM app.projects), (SELECT count(*) FROM app.audit_log), "
        "(SELECT count(*) FROM app.outbox)"
    )
    before = superuser_query(harness.database_url, counted)

    assert len(found(harness)["results"]) == 1

    assert superuser_query(harness.database_url, counted) == before


def test_it_counts_as_a_search_of_its_user(make_harness: Callable[..., Harness]) -> None:
    """FIND-03: the same allowance as the search box, so a model that searches in a loop is stopped as a person
    would be."""
    h = make_harness({"app_search_searches_per_user_per_minute": 2})
    create(h, "Roadmap")
    assert h.client.post("/api/v1/search", json={"query": "road"}, headers=h.login(ALICE)).status_code == 200
    assert len(found(h)["results"]) == 1

    with pytest.raises(RateLimitedError):
        found(h)
    assert len(found(h, BOB)["results"]) == 0  # another user has their own


def test_a_kind_that_could_not_be_searched_is_named_and_the_others_answer(harness: Harness) -> None:
    """FIND-05."""

    def broken(ctx: TenantContext, query: str, limit: int) -> list[Found]:
        raise RuntimeError("boom")

    create(harness, "Roadmap")
    add_source(harness, "broken", broken)

    result = found(harness)

    assert result["failed_kinds"] == ["broken"]
    assert [row["title"] for row in result["results"]] == ["Roadmap"]


def test_a_kind_with_more_rows_than_asked_for_is_named(harness: Harness) -> None:
    for number in range(3):
        create(harness, f"Road {number}")

    result = found(harness, limit=2)

    assert result["more_kinds"] == ["projects"]
    assert [row["title"] for row in result["results"]] == ["Road 2", "Road 1"]
    assert found(harness, limit=3)["more_kinds"] == []


@pytest.mark.parametrize(
    "query", ["r", "x" * 201, " ", "\x00road", "one two three four five six seven eight nine ten eleven"]
)
def test_a_query_outside_the_bounds_is_refused_before_it_is_searched(query: str) -> None:
    """FIND-03: the bounds of a request are the tool's too."""
    with pytest.raises(ValidationError):
        SearchTheApp(query=query)


def test_the_refusal_of_a_query_says_the_rule_and_not_the_query() -> None:
    with pytest.raises(ValidationError) as refused:
        SearchTheApp(query=f"{MARKER} " * 30)
    [error] = refused.value.errors()
    assert MARKER not in str(error["msg"])
    assert "2 to 200 characters" in str(error["msg"])


def test_what_it_returns_repeats_no_argument(make_harness: Callable[..., Harness]) -> None:
    """AST-05: what a result contains may be opened, so the query never comes back: not with what was found, not
    with a kind that failed, and not in the refusal of a user past their searches."""
    h = make_harness({"app_search_searches_per_user_per_minute": 2})

    def broken(ctx: TenantContext, query: str, limit: int) -> list[Found]:
        raise RuntimeError(f"cannot search for {query}")

    create(h, "Roadmap")
    add_source(h, "broken", broken)
    tool, alice = the_tool(h), h.context(ALICE)

    for _ in range(3):  # found nothing, twice, and then refused by the limit
        assert_never_repeats_arguments(tool, alice)
    answered = tool.run(h.context(BOB), SearchTheApp(query=f"road {MARKER}"))
    assert answered.model_dump() == {"left_out": 0, "more_kinds": [], "failed_kinds": ["broken"], "results": []}


def test_what_it_returns_is_never_more_than_the_assistant_keeps(harness: Harness) -> None:
    """AST-04: as many kinds as fit a search's time, each with the most hits, the longest titles and paths, in
    characters that take two places in JSON. What has no room is counted, not cut in the middle."""
    title = '"' * MAX_TITLE_LENGTH
    page = "/" + "p" * (MAX_LINK_LENGTH - 1)

    def everything(ctx: TenantContext, query: str, limit: int) -> list[Found]:
        return [Found(str(number), title, harness.clock.now()) for number in range(limit)]

    kinds = [f"k{number:02d}".ljust(MAX_KIND_LENGTH, "k") for number in range(12)]
    for kind in kinds:
        add_source(harness, kind, everything, page)

    returned = assert_result_is_kept_whole(the_tool(harness), harness.context(ALICE), {"query": "road", "limit": 20})

    assert len(returned) <= MAX_RESULT_CHARACTERS
    result = found(harness, limit=MAX_LIMIT)
    assert 0 < len(result["results"]) < len(kinds) * MAX_LIMIT
    assert result["left_out"] == len(kinds) * MAX_LIMIT - len(result["results"])
    assert result["more_kinds"] == kinds  # each has one more than the twenty asked for
    assert all(row == {"kind": row["kind"], "title": title, "path": page} for row in result["results"])
