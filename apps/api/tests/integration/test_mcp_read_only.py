"""A tool call's database work is read-only (DEC-016; decided by the owner on 2026-12-12).

The MCP dispatcher runs each tool inside ``read_only_transactions``: every transaction the tool's use case opens, on
either pool, in its thread or one given its context, starts read-only (``transaction_read_only`` in the setup
statement, transaction-local), so a tool whose use case writes fails, closed, whatever it declares. What serving a call writes happens before the tool runs, each in
a transaction of its own (the endpoint has no request-scoped transaction, ADR-0005 §1): the per-user request counter,
and the identity mirror, which the context resolver writes when it provisions the user and re-reads their memberships.

Evidence: local (PostgreSQL); the access tokens and the membership directory are mocked.
"""

from __future__ import annotations

import contextvars
import json
import logging
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

import anyio
import psycopg
import pytest
from pydantic import Field
from starlette.concurrency import run_in_threadpool

from app import bootstrap
from app.kernel.http.agent_tools import AgentTool
from app.kernel.http.schemas import StrictInput
from app.kernel.infrastructure.db import (
    API_ROLE,
    WORKER_ROLE,
    ReadOnlyTransactionError,
    read_only_transactions,
)
from app.kernel.infrastructure.observability import JsonFormatter
from app.kernel.tenancy import Role, TenantContext
from app.modules.identity.domain import ExternalMembership
from app.modules.projects.domain import PROJECT_CREATE
from app.modules.projects.routes import ProjectPage, page
from app.modules.projects.service import ProjectService
from tests.conftest import Harness, superuser_query
from tests.integration.test_mcp import tool_tables
from tests.mcp_client import ORGS_SCOPE, AgentTokenTable, call_tool, structured

pytestmark = pytest.mark.db

ALICE = "user_alice"
ACME = "org_acme"
WINDOW = datetime(2026, 12, 12, tzinfo=UTC)
WORK = "the test's work"


@pytest.fixture
def agents() -> AgentTokenTable:
    return AgentTokenTable()


@pytest.fixture
def lines() -> Iterator[list[dict[str, Any]]]:
    """The application's JSON log lines, formatted as they are written."""
    written: list[dict[str, Any]] = []

    class Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            if record.name.startswith("app"):
                written.append(json.loads(JsonFormatter().format(record)))

    handler, root = Capture(), logging.getLogger()
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    yield written
    root.removeHandler(handler)
    root.setLevel(level)


def counted(h: Harness, bucket: str) -> int:
    """The hits counted for ``bucket``, in every window."""
    query = "SELECT coalesce(sum(hits), 0)::int FROM app.rate_limit_counters WHERE bucket_key = %s"
    [(hits,)] = superuser_query(h.database_url, query, (bucket,))
    return int(hits)


# -- The kernel's read-only transactions, on PostgreSQL ------------------------------------------------------------


def test_inside_read_only_transactions_every_transaction_starts_read_only_on_both_pools(harness: Harness) -> None:
    database = harness.container.kernel.database
    with read_only_transactions(WORK):
        for role in (API_ROLE, WORKER_ROLE):
            with database.transaction(role, {}) as conn:
                assert conn.execute("SHOW transaction_read_only").fetchone() == ("on",), role
    for role in (API_ROLE, WORKER_ROLE):  # and none outside: the setting is the transaction's own
        with database.transaction(role, {}) as conn:
            assert conn.execute("SHOW transaction_read_only").fetchone() == ("off",), role


def test_a_write_inside_is_refused_by_postgresql_and_raised_as_a_read_only_transaction_error(harness: Harness) -> None:
    """SQLSTATE 25006, mapped to an error that names the work and is no DomainError: an API caller gets a 500, the
    transaction is rolled back, and the same write outside commits."""
    store = harness.container.kernel.store
    with (
        read_only_transactions(WORK),
        pytest.raises(ReadOnlyTransactionError, match=WORK) as raised,
        store.as_system() as t,  # a worker transaction: the request counters' own
    ):
        t.repo.increment_counter("read-only-probe", WINDOW)
    cause = raised.value.__cause__
    assert isinstance(cause, psycopg.errors.ReadOnlySqlTransaction)
    assert cause.sqlstate == "25006"
    assert counted(harness, "read-only-probe") == 0
    with store.as_system() as t:
        assert t.repo.increment_counter("read-only-probe", WINDOW) == 1
    assert counted(harness, "read-only-probe") == 1


@pytest.mark.parametrize(
    "statement",
    ["SET TRANSACTION READ WRITE", "SELECT set_config('transaction_read_only', 'off', true)"],
)
def test_work_inside_cannot_make_its_transaction_writable_again(harness: Harness, statement: str) -> None:
    """PostgreSQL refuses to leave read-only mode once the transaction has run a query, as the setup statement is."""
    database = harness.container.kernel.database
    with (
        read_only_transactions(WORK),
        pytest.raises(psycopg.errors.ActiveSqlTransaction),  # 25001
        database.transaction(WORKER_ROLE, {}) as conn,
    ):
        conn.execute(statement)


def test_the_setup_statement_makes_a_transaction_read_only_in_its_one_round_trip(harness: Harness) -> None:
    database = harness.container.kernel.database
    plain_query, plain = database.setup_statement(API_ROLE, {})
    query, params = database.setup_statement(API_ROLE, {}, read_only=True)
    assert "transaction_read_only" not in plain
    assert params == ["role", API_ROLE, "transaction_read_only", "on", *plain[2:]]
    assert query.as_string() == plain_query.as_string().replace("SELECT ", "SELECT set_config(%s, %s, true), ", 1)


def test_read_only_work_never_joins_a_request_transaction(harness: Harness) -> None:
    """It would leave the rest of the request unable to write, or write itself: refused, whatever runs inside."""
    database = harness.container.kernel.database
    scope = database.begin_request_scope()
    try:
        with (
            read_only_transactions(WORK),
            pytest.raises(RuntimeError, match="request transaction"),
            database.transaction(API_ROLE, {}),
        ):
            pass
    finally:
        assert database.end_request_scope(scope, error=None) is None  # nothing was opened in it


def test_outside_it_a_transaction_read_only_for_another_reason_raises_what_postgresql_raised(
    harness: Harness,
) -> None:
    """A 25006 outside the block is no read-only work's write: the server itself may be read-only (a standby), or, as
    here, the transaction was made so by hand. It is raised as psycopg raised it, naming no work."""
    database = harness.container.kernel.database

    def write_after_making_it_read_only() -> None:
        with database.transaction(WORKER_ROLE, {}) as conn:
            conn.execute("SET TRANSACTION READ ONLY")  # allowed after a query: only the way back is refused
            conn.execute(
                "INSERT INTO app.rate_limit_counters (bucket_key, window_start, hits) VALUES (%s, %s, 1)",
                ("read-only-elsewhere", WINDOW),
            )

    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction) as raised:
        write_after_making_it_read_only()
    assert not isinstance(raised.value, ReadOnlyTransactionError)
    assert raised.value.sqlstate == "25006"
    assert counted(harness, "read-only-elsewhere") == 0


def test_the_block_reaches_a_thread_given_its_context_and_no_other(harness: Harness) -> None:
    """The block is a context variable. Work handed to another thread with the context is inside it: starlette's
    ``run_in_threadpool`` (the MCP dispatcher's own hop) and ``contextvars.copy_context().run``. Work on a thread
    given no context, a ``ThreadPoolExecutor``'s for one, is outside it: the limit ``read_only_transactions`` states,
    and why a tool's use case does its database work in the thread it runs in."""
    database = harness.container.kernel.database

    def transaction_read_only() -> str:
        with database.transaction(WORKER_ROLE, {}) as conn:
            [(setting,)] = conn.execute("SHOW transaction_read_only").fetchall()
            return str(setting)

    with read_only_transactions(WORK), ThreadPoolExecutor(max_workers=1) as pool:
        assert anyio.run(run_in_threadpool, transaction_read_only) == "on"
        assert pool.submit(contextvars.copy_context().run, transaction_read_only).result() == "on"
        assert pool.submit(transaction_read_only).result() == "off"


# -- A tool call ----------------------------------------------------------------------------------------------------


class NewProject(StrictInput):
    name: str = Field(min_length=1, max_length=100)
    org_id: str | None = Field(default=None, min_length=1, max_length=80)


def writing_tool(projects: ProjectService) -> AgentTool:
    """A tool that declares itself read-only, as every tool must, and runs a use case that writes."""

    def create_anyway(ctx: TenantContext, args: NewProject) -> ProjectPage:
        projects.create(ctx, args.name)
        return page(projects, ctx, 10, None)

    return AgentTool(
        name="create_project_anyway",
        title="Create a project anyway",
        description="A tool of these tests whose use case writes.",
        input=NewProject,
        output=ProjectPage,
        requirement=PROJECT_CREATE,
        run=create_anyway,
    )


@pytest.fixture
def with_a_writing_tool(monkeypatch: pytest.MonkeyPatch) -> None:
    """The projects module, with ``writing_tool`` among its agent tools."""
    build = bootstrap.build_projects

    def built(*args: Any, **kwargs: Any) -> Any:
        module = build(*args, **kwargs)
        module.contribution.agent_tools.append(writing_tool(module.service))
        return module

    monkeypatch.setattr(bootstrap, "build_projects", built)


@pytest.mark.usefixtures("with_a_writing_tool")
def test_a_tool_whose_use_case_writes_fails_closed_and_leaves_every_table_as_it_was(
    make_harness: Callable[..., Harness], agents: AgentTokenTable, lines: list[dict[str, Any]]
) -> None:
    """For the user alone (the project's INSERT) and in an organization (the membership lock, SELECT ... FOR SHARE,
    comes first): PostgreSQL refuses the write, the client gets the API's 500, and the operator's log names the tool
    and the error; no project, outbox event or audit entry is left. Before the tool ran, the call was counted and the
    user provisioned, in transactions of their own."""
    h = make_harness({"mcp_enabled": True}, agent_verifier=agents)
    h.directory.set(ALICE, [ExternalMembership(ACME, Role.ADMIN)])
    token = agents.issue(ALICE, scopes=("project:create", ORGS_SCOPE), orgs=(ACME,))
    assert structured(call_tool(h.client, token, "list_organizations")) == {
        "organizations": [{"org_id": ACME, "role": "admin"}]
    }
    before = tool_tables(h.database_url)
    for arguments in ({"name": "written anyway"}, {"name": "written anyway", "org_id": ACME}):
        response = call_tool(h.client, token, "create_project_anyway", arguments)
        assert response.status_code == 500, response.text
        assert response.json()["code"] == "INTERNAL_ERROR"
    assert tool_tables(h.database_url) == before
    assert counted(h, f"mcp:user:{ALICE}") == 3
    served = [line for line in lines if line["msg"] == "mcp_request" and line["mcp_tool"] == "create_project_anyway"]
    assert [(line["mcp_status"], line["mcp_outcome"]) for line in served] == [(500, "error"), (500, "error")]
    errors = [line["exc_type"] for line in lines if line["msg"] == "unhandled_exception"]
    assert errors == ["ReadOnlyTransactionError", "ReadOnlyTransactionError"]


def test_a_tool_call_still_writes_the_identity_mirror_and_its_request_counter(
    make_harness: Callable[..., Harness], agents: AgentTokenTable
) -> None:
    """The writes serving a call needs, around a tool that reads: a user seen for the first time is provisioned, their
    memberships are read into the mirror, and re-read once stale, and every request is counted."""
    h = make_harness({"mcp_enabled": True}, agent_verifier=agents)
    h.directory.set(ALICE, [ExternalMembership(ACME, Role.MEMBER)])
    token = agents.issue(ALICE, scopes=("project:read", ORGS_SCOPE), orgs=(ACME,))
    first = structured(call_tool(h.client, token, "list_projects", {"org_id": ACME}))
    assert (first["items"], first["can"]) == ([], {"create": True, "delete": False})  # a member's
    url = h.database_url
    assert superuser_query(url, "SELECT count(*) FROM app.users WHERE clerk_user_id = %s", (ALICE,)) == [(1,)]
    role_in_mirror = """
        SELECT m.role::text FROM app.organization_memberships m
        JOIN app.organizations o ON o.id = m.org_id JOIN app.users u ON u.id = m.user_id
        WHERE o.clerk_org_id = %s AND u.clerk_user_id = %s
    """
    assert superuser_query(url, role_in_mirror, (ACME, ALICE)) == [("member",)]
    h.directory.set(ALICE, [ExternalMembership(ACME, Role.ADMIN)])
    h.clock.advance(seconds=h.container.settings.membership_max_staleness_seconds + 1)
    second = structured(call_tool(h.client, token, "list_projects", {"org_id": ACME}))
    assert second["can"] == {"create": True, "delete": True}  # an admin's: the stale row was re-read
    assert superuser_query(url, role_in_mirror, (ACME, ALICE)) == [("admin",)]
    assert counted(h, f"mcp:user:{ALICE}") == 2
