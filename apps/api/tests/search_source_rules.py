"""Rules every search source keeps (FIND-02, FIND-04, T-32): a search finds what its caller may list in the context
it was asked in, and nothing else.

A source reads through its module's own service and repository. These checks prove what that read does against
PostgreSQL, as the runtime role under forced row-level security: a row of another user, of another organization the
same user belongs to, of an organization the user left, and a deleted row are not found; the explicit tenant predicate
and the table's policy each keep them out without the other; the wildcards of ``LIKE`` are text; the read is
read-only, and each of its statements has the source's two seconds.

Call them for each source from its module's test (``tests/integration/test_app_search_sources.py`` for the core's;
a module made by ``pnpm new:module`` gets its own). ``Rows`` says how the test makes rows of that kind.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import psycopg
import pytest

from app.bootstrap import declarations
from app.kernel.authorization import is_allowed
from app.kernel.search_sources import SearchSource
from app.kernel.tenancy import Role, TenantContext
from app.modules.identity.domain import ExternalMembership
from tests.conftest import Harness, superuser_query
from tests.database_roles import api_role

ALICE, BOB = "user_alice", "user_bob"
ACME, GLOBEX = "org_acme", "org_globex"
SEARCH = "/api/v1/search"
QUERY = "blue plan"


@dataclass(frozen=True)
class Rows:
    """How a test makes rows of one kind, as their users do, and what the source says of them.

    ``add(harness, user, org, title)`` creates a row titled ``title`` for ``user``, personal or in the Clerk
    organization ``org``, and returns its id. ``remove(harness, user, org, id)`` deletes it. ``repository(conn)`` is
    the module's repository on a connection (its ``search_titles`` is what the source runs). ``table`` is the table
    it reads. ``page`` is the path of a hit, with ``{id}`` where the page opens one row. ``listed`` is the route of
    the module's list in the personal context, as ``GET /api/v1/projects``. ``private`` says that a row is its
    user's alone, in an organization too (a conversation), and not the organization's.
    """

    kind: str
    page: str
    listed: str
    table: str
    add: Callable[[Harness, str, str | None, str], str]
    remove: Callable[[Harness, str, str | None, str], None]
    repository: Callable[[psycopg.Connection[Any]], Any]
    private: bool = False


def people(harness: Harness) -> Harness:
    """Alice belongs to Acme and to Globex, Bob to Acme only."""
    harness.directory.set(ALICE, [ExternalMembership(ACME, Role.MEMBER), ExternalMembership(GLOBEX, Role.ADMIN)])
    harness.directory.set(BOB, [ExternalMembership(ACME, Role.ADMIN)])
    return harness


def source_of(harness: Harness, kind: str) -> SearchSource:
    [source] = [s for s in harness.container.app_search.sources.all() if s.kind == kind]
    return source


def path_of(org: str | None) -> str:
    return SEARCH if org is None else f"/api/v1/orgs/{org}/search"


def group_of(harness: Harness, kind: str, user: str, org: str | None = None, query: str = QUERY) -> dict[str, Any]:
    """The group of ``kind`` in the answer to ``user``'s search, in the personal context or in ``org``."""
    body = {"query": query, "kinds": [kind], "limit": 20}
    response = harness.client.post(path_of(org), json=body, headers=harness.login(user))
    assert response.status_code == 200, response.text
    [group] = response.json()["groups"]
    assert group["kind"] == kind
    assert group["failed"] is False, f"the source of {kind} failed"
    return group  # type: ignore[no-any-return]


def titles(harness: Harness, kind: str, user: str, org: str | None = None, query: str = QUERY) -> list[str]:
    return sorted(hit["title"] for hit in group_of(harness, kind, user, org, query)["hits"])


def session_of(ctx: TenantContext) -> dict[str, str]:
    """The ``app.*`` settings a request's transaction carries for ``ctx`` (``PgTransactions.as_tenant``)."""
    return {
        "clerk_user_id": ctx.external_user_id,
        "user_id": str(ctx.user_id),
        "org_id": str(ctx.org_id) if ctx.org_id else "",
    }


def assert_found_only_in_its_context(harness: Harness, rows: Rows) -> None:
    """FIND-02, T-32: a person's own rows in the personal context, one organization's in that organization. A row of
    another user, and of another organization the same user belongs to, is not found, in either direction."""
    people(harness)
    alices = rows.add(harness, ALICE, None, "Blue plan of Alice")
    rows.add(harness, BOB, None, "Blue plan of Bob")
    rows.add(harness, ALICE, ACME, "Blue plan of Acme")
    rows.add(harness, BOB, ACME, "Blue plan of Acme by Bob")
    rows.add(harness, ALICE, GLOBEX, "Blue plan of Globex")

    assert titles(harness, rows.kind, ALICE) == ["Blue plan of Alice"]
    assert titles(harness, rows.kind, BOB) == ["Blue plan of Bob"]
    assert titles(harness, rows.kind, ALICE, GLOBEX) == ["Blue plan of Globex"]
    if rows.private:
        assert titles(harness, rows.kind, ALICE, ACME) == ["Blue plan of Acme"]
        assert titles(harness, rows.kind, BOB, ACME) == ["Blue plan of Acme by Bob"]
    else:
        both = ["Blue plan of Acme", "Blue plan of Acme by Bob"]
        assert titles(harness, rows.kind, ALICE, ACME) == both
        assert titles(harness, rows.kind, BOB, ACME) == both
    # Bob is no member of Globex: the route answers him as it would for an organization that does not exist.
    stranger = harness.client.post(path_of(GLOBEX), json={"query": QUERY}, headers=harness.login(BOB))
    assert stranger.status_code == 404
    assert "Blue plan" not in stranger.text

    # A hit is the row, on the page that shows it.
    [hit] = group_of(harness, rows.kind, ALICE)["hits"]
    assert (hit["id"], hit["title"]) == (alices, "Blue plan of Alice")
    assert hit["path"] == rows.page.replace("{id}", alices)
    assert set(hit) == {"id", "title", "snippet", "path", "updated_at"}


def assert_read_with_the_permission_of_the_list(harness: Harness, rows: Rows) -> None:
    """FIND-01, FIND-02: the permission that reads the rows of a kind is the one the module's list declares, in the
    personal context and in an organization, so a search finds a kind for exactly the callers who may list it. A
    caller whose role lacks it gets no group of that kind, rather than an empty one."""
    people(harness)
    declared = dict(declarations(harness.container.contributions()))
    source = source_of(harness, rows.kind)
    in_organization = rows.listed.replace("/api/v1/", "/api/v1/orgs/{org_id}/", 1)
    assert source.permission is declared[rows.listed]
    assert source.permission is declared[in_organization]

    for user, org in ((ALICE, None), (ALICE, ACME), (BOB, ACME), (ALICE, GLOBEX)):
        ctx = harness.context(user, org)
        answer = harness.client.post(path_of(org), json={"query": QUERY}, headers=harness.login(user))
        assert answer.status_code == 200, answer.text
        answered = rows.kind in [group["kind"] for group in answer.json()["groups"]]
        assert answered == is_allowed(ctx, source.permission), (user, org)
        listing = harness.client.get(
            _route_path(in_organization if org else rows.listed, org), headers=harness.login(user)
        )
        assert (listing.status_code == 200) == answered, (user, org)


def _route_path(route: str, org: str | None) -> str:
    """The path of ``GET /api/v1/orgs/{org_id}/things`` for ``org``."""
    return route.split(" ", 1)[1].replace("{org_id}", org or "")


def assert_not_found_after_leaving(harness: Harness, rows: Rows) -> None:
    """FIND-02, TEN-05: a member removed between two keystrokes. The context a request still holds finds nothing
    more (the table's policy asks the membership at every statement), and the next request gets no context."""
    people(harness)
    rows.add(harness, ALICE, ACME, "Blue plan of Acme")
    rows.add(harness, ALICE, None, "Blue plan of Alice")
    source = source_of(harness, rows.kind)
    held = harness.context(ALICE, ACME)  # resolved while Alice was a member
    assert [found.title for found in source.search(held, QUERY, 20)] == ["Blue plan of Acme"]

    # What Clerk's membership webhook does: the directory no longer names Acme, and the mirror is brought up to date.
    harness.directory.set(ALICE, [ExternalMembership(GLOBEX, Role.ADMIN)])
    harness.container.identity.resolver.refresh_memberships(held.user_id, ALICE)

    assert list(source.search(held, QUERY, 20)) == []
    left = harness.client.post(path_of(ACME), json={"query": QUERY}, headers=harness.login(ALICE))
    assert left.status_code == 404
    assert titles(harness, rows.kind, ALICE) == ["Blue plan of Alice"]  # their own rows are still theirs


def assert_a_deleted_row_is_not_found(harness: Harness, rows: Rows) -> None:
    """FIND-02: a row deleted between a search and the click is gone from the next search, and the page a hit opens
    is the list, which no longer shows it."""
    people(harness)
    for org in (None, ACME):
        kept = rows.add(harness, ALICE, org, "Blue plan to keep")
        gone = rows.add(harness, ALICE, org, "Blue plan to delete")
        assert titles(harness, rows.kind, ALICE, org) == ["Blue plan to delete", "Blue plan to keep"]
        rows.remove(harness, ALICE, org, gone)
        [hit] = group_of(harness, rows.kind, ALICE, org)["hits"]
        assert (hit["id"], hit["title"]) == (kept, "Blue plan to keep")


def assert_each_guard_holds_alone(harness: Harness, rows: Rows) -> None:
    """FIND-02, DB-06, TEN-03: the statement's own tenant predicate and the table's policy are two guards. Each keeps
    another owner's rows out when the other is taken away.

    The policy alone: the statement is asked for another owner's rows in a session that is the caller's (as the
    runtime role, under forced row-level security). The predicate alone: the statement runs as the database's
    administrator, whom no policy filters.
    """
    people(harness)
    rows.add(harness, ALICE, None, "Blue plan of Alice")
    rows.add(harness, BOB, None, "Blue plan of Bob")
    rows.add(harness, ALICE, ACME, "Blue plan of Acme")
    rows.add(harness, ALICE, GLOBEX, "Blue plan of Globex")
    alice, bob = harness.context(ALICE), harness.context(BOB)
    in_acme, in_globex = harness.context(ALICE, ACME), harness.context(ALICE, GLOBEX)
    bob_in_acme = harness.context(BOB, ACME)
    # What Alice added in Acme, to another member of Acme: the organization's row, unless a row is its user's alone.
    to_a_colleague = [] if rows.private else ["Blue plan of Acme"]

    def found(conn: psycopg.Connection[Any], asked: TenantContext) -> list[str]:
        return sorted(row.title for row in rows.repository(conn).search_titles(asked, QUERY, 20))

    def in_session(session: TenantContext, asked: TenantContext) -> list[str]:
        with api_role(harness.database_url, **session_of(session)) as conn:
            return found(conn, asked)

    assert superuser_query(
        harness.database_url,
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE oid = %s::regclass",
        (rows.table,),
    ) == [(True, True)]
    # Both guards agree.
    assert in_session(alice, alice) == ["Blue plan of Alice"]
    assert in_session(in_acme, in_acme) == ["Blue plan of Acme"]
    # The policy alone: Alice's session, asked for what is not hers in it.
    assert in_session(alice, bob) == []
    assert in_session(alice, in_acme) == []
    assert in_session(in_acme, alice) == []
    assert in_session(in_acme, in_globex) == []
    assert in_session(in_globex, in_acme) == []
    assert in_session(bob_in_acme, in_acme) == to_a_colleague
    # The predicate alone: no policy filters the administrator.
    with psycopg.connect(harness.database_url, autocommit=True) as administrator:
        assert found(administrator, alice) == ["Blue plan of Alice"]
        assert found(administrator, bob) == ["Blue plan of Bob"]
        assert found(administrator, in_acme) == ["Blue plan of Acme"]
        assert found(administrator, in_globex) == ["Blue plan of Globex"]
        assert found(administrator, bob_in_acme) == to_a_colleague


def assert_matches_titles_the_one_way(harness: Harness, rows: Rows) -> None:
    """FIND-04: every word, in any letter case, and the wildcards of ``LIKE`` are text: the source matches with the
    kernel's function (``title_match``), not by a rule of its own."""
    people(harness)
    rows.add(harness, ALICE, None, "Blue plan 100% done")
    rows.add(harness, ALICE, None, "Blue_plan draft")
    rows.add(harness, ALICE, None, "Blueprint")

    def find(query: str) -> list[str]:
        return titles(harness, rows.kind, ALICE, query=query)

    assert find("BLUE") == ["Blue plan 100% done", "Blue_plan draft", "Blueprint"]
    assert find("plan blue") == ["Blue plan 100% done", "Blue_plan draft"]  # every word, in any order
    assert find("100%") == ["Blue plan 100% done"]
    assert find("blue_p") == ["Blue_plan draft"]
    assert find("%%") == []  # no title has two percent signs
    assert find("__") == []
    assert find("b%e") == []
    assert find("blue\\") == []
    assert find("'; --") == []


def assert_the_best_hits_come_first(harness: Harness, rows: Rows) -> None:
    """FIND-04: titles that begin with the query, then the newest."""
    people(harness)
    for title in ("Plan B", "The plan", "Plan A"):
        rows.add(harness, ALICE, None, title)
        harness.clock.advance(seconds=1)  # for a module that stamps its rows with the application's clock
    hits = group_of(harness, rows.kind, ALICE, query="plan")["hits"]
    assert [hit["title"] for hit in hits] == ["Plan A", "Plan B", "The plan"]


@contextmanager
def transactions_seen(harness: Harness, monkeypatch: pytest.MonkeyPatch) -> Iterator[list[tuple[Any, ...]]]:
    """What each transaction of the block was, read on its own connection just before it ended: the role, the
    caller it carried, whether it could write, and its statement timeout in milliseconds."""
    database = harness.container.kernel.database
    original = database.transaction
    seen: list[tuple[Any, ...]] = []

    @contextmanager
    def watched(role: str, context: dict[str, str]) -> Iterator[psycopg.Connection[Any]]:
        with original(role, context) as conn:
            yield conn
            seen.append(
                conn.execute(
                    "SELECT current_user::text, current_setting('app.user_id', true), "
                    "current_setting('app.org_id', true), current_setting('transaction_read_only'), "
                    "(SELECT setting FROM pg_settings WHERE name = 'statement_timeout')"
                ).fetchone()
            )

    with monkeypatch.context() as patch:
        patch.setattr(database, "transaction", watched)
        yield seen


def assert_reads_as_the_caller_read_only_within_two_seconds(
    harness: Harness, rows: Rows, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FIND-02, FIND-05: the source's read is one transaction as the runtime role ``app_api`` with the caller's
    context, which cannot write and whose statements end within two seconds."""
    people(harness)
    rows.add(harness, ALICE, ACME, "Blue plan of Acme")
    ctx = harness.context(ALICE, ACME)
    with transactions_seen(harness, monkeypatch) as seen:
        assert titles(harness, rows.kind, ALICE, ACME) == ["Blue plan of Acme"]
    reads = [transaction for transaction in seen if transaction[3] == "on"]
    assert reads == [("app_api", str(ctx.user_id), str(ctx.org_id), "on", "2000")]
