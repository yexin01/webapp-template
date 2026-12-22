"""The doctor's outbox policy check (DB-06; decided by the owner on 2026-12-16).

A request may append to app.outbox only the event types an app_api insert policy lists. ``pnpm check:setup`` reports
each type a module records in requests that no policy allows, with the policy that fixes it: a module generated before
migration 20261212000100 records ``<module>.created`` and has none (docs/operations.md, that migration's release note).
The check asks the database what a request asks: as app_api, it appends one event of each type, in a savepoint it
always rolls back. It appends a type no module can declare too: where a policy allows that, the policies list no
types (migration 20261212000100 is not applied), and the check says it cannot tell rather than pass.

The comparison of the template's own policies with the declared types is held in ``test_rls.py``.
"""

from __future__ import annotations

import io
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg
import pytest

from app import doctor
from app.kernel.diagnostics import CheckResult, IntegrationKey, IntegrationMode, Outcome
from app.kernel.errors import DependencyUnavailableError
from app.kernel.infrastructure.store import OutboxInsertNotGrantedError, refused_outbox_event_types
from tests.conftest import Harness, superuser_query

pytestmark = pytest.mark.db

FIXED: dict[str, Any] = {"commit": lambda: "abc1234"}
# Two modules generated before migration 20261212000100 beside the template's own types: projects.created has its
# policy, and the types only system work records need none. Their names are ones no app gives a module: in an app with a
# module "notes" of its own, whose policy its migration made, the database would rightly allow notes.created.
REGISTRY = {
    "projects.created": "projects",
    "old_notes.created": "old_notes",
    "old_notes.archived": "old_notes",
    "old_tags.created": "old_tags",
    "identity.user_deleted": "identity",
    "billing.entitlement_changed": "billing",  # pack:stripe
}
OLD_NOTES_POLICY = """\
CREATE POLICY old_notes_outbox_api_insert ON app.outbox FOR INSERT TO app_api
  WITH CHECK (
    (SELECT app.ctx_user_id()) IS NOT NULL AND status = 'pending' AND attempts = 0
    AND event_type IN ('old_notes.archived', 'old_notes.created')
  );"""
USER_ID = "00000000-0000-4000-8000-00000000a11c"
# The policy migration 20261014000002 created, before migration 20261212000100 listed the types: any type.
EVERY_TYPE = "app.ctx_user_id() IS NOT NULL AND status = 'pending' AND attempts = 0"


def outbox_rows(harness: Harness) -> int:
    return int(superuser_query(harness.database_url, "SELECT count(*) FROM app.outbox")[0][0])


def outbox_api_insert_check(url: str) -> str:
    [(expression,)] = superuser_query(
        url,
        "SELECT with_check FROM pg_policies "
        "WHERE schemaname = 'app' AND tablename = 'outbox' AND policyname = 'outbox_api_insert'",
    )
    return str(expression)


@contextmanager
def committed(url: str, change: str, undo: str) -> Iterator[None]:
    """``change`` committed, so that the doctor's own connections see it, then ``undo``: the tests that run after this
    one share the session's database."""
    superuser_query(url, change)
    try:
        yield
    finally:
        superuser_query(url, undo)


@contextmanager
def rolled_back(harness: Harness) -> Iterator[psycopg.Connection[Any]]:
    """A transaction of the test database's administrator, rolled back: what it changes, no other session sees."""
    with psycopg.connect(harness.database_url) as conn, conn.transaction(force_rollback=True):
        yield conn


def test_the_modules_of_the_template_pass(harness: Harness) -> None:
    check = doctor.check_outbox_policies(harness.container)
    assert (check.outcome, dict(check.refused)) == (Outcome.PASSED, {})
    assert "projects.created" in check.summary
    assert outbox_rows(harness) == 0  # nothing is kept


def test_a_type_a_module_records_in_requests_without_a_policy_is_reported_with_the_policy_to_add(
    harness: Harness,
) -> None:
    check = doctor.check_outbox_policies(harness.container, REGISTRY)
    assert check.outcome is Outcome.FAILED
    assert dict(check.refused) == {
        "old_notes": ("old_notes.archived", "old_notes.created"),
        "old_tags": ("old_tags.created",),
    }
    assert (
        "old_notes.archived, old_notes.created (module old_notes); old_tags.created (module old_tags)" in check.summary
    )
    [notes, tags] = check.policies()
    assert notes == OLD_NOTES_POLICY
    assert tags.splitlines()[0] == "CREATE POLICY old_tags_outbox_api_insert ON app.outbox FOR INSERT TO app_api"
    assert "    AND event_type IN ('old_tags.created')" in tags.splitlines()
    assert outbox_rows(harness) == 0


@pytest.mark.parametrize("dropped", [False, True], ids=["with-its-policy", "policy-dropped"])
def test_the_database_decides_which_types_are_refused(harness: Harness, dropped: bool) -> None:
    """The template's own type is refused once the policy that lists it is gone (dropped in a transaction rolled
    back), and a type no policy lists is refused either way."""
    with psycopg.connect(harness.database_url) as conn, conn.transaction(force_rollback=True):
        if dropped:
            conn.execute("DROP POLICY outbox_api_insert ON app.outbox")
        conn.execute("SET LOCAL ROLE app_api")
        conn.execute("SELECT set_config('app.user_id', %s, true)", (USER_ID,))
        refused = refused_outbox_event_types(conn, ["projects.created", "old_notes.created", "projects.created"])
    assert refused == (["old_notes.created", "projects.created"] if dropped else ["old_notes.created"])
    assert outbox_rows(harness) == 0


def run_diagnose(harness: Harness) -> tuple[int, str]:
    out = io.StringIO()
    status = doctor.run_diagnose(harness.container, send_test_events=False, out=out, **FIXED)
    return status, out.getvalue()


def section(text: str) -> str:
    """The doctor's outbox policy section: from its heading to the evidence block."""
    start = text.index("Outbox insert policies:")
    return text[start : text.index("## Evidence", start)]


def test_the_doctor_reports_a_pass(harness: Harness) -> None:
    status, text = run_diagnose(harness)
    assert status == 0
    assert section(text).splitlines()[2].startswith("  PASS     An app_api outbox insert policy allows")


def test_the_doctor_reports_a_gap_with_its_fix_and_fails(harness: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(doctor, "declared_event_types", lambda: REGISTRY)
    status, text = run_diagnose(harness)
    assert status == 1
    lines = section(text).splitlines()
    assert lines[2].startswith("  FAIL     No app_api outbox insert policy allows 3 event types")
    for line in OLD_NOTES_POLICY.splitlines():
        assert f"             {line}" in lines
    assert any("WORKER_EVENT_TYPES in apps/api/app/doctor.py" in line for line in lines)
    assert any("Migration 20261212000100" in line for line in lines)
    # Where the gap shows, 20261212000100 is applied, and the runner refuses a version before the latest applied one.
    [order] = [line for line in lines if "needs its policy before that migration" in line]
    assert "On one that has, as here, the runner refuses a version before the latest applied one" in order
    assert any("Checked as a user acting for themselves, outside any organization" in line for line in lines)
    assert "Fix the FAIL lines above" in text  # the manual step, although every integration passed or was skipped
    assert "| PostgreSQL | local | PASS | PASS |" in text  # the evidence block records the integrations, as before


def test_the_check_waits_for_the_database_check(harness: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    down = CheckResult(IntegrationKey.DATABASE, IntegrationMode.LOCAL, Outcome.FAILED, "Could not connect.")
    monkeypatch.setattr(doctor, "run_checks", lambda probes, send_test_events: [down])

    def unexpected(*_: object, **__: object) -> None:
        raise AssertionError("the outbox policies were checked without a database")

    monkeypatch.setattr(doctor, "check_outbox_policies", unexpected)
    status, text = run_diagnose(harness)
    assert status == 1
    assert "  SKIPPED  Not checked: it needs the database check above to pass." in section(text).splitlines()


@pytest.mark.parametrize(
    ("error", "summary"),
    [
        pytest.param(
            psycopg.errors.UndefinedTable('relation "app.outbox" does not exist (db.internal.example)'),
            "Could not check the outbox insert policies (UndefinedTable).",
            id="a database error: its kind only",
        ),
        pytest.param(
            DependencyUnavailableError("The database is temporarily unavailable."),
            "Could not check the outbox insert policies: The database is temporarily unavailable.",
            id="an error the API defines: its public message",
        ),
    ],
)
def test_an_error_while_checking_fails_the_check_and_names_no_server(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, error: Exception, summary: str
) -> None:
    def failing(*_: object) -> list[str]:
        raise error

    monkeypatch.setattr(doctor, "refused_outbox_event_types", failing)
    check = doctor.check_outbox_policies(harness.container)
    assert (check.outcome, check.summary) == (Outcome.FAILED, summary)
    status, text = run_diagnose(harness)
    assert status == 1
    assert "db.internal.example" not in text


def test_a_database_whose_policies_list_no_types_is_not_passed(harness: Harness) -> None:
    """Before migration 20261212000100 a request may append any type, so every type passes there although a module
    without its policy fails once that migration is applied: the check says it cannot tell (SKIPPED), not PASS."""
    url = harness.database_url
    listed = outbox_api_insert_check(url)
    with committed(
        url,
        f"ALTER POLICY outbox_api_insert ON app.outbox WITH CHECK ({EVERY_TYPE})",
        f"ALTER POLICY outbox_api_insert ON app.outbox WITH CHECK ({listed})",
    ):
        for declared in (None, REGISTRY):
            check = doctor.check_outbox_policies(harness.container, declared)
            assert (check.outcome, check.summary, dict(check.refused)) == (
                Outcome.SKIPPED,
                doctor._TYPES_NOT_LISTED,
                {},
            )
        status, text = run_diagnose(harness)
    assert outbox_api_insert_check(url) == listed
    assert status == 0  # nothing failed: like a skipped integration
    lines = section(text).splitlines()
    assert lines[2] == f"  SKIPPED  {doctor._TYPES_NOT_LISTED}"
    assert "migration 20261212000100 is not applied here" in lines[2]
    assert not any("PASS" in line or "CREATE POLICY" in line for line in lines)
    assert outbox_rows(harness) == 0


def test_the_undeclared_type_is_refused_where_the_policies_list_types(harness: Harness) -> None:
    with rolled_back(harness) as conn:
        conn.execute("SET LOCAL ROLE app_api")
        conn.execute("SELECT set_config('app.user_id', %s, true)", (USER_ID,))
        assert refused_outbox_event_types(conn, [doctor.UNDECLARED_EVENT_TYPE]) == [doctor.UNDECLARED_EVENT_TYPE]


def test_a_missing_insert_privilege_is_named_as_such_and_no_policy_is_offered(harness: Harness) -> None:
    """PostgreSQL refuses a missing privilege with the error a policy's refusal raises: a policy would fix nothing."""
    with rolled_back(harness) as conn:
        conn.execute("REVOKE INSERT ON app.outbox FROM app_api")
        conn.execute("SET LOCAL ROLE app_api")
        conn.execute("SELECT set_config('app.user_id', %s, true)", (USER_ID,))
        with pytest.raises(OutboxInsertNotGrantedError) as raised:
            refused_outbox_event_types(conn, ["projects.created", "old_notes.created"])
        assert isinstance(raised.value.__cause__, psycopg.errors.InsufficientPrivilege)

    url = harness.database_url
    granted = "SELECT has_table_privilege('app_api', 'app.outbox', 'INSERT')"
    with committed(url, "REVOKE INSERT ON app.outbox FROM app_api", "GRANT INSERT ON app.outbox TO app_api"):
        check = doctor.check_outbox_policies(harness.container)
        status, text = run_diagnose(harness)
    assert superuser_query(url, granted) == [(True,)]
    assert (check.outcome, check.summary, dict(check.refused)) == (Outcome.FAILED, doctor._INSERT_NOT_GRANTED, {})
    assert status == 1
    lines = section(text).splitlines()
    assert lines[2] == f"  FAIL     {doctor._INSERT_NOT_GRANTED}"
    assert lines[2].endswith("GRANT INSERT ON app.outbox TO app_api;")
    assert not any("CREATE POLICY" in line or "No app_api outbox insert policy" in line for line in lines)


def test_an_error_other_than_a_refusal_is_raised_not_reported_as_a_missing_policy(harness: Harness) -> None:
    """A policy that lists a type the table's CHECK refuses lets the row reach the CHECK: its error is raised, not
    taken for a policy's refusal."""
    with rolled_back(harness) as conn:
        conn.execute(
            "ALTER POLICY outbox_api_insert ON app.outbox WITH CHECK (event_type IN ('projects.created', 'Not A Type'))"
        )
        conn.execute("SET LOCAL ROLE app_api")
        conn.execute("SELECT set_config('app.user_id', %s, true)", (USER_ID,))
        with pytest.raises(psycopg.errors.CheckViolation):
            refused_outbox_event_types(conn, ["Not A Type", "old_notes.created", "projects.created"])
    assert outbox_rows(harness) == 0


def test_a_module_that_fails_to_import_fails_the_check_and_the_report_goes_on(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken() -> dict[str, str]:
        raise ModuleNotFoundError("No module named 'app.modules.notes.vendor'")

    monkeypatch.setattr(doctor, "declared_event_types", broken)
    status, text = run_diagnose(harness)
    assert status == 1
    assert "  PASS     PostgreSQL" in text  # the integration results
    lines = section(text).splitlines()
    assert lines[2] == "  FAIL     " + doctor._DISCOVERY_FAILED.format(kind="ModuleNotFoundError")
    assert "app.modules.notes.vendor" not in text  # the kind of error only, as for a database error
    assert "Fix the FAIL lines above" in text
