"""Shared test fixtures.

Safety rules enforced here:
* Configuration never comes from the developer's ``.env`` or shell: known
  variables are removed and settings are built with ``_env_file=None``.
* Database tests run only against a local PostgreSQL server, in a freshly
  created database that is dropped at the end of the session (DB-08).
* No test contacts a real external service; integrations are mocked.
"""

from __future__ import annotations

import gc
import glob
import os
import shutil  # pack:files
import tempfile  # pack:files
import uuid
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse

import psycopg
import pytest
import stripe  # pack:stripe
from fastapi.testclient import TestClient
from psycopg import sql

from app.bootstrap import Container, build_container, create_app
from app.kernel.errors import AuthenticationError
from app.kernel.infrastructure import migrations
from app.kernel.infrastructure.observability import AnalyticsEvents
from app.kernel.tenancy import TenantContext, VerifiedIdentity
from app.modules.billing.adapters.fakes import InMemoryBillingProvider  # pack:stripe
from app.modules.billing.adapters.stripe import StripeWebhookVerifier  # pack:stripe
from app.modules.email.adapters import MockEmailSender  # pack:resend
from app.modules.identity.adapters.fakes import StaticMembershipDirectory
from app.modules.llm.adapters import MockLLMProvider  # pack:llm
from app.modules.rerank.adapters import MockReranker  # pack:rerank
from app.modules.scholar.adapters import MockIndex  # pack:scholar
from app.modules.websearch.adapters import MockSearch  # pack:websearch
from app.settings import Settings, load_settings
from tests.frozen_clock import FrozenClock
from tests.openapi_contract import RECORDS, STATUS_EXEMPTIONS, Contract, Pair, Recorder

DEFAULT_TEST_DATABASE_URL = "postgresql://postgres:postgres@127.0.0.1:54329/app"
TEST_STRIPE_WEBHOOK_SECRET = "whsec_test_only_not_a_real_secret_000000"  # pack:stripe
PRICE_MONTHLY = "price_test_monthly"  # pack:stripe
PRICE_YEARLY = "price_test_yearly"  # pack:stripe
PRODUCT_PRO = "prod_test_pro"  # pack:stripe

_ENV_PREFIXES = (
    "APP_",
    "DATABASE_",
    "CLERK_",
    "NEXT_PUBLIC_",
    "STRIPE_",  # pack:stripe
    "BILLING_",  # pack:stripe
    "LLM_",  # pack:llm
    "WEBSEARCH_",  # pack:websearch
    "ASSISTANT_",  # pack:assistant
    "CONNECTORS_",  # pack:connectors
    "ANALYTICS_",  # pack:posthog
    "POSTHOG_",  # pack:posthog
    "ERROR_REPORTING_",  # pack:sentry
    "SENTRY_",  # pack:sentry
    "VERCEL_GIT_COMMIT_SHA",
    "VERCEL_ENV",
    "VERCEL_URL",
    "VERCEL_BRANCH_URL",
    "MEMBERSHIP_",
    "MIGRATION_",
    "CHECKOUTS_",  # pack:stripe
    "PORTAL_",  # pack:stripe
    "MAX_REQUEST_",
    "LOG_LEVEL",
    "DIAGNOSTICS_",
    "CRON_",
    "OUTBOX_",
    "WRITES_",
    "JOB_",
    "EMAIL_",  # pack:resend
    "RESEND_",  # pack:resend
    "FILES_",  # pack:files
    "MCP_",  # pack:mcp
    "SCRAPE_",  # pack:scrape
    "SCHOLAR_",  # pack:scholar
    "RAG_",  # pack:rag
    "OUTGOING_WEBHOOKS_",  # pack:outgoing-webhooks
    "RERANK_",  # pack:rerank
    "OCR_",  # pack:ocr
    "NLP_",  # pack:nlp
    "IMPORT_EXPORT_",  # pack:import-export
    "API_KEYS_",  # pack:api-keys
)


def _is_settings_variable(name: str) -> bool:
    # The settings classes match environment names in any case (case_sensitive=False).
    return name.upper().startswith(_ENV_PREFIXES)


@pytest.fixture(autouse=True, scope="session")
def _isolate_environment() -> Iterator[None]:
    saved = {k: v for k, v in os.environ.items() if _is_settings_variable(k)}
    for key in saved:
        del os.environ[key]
    yield
    os.environ.update(saved)


# pack:files:start
# Where the local file store of mock mode keeps what tests upload: a folder of this session's own, removed after it.
TEST_FILES_DIR = Path(tempfile.gettempdir()) / f"files-tests-{uuid.uuid4().hex}"


@pytest.fixture(autouse=True, scope="session")
def _remove_test_files() -> Iterator[None]:
    yield
    shutil.rmtree(TEST_FILES_DIR, ignore_errors=True)


# pack:files:end
# pack:stripe:start
@pytest.fixture(autouse=True)
def _stripe_retries_without_backoff(request: pytest.FixtureRequest) -> Iterator[None]:
    """The Stripe SDK sleeps between the adapter's retries (``HTTPClient.INITIAL_DELAY``, 0.5 s and doubling): against a
    loopback stub that is only lost time. The retries still happen, and the adapter tests count them. The sandbox suite,
    which talks to Stripe itself, keeps the SDK's backoff. ``setattr`` fails loudly if the SDK renames the constant.

    A patch of its own, not the ``monkeypatch`` fixture: an autouse fixture that took it would set it up before every
    other fixture and so undo it after them all. A test that patches ``harness.container.close`` would then still have
    the patch in place when the harness closes its container, and the container would never close."""
    if request.node.get_closest_marker("sandbox") is not None:
        yield
        return
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(stripe.HTTPClient, "INITIAL_DELAY", 0)
        yield


# pack:stripe:end
# ---------------------------------------------------------------------------
# Identity fakes (test code only; never shipped in the application); the clock is in tests/frozen_clock.py
# ---------------------------------------------------------------------------


class TokenTableVerifier:
    """Maps opaque test tokens to identities. Unknown tokens are rejected."""

    def __init__(self) -> None:
        self.tokens: dict[str, str] = {}
        self.actors: dict[str, str] = {}

    def issue(self, external_user_id: str, actor: str | None = None) -> str:
        """A token for the user; with ``actor``, a session someone else started as that user."""
        token = f"test-token-{uuid.uuid4().hex}"
        self.tokens[token] = external_user_id
        if actor is not None:
            self.actors[token] = actor
        return token

    def revoke(self, token: str) -> None:
        self.tokens.pop(token, None)

    def verify(self, token: str) -> VerifiedIdentity:
        user = self.tokens.get(token)
        if user is None:
            raise AuthenticationError()
        return VerifiedIdentity(external_user_id=user, actor_external_id=self.actors.get(token))


class RecordingAnalytics:
    def __init__(self) -> None:
        self.allowed: AnalyticsEvents | None = None  # the container's, once built: events modules register count too
        self.events: list[tuple[str, str, dict[str, Any]]] = []
        # The (event_id, occurred_at) each recorded event carried, in the order of ``events``.
        self.identities: list[tuple[uuid.UUID | None, datetime | None]] = []
        self.export_ok = True  # False: flush() reports a failed export

    def capture(
        self,
        user_id: uuid.UUID,
        event: str,
        properties: Any,
        *,
        event_id: uuid.UUID | None = None,
        occurred_at: datetime | None = None,
    ) -> None:
        from app.kernel.infrastructure.observability import _filter

        filtered = _filter(event, properties, self.allowed) if self.allowed else _filter(event, properties)
        if filtered is not None:
            self.events.append((str(user_id), event, filtered))
            self.identities.append((event_id, occurred_at))

    def flush(self) -> bool:
        return self.export_ok

    def shutdown(self) -> None:
        return None


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------


def _admin_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL)
    migrations.require_local_database(url, "run tests")
    return url


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--require-db",
        action="store_true",
        help="fail, instead of skipping the database tests, when PostgreSQL is unreachable (pnpm test, pnpm verify)",
    )


@pytest.fixture(autouse=True)
def _contract_exempt(request: pytest.FixtureRequest) -> Iterator[None]:
    Recorder.paused = request.node.get_closest_marker("contract_exempt") is not None
    yield
    Recorder.paused = False


# Every response the harness's apps sent during the run is checked against packages/contracts/openapi.json
# (DEC-007) when the session ends: a status the document does not declare, another content type, or a body
# that does not validate fails the run. tests/integration/test_contract_conformance.py drives every operation.
# With pytest-xdist (`-n`) each worker counts its own responses' problems and hands the counts to the controller,
# which decides the run: a worker's own exit status never reaches it. A worker whose responses were not checked (its
# check raised, or it went down without counts) fails the run too: a pass would claim more than the run showed.
#
# The check also runs the other way (API-08): every (operation, status) pair the document declares was answered by a
# response of some test, apart from STATUS_EXEMPTIONS (tests/openapi_contract.py). Each worker hands the pairs its
# responses answered to the controller with its counts. A run that selected part of the suite says nothing about the
# pairs it did not exercise, so this half runs only on a full run: the suite's own configuration (no -c, --rootdir, or
# -o of a setting that decides what is collected), no path named but the configured test paths, no option that
# narrows them (-k, -m, --deselect, --ignore, --last-failed, ...), nothing deselected, the database tests not skipped,
# every test passed, and every worker's responses checked. `pnpm test:api`, `pnpm verify` and CI's API
# job run the whole suite (tests/unit/test_contract_status_coverage.py keeps their commands so). The summary always
# says whether it ran, and why not.
CONTRACT_PROBLEMS = pytest.StashKey[list[str]]()
CONTRACT_UNCHECKED = pytest.StashKey[list[str]]()
_WORKER_PROBLEM_COUNTS = pytest.StashKey[dict[str, int]]()
_WORKERS_UNCHECKED = pytest.StashKey[list[str]]()
_WORKERS_DOWN = pytest.StashKey[set[str]]()


@dataclass(frozen=True)
class StatusCoverage:
    """The reverse check's outcome: why it did not run (``skipped``), or what it found."""

    declared: int = 0
    unanswered: tuple[str, ...] = ()  # each "METHOD /path -> status"
    stale: tuple[str, ...] = ()  # exemptions that do not apply: no reason, not declared, or answered
    skipped: str | None = None


CONTRACT_COVERAGE = pytest.StashKey[StatusCoverage]()
_WORKER_ANSWERED = pytest.StashKey[set[Pair]]()
# Why this run selects part of the suite or runs none of it (None: it runs all of it), decided by pytest_configure.
_NARROWED = pytest.StashKey[str | None]()
# How many tests this process deselected (-k, -m, --deselect, --last-failed, a plugin); with xdist, the workers'.
_DESELECTED = pytest.StashKey[int]()
# The database tests skipped because PostgreSQL was unavailable (the `database_url` fixture).
DATABASE_SKIPPED = pytest.StashKey[bool]()

# The options that narrow the configured test paths, or run no test, by their attribute on config.option.
_NARROWING_OPTIONS = (
    ("keyword", "-k"),
    ("markexpr", "-m"),
    ("deselect", "--deselect"),
    ("ignore", "--ignore"),
    ("ignore_glob", "--ignore-glob"),
    ("lf", "--last-failed"),
    ("stepwise", "--stepwise"),
    ("looponfail", "--looponfail"),
    ("collectonly", "--collect-only"),
    ("setuponly", "--setup-only"),
    ("setupplan", "--setup-plan"),
    ("showfixtures", "--fixtures"),
    ("show_fixtures_per_test", "--fixtures-per-test"),
)
# The options that replace the configuration that says what the suite is, or where its test paths are found: another
# configuration file (even the suite's own, named again) or another root.
_CONFIGURATION_OPTIONS = (("inifilename", "-c"), ("rootdir", "--rootdir"))
# The settings that decide which tests the configured paths hold. A run that overrides one (-o, also in PYTEST_ADDOPTS)
# collects what the suite's configuration does not say. Any other override decides nothing collected: --strict-markers,
# in the suite's addopts, is recorded as one (strict_markers).
_COLLECTION_SETTINGS = (
    "testpaths",
    "python_files",
    "python_classes",
    "python_functions",
    "norecursedirs",
    "collect_imported_tests",
)


def narrowed_selection(config: pytest.Config) -> str | None:
    """Why this run selects part of the suite or runs none of its tests, or None when it runs all of it: the suite's own
    configuration says what it collects (no -c, no --rootdir, no -o of a collection setting), the paths it collects are
    the configured test paths (none named, or exactly those, as pytest expands them), and no option narrows them."""
    replaced = next((flag for option, flag in _CONFIGURATION_OPTIONS if getattr(config.option, option, None)), None)
    if replaced:
        return replaced
    overridden = {entry.partition("=")[0] for entry in getattr(config.option, "override_ini", None) or ()}
    if setting := next((name for name in _COLLECTION_SETTINGS if name in overridden), None):
        return f"-o {setting}"
    collected = {Path(config.invocation_params.dir, arg).resolve() for arg in config.args}
    suite = {
        Path(config.rootpath, match).resolve()
        for pattern in config.getini("testpaths")
        for match in glob.glob(pattern, root_dir=config.rootpath, recursive=True)
    }
    if not suite or collected != suite:
        return "paths other than the configured testpaths"
    return next((flag for option, flag in _NARROWING_OPTIONS if getattr(config.option, option, None)), None)


# Python starts a full garbage collection inside whichever test makes the one object too many. It goes over everything that
# is alive and frees what the tests before left: up to three seconds of processor time, by which tests with a limit on
# theirs have failed. So here a full one runs between two tests, some twenty times in each worker of a whole run. The small
# collections, of what a test has just made, go on as usual: they take milliseconds.
_FULL_AFTER = 200  # collections of the second generation: about 1.5 million new objects
_full_at = 0  # how many of those there had been at the last full one


def pytest_configure(config: pytest.Config) -> None:
    config.stash[_NARROWED] = narrowed_selection(config)
    gc.set_threshold(*gc.get_threshold()[:2], 1_000_000)  # the third: none by itself


def pytest_runtest_logfinish() -> None:
    global _full_at
    # Counted from the start of the process. What ``gc.get_count`` says starts again at each full collection, and a test
    # or ``tests.cpu_budget`` can make one that goes over little.
    passed = gc.get_stats()[1]["collections"]
    if passed - _full_at >= _FULL_AFTER:
        gc.collect()
        _full_at = passed


def pytest_deselected(items: Sequence[pytest.Item]) -> None:
    if items:
        stash = items[0].config.stash
        stash[_DESELECTED] = stash.get(_DESELECTED, 0) + len(items)


def _contract_results(records: list[Any]) -> tuple[dict[str, int], set[Pair]]:
    """The contract problems of ``records``, with how many responses had each, and the declared pairs they answered."""
    if not records:
        return {}, set()
    contract = Contract()
    counts: dict[str, int] = {}
    for record in records:
        for problem in contract.conformance(record):
            counts[problem] = counts.get(problem, 0) + 1
    return counts, contract.answered(records)


def _status_coverage(session: pytest.Session, answered: set[Pair], unchecked: list[str]) -> StatusCoverage:
    """The reverse check, on a full run whose tests all passed; otherwise why it did not run."""
    stash = session.config.stash
    narrowed = stash.get(_NARROWED, "its selection was not recorded")
    deselected = stash.get(_DESELECTED, 0)
    if narrowed:
        skipped = f"the run selected part of the suite ({narrowed})"
    elif deselected:
        skipped = f"{deselected} {'test was' if deselected == 1 else 'tests were'} deselected"
    elif stash.get(DATABASE_SKIPPED, False):
        skipped = "the database tests did not run"
    elif session.exitstatus != pytest.ExitCode.OK:
        skipped = "not every test passed"
    elif unchecked:
        skipped = "the responses of a worker were not checked"
    else:
        contract = Contract()
        unanswered, stale = contract.coverage(answered, STATUS_EXEMPTIONS)
        return StatusCoverage(len(contract.declared()), tuple(unanswered), tuple(stale))
    return StatusCoverage(skipped=skipped)


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    workeroutput = getattr(session.config, "workeroutput", None)
    if workeroutput is not None:  # a pytest-xdist worker
        try:
            counts, answered = _contract_results(RECORDS)
            workeroutput["contract_problem_counts"] = counts
            workeroutput["contract_answered"] = [list(pair) for pair in sorted(answered)]
        except Exception as error:  # noqa: BLE001 - raised here, it would end only this worker's session, unseen
            workeroutput["contract_error"] = f"{type(error).__name__}: {error}"
        workeroutput["contract_deselected"] = session.config.stash.get(_DESELECTED, 0)
        workeroutput["contract_database_skipped"] = session.config.stash.get(DATABASE_SKIPPED, False)
        return
    counts, answered = _contract_results(RECORDS)
    for problem, count in session.config.stash.get(_WORKER_PROBLEM_COUNTS, {}).items():
        counts[problem] = counts.get(problem, 0) + count
    answered |= session.config.stash.get(_WORKER_ANSWERED, set())
    problems = [f"{problem} (x{count})" if count > 1 else problem for problem, count in sorted(counts.items())]
    unchecked = sorted(session.config.stash.get(_WORKERS_UNCHECKED, []))
    coverage = _status_coverage(session, answered, unchecked)
    session.config.stash[CONTRACT_PROBLEMS] = problems
    session.config.stash[CONTRACT_UNCHECKED] = unchecked
    session.config.stash[CONTRACT_COVERAGE] = coverage
    failed = problems or unchecked or coverage.unanswered or coverage.stale
    if failed and session.exitstatus == pytest.ExitCode.OK:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node: Any, error: object) -> None:
    """pytest-xdist, in the controller: keep a worker's contract problems and answered pairs for the run's own check,
    or why it has none, and what it deselected or skipped.

    A worker that stops early is reported down twice; its first report is taken. A crashed worker's replacement has an
    id of its own."""
    worker = node.gateway.id
    stash = node.config.stash
    down = stash.setdefault(_WORKERS_DOWN, set())
    if worker in down:
        return
    down.add(worker)
    output = getattr(node, "workeroutput", None) or {}
    # Each worker collects the whole selection and deselects the same tests: the largest count is the run's.
    stash[_DESELECTED] = max(stash.get(_DESELECTED, 0), output.get("contract_deselected", 0))
    if output.get("contract_database_skipped"):
        stash[DATABASE_SKIPPED] = True
    if "contract_problem_counts" in output:
        merged = stash.setdefault(_WORKER_PROBLEM_COUNTS, {})
        for problem, count in output["contract_problem_counts"].items():
            merged[problem] = merged.get(problem, 0) + count
        answered = stash.setdefault(_WORKER_ANSWERED, set())
        answered.update((method, template, status) for method, template, status in output.get("contract_answered", []))
        return
    if "contract_error" in output:
        reason = f"its check raised {output['contract_error']}"
    elif error is not None:
        reason = f"it went down before it checked them ({error})"
    else:
        reason = "it ended without checking them"
    node.config.stash.setdefault(_WORKERS_UNCHECKED, []).append(f"{worker}: {reason}")


def pytest_terminal_summary(terminalreporter: Any, exitstatus: int, config: pytest.Config) -> None:
    problems = config.stash.get(CONTRACT_PROBLEMS, [])
    if problems:
        terminalreporter.write_sep(
            "=", f"{len(problems)} responses differ from packages/contracts/openapi.json", red=True
        )
        for problem in problems:
            terminalreporter.write_line(problem)
    unchecked = config.stash.get(CONTRACT_UNCHECKED, [])
    if unchecked:
        workers = "worker" if len(unchecked) == 1 else "workers"
        terminalreporter.write_sep(
            "=",
            f"The responses of {len(unchecked)} {workers} were not checked against packages/contracts/openapi.json",
            red=True,
        )
        for line in unchecked:
            terminalreporter.write_line(line)
    coverage = config.stash.get(CONTRACT_COVERAGE, None)
    if coverage is not None:
        _report_coverage(terminalreporter, coverage)
    unavailable = [
        report
        for report in terminalreporter.stats.get("skipped", [])
        if DATABASE_UNAVAILABLE in str(getattr(report, "longrepr", ""))
    ]
    if unavailable:
        tests = "database test did not" if len(unavailable) == 1 else "database tests did not"
        terminalreporter.write_sep("=", f"{len(unavailable)} {tests} run: PostgreSQL is not available", red=True)
        terminalreporter.write_line(
            "This run says nothing about them. `pnpm test` and `pnpm verify` require the database (--require-db)."
        )


def _report_coverage(terminalreporter: Any, coverage: StatusCoverage) -> None:
    """One line when the reverse check passed or did not run; the pairs that failed it otherwise."""
    subject = "every (operation, status) pair of packages/contracts/openapi.json was answered by a test"
    if coverage.skipped:
        terminalreporter.write_line(f"Not checked that {subject}: {coverage.skipped}.")
        return
    if coverage.unanswered:
        pairs = "pair was" if len(coverage.unanswered) == 1 else "pairs were"
        terminalreporter.write_sep(
            "=",
            f"{len(coverage.unanswered)} (operation, status) {pairs} declared in packages/contracts/openapi.json "
            "but answered by no test",
            red=True,
        )
        for line in coverage.unanswered:
            terminalreporter.write_line(line)
        terminalreporter.write_line(
            "Add a test whose response answers each (tests/integration/test_contract_conformance.py drives each "
            "status across the operations that declare it), or drop a status that no code path answers from the "
            "route's errors(...). Exemptions, each with its reason: STATUS_EXEMPTIONS in tests/openapi_contract.py."
        )
    if coverage.stale:
        entries = "exemption does not apply" if len(coverage.stale) == 1 else "exemptions do not apply"
        terminalreporter.write_sep("=", f"{len(coverage.stale)} {entries} (tests/openapi_contract.py)", red=True)
        for line in coverage.stale:
            terminalreporter.write_line(line)
    if not (coverage.unanswered or coverage.stale):
        exempt = f", {len(STATUS_EXEMPTIONS)} exempt" if STATUS_EXEMPTIONS else ""
        terminalreporter.write_line(f"Checked that {subject}: {coverage.declared} pairs{exempt}.")


def _database_required(config: pytest.Config) -> bool:
    """True in CI, when TEST_DATABASE_URL is set, or with --require-db: database tests must run, not skip."""
    ci = os.environ.get("CI", "").strip().lower() not in ("", "0", "false")
    return ci or bool(os.environ.get("TEST_DATABASE_URL")) or bool(config.getoption("--require-db"))


DATABASE_UNAVAILABLE = "PostgreSQL is not available; start it with `pnpm db:up`."

# Roles belong to the whole server, but advisory locks, the migration runner's included, belong to one database. Test
# sessions that create and migrate their own databases at once (pytest-xdist workers on an empty server, as in CI)
# would each see no app_api role and race to create it. This lock, taken in the admin database they all connect to,
# lets one session migrate at a time; the key is the tests' own, not the migration runner's.
_SESSION_MIGRATION_LOCK = "SELECT pg_advisory_lock(hashtextextended('app_test_session_migrations', 0))"


def _drop_database(conn: psycopg.Connection[Any], name: str) -> None:
    """Drops a test's database with whatever is still connected to it.

    FORCE, and never ``pg_terminate_backend`` on each of its connections: that is refused an autovacuum worker, which
    may be there at any moment, where the tests' administrator is no superuser (Supabase's image).
    """
    conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture(scope="session")
def database_url(request: pytest.FixtureRequest) -> Iterator[str]:
    admin = _admin_url()
    name = f"app_test_{uuid.uuid4().hex[:10]}"
    url = urlunparse(urlparse(admin)._replace(path=f"/{name}"))
    try:
        conn = psycopg.connect(admin, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError as error:
        # Skipping is a local convenience only: in CI, with a configured database, or with --require-db,
        # an unreachable server must end the run, once, rather than let every database test skip (or fail).
        if _database_required(request.config):
            where = urlparse(admin)
            message = (
                f"PostgreSQL is not reachable for tests at {where.hostname}:{where.port or 5432}: {error}\n"
                "The database tests are required here (CI, TEST_DATABASE_URL, or --require-db). "
                "Start the local one with `pnpm db:up` (Docker), or set TEST_DATABASE_URL to a local server."
            )
            if hasattr(request.config, "workerinput"):
                # A pytest-xdist worker: the controller reads pytest.exit there as a keyboard interrupt and drops
                # the message. Stopping the session hands the message to the controller, which ends the run with it.
                request.session.shouldstop = message
                pytest.fail(message, pytrace=False)
            pytest.exit(message, returncode=2)
        request.config.stash[DATABASE_SKIPPED] = True  # the reverse contract check then cannot judge the run
        pytest.skip(DATABASE_UNAVAILABLE)
    with conn:
        conn.execute(_SESSION_MIGRATION_LOCK)  # released when this connection closes
        conn.execute(f'CREATE DATABASE "{name}"')
        try:
            migrations.migrate(url)
        except BaseException:
            _drop_database(conn, name)  # the teardown below runs only once the fixture has yielded
            raise
    yield url
    cleaner = _CLEANERS.pop(url, None)
    if cleaner is not None:
        cleaner.close()
    with psycopg.connect(admin, autocommit=True) as conn:
        _drop_database(conn, name)


# Tables in schema app whose rows a migration seeds and every test relies on: the cleanup keeps their rows. None in
# the template. A kept table must not reference an emptied one, or CASCADE empties it all the same.
KEEP_ROWS: tuple[str, ...] = ()

# Every other table in schema app, read from the catalog each time, so a module's new table is emptied without a
# list to maintain.
_APP_TABLES = "SELECT tablename::text FROM pg_tables WHERE schemaname = 'app' AND NOT tablename::text = ANY(%s::text[])"


def app_tables(conn: psycopg.Connection[Any]) -> list[str]:
    """The tables in schema app that the cleanup after each database test empties."""
    return sorted(str(name) for (name,) in conn.execute(_APP_TABLES, (list(KEEP_ROWS),)).fetchall())


# Sessions other than the cleaner's own that hold a lock on a table in schema app of this database.
_APP_LOCK_HOLDERS = """
SELECT DISTINCT lock.pid FROM pg_locks AS lock
JOIN pg_class AS rel ON rel.oid = lock.relation
JOIN pg_namespace AS ns ON ns.oid = rel.relnamespace
WHERE lock.granted AND lock.pid <> pg_backend_pid() AND ns.nspname = 'app'
  AND lock.database = (SELECT oid FROM pg_database WHERE datname = current_database())
ORDER BY lock.pid
"""


class TransactionLeftOpenError(RuntimeError):
    """The cleanup after a test found the tables locked by a transaction the test left open."""


class _Cleaner:
    """Empties the app tables after each database test, on one connection kept for the session's database.

    A test that leaves a transaction open, such as a request scope it began and never ended because it failed on the
    way, keeps locks that the TRUNCATE needs. The TRUNCATE waits for them at most ``lock_wait``: then the cleaner ends
    the sessions holding locks in schema app, empties the tables, and raises ``TransactionLeftOpenError``, an error at
    the teardown of the test that left it open. Without the bound the whole session waited for good, and nothing timed
    it out; without ending them, every later test's cleanup would wait on the same locks."""

    def __init__(self, url: str, *, lock_wait: str = "10s") -> None:
        self.url = url
        self.lock_wait = lock_wait
        self.conn: psycopg.Connection[Any] | None = None

    def clean(self) -> None:
        for attempt in (1, 2):
            if self.conn is None or self.conn.closed:
                self.conn = psycopg.connect(self.url, autocommit=True)
                self.conn.execute(sql.SQL("SET lock_timeout = {}").format(sql.Literal(self.lock_wait)))
            conn = self.conn
            try:
                self._empty(conn)
                return
            except psycopg.errors.LockNotAvailable as waited:
                holders = [pid for (pid,) in conn.execute(_APP_LOCK_HOLDERS).fetchall()]
                for pid in holders:
                    # The timeout makes the call wait until the session has ended and given its locks back.
                    conn.execute("SELECT pg_terminate_backend(%s, 5000)", (pid,))
                self._empty(conn)  # a second refusal reaches the test as it is
                raise TransactionLeftOpenError(
                    f"After this test, {len(holders)} session(s) still held locks on tables in schema app for more "
                    f"than {self.lock_wait}: a transaction the test left open, such as a request scope it began and "
                    "never ended. The cleanup ended them and emptied the tables. End every transaction a test opens, "
                    "even when it fails (see scoped() in tests/integration/test_request_scope.py)."
                ) from waited
            except psycopg.OperationalError:
                # A test may end every connection to its database (pg_terminate_backend): connect again, once.
                self.close()
                if attempt == 2:
                    raise

    @staticmethod
    def _empty(conn: psycopg.Connection[Any]) -> None:
        tables = app_tables(conn)
        if tables:
            # RESTART IDENTITY: app.audit_log numbers its rows, and each test starts from 1 again.
            names = sql.SQL(", ").join(sql.Identifier("app", table) for table in tables)
            conn.execute(sql.SQL("TRUNCATE {} RESTART IDENTITY CASCADE").format(names))

    def close(self) -> None:
        if self.conn is not None:
            self.conn.close()
            self.conn = None


_CLEANERS: dict[str, _Cleaner] = {}


@pytest.fixture
def db(database_url: str) -> Iterator[str]:
    yield database_url
    _CLEANERS.setdefault(database_url, _Cleaner(database_url)).clean()


def superuser_query(url: str, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    """Run ``sql`` as the test database's administrator: a superuser on plain PostgreSQL, and the non-superuser
    ``postgres`` (CREATEROLE, BYPASSRLS) on Supabase's image, so it can do no more than a migration role can."""
    with psycopg.connect(url, autocommit=True) as conn:
        cur = conn.execute(sql, params)  # type: ignore[arg-type]
        return cur.fetchall() if cur.description is not None else []


def require_superuser(url: str) -> None:
    """Skip a test that needs the administrator to be a superuser (to create or alter one)."""
    if superuser_query(url, "SELECT rolsuper FROM pg_roles WHERE rolname = current_user") != [(True,)]:
        pytest.skip("the test database's administrator is not a superuser (Supabase's image)")


def grant_to_administrator(url: str, role: str) -> None:
    """Let the administrator SET ROLE to ``role`` and use its privileges.

    A non-superuser that creates a role is given ADMIN on it but neither SET nor INHERIT, and cannot hand it
    relations or switch to it. The grant names both roles: ``TO CURRENT_USER`` crashes old Supabase images.
    """
    with psycopg.connect(url, autocommit=True) as conn:
        [(administrator,)] = conn.execute("SELECT current_user::text").fetchall()
        conn.execute(sql.SQL("GRANT {} TO {}").format(sql.Identifier(role), sql.Identifier(administrator)))


# ---------------------------------------------------------------------------
# Settings, container, and client
# ---------------------------------------------------------------------------


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "_env_file": None,
        "app_env": "test",
        "app_base_url": "http://localhost:3000",
        "database_url": "postgresql://unused:unused@127.0.0.1:1/unused",
        "billing_mode": "mock",  # pack:stripe
        "stripe_price_pro_monthly": PRICE_MONTHLY,  # pack:stripe
        "stripe_price_pro_yearly": PRICE_YEARLY,  # pack:stripe
        "stripe_product_pro": PRODUCT_PRO,  # pack:stripe
        "stripe_webhook_secret": TEST_STRIPE_WEBHOOK_SECRET,  # pack:stripe
        "llm_mode": "mock",  # pack:llm
        "websearch_mode": "mock",  # pack:websearch
        "scrape_mode": "mock",  # pack:scrape
        "scholar_mode": "mock",  # pack:scholar
        "connectors_mode": "mock",  # pack:connectors
        "email_mode": "mock",  # pack:resend
        "files_mode": "mock",  # pack:files
        "files_local_dir": str(TEST_FILES_DIR),  # pack:files
        "outgoing_webhooks_mode": "mock",  # pack:outgoing-webhooks
        "analytics_mode": "disabled",  # pack:posthog
        "error_reporting_mode": "disabled",  # pack:sentry
        "rerank_mode": "mock",  # pack:rerank
        "ocr_mode": "mock",  # pack:ocr
    }
    values.update(overrides)
    return load_settings(**values)


@dataclass
class Harness:
    container: Container
    client: TestClient
    verifier: TokenTableVerifier
    directory: StaticMembershipDirectory
    billing: InMemoryBillingProvider  # pack:stripe
    clock: FrozenClock
    analytics: RecordingAnalytics
    database_url: str

    def login(self, external_user_id: str, actor: str | None = None) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.verifier.issue(external_user_id, actor)}"}

    def context(self, external_user_id: str, org_id: str | None = None) -> TenantContext:
        """The context a route gets for this user, for a test that calls a use case or a tool without HTTP: the
        personal one, or that of the Clerk organization ``org_id``."""
        auth, identity = self.container.identity.auth, VerifiedIdentity(external_user_id)
        return auth.personal(identity) if org_id is None else auth.organization(identity, org_id)


@pytest.fixture
def make_harness(db: str) -> Iterator[Callable[..., Harness]]:
    created: list[Harness] = []

    def factory(settings_overrides: dict[str, Any] | None = None, **container_overrides: Any) -> Harness:
        # A scan stays as the files pack reads it, except in the tests that switch reading on.  # pack:ocr
        settings_overrides = {"ocr_mode": "disabled", **(settings_overrides or {})}  # pack:ocr
        settings = make_settings(database_url=db, **(settings_overrides or {}))
        verifier = TokenTableVerifier()
        directory = StaticMembershipDirectory()
        billing = InMemoryBillingProvider()  # pack:stripe
        clock = FrozenClock()
        analytics = RecordingAnalytics()
        overrides: dict[str, Any] = {
            "verifier": verifier,
            "directory": directory,
            "billing_provider": billing,  # pack:stripe
            "billing_webhook_verifier": StripeWebhookVerifier(TEST_STRIPE_WEBHOOK_SECRET),  # pack:stripe
            "clock": clock,
            "analytics": analytics,
            "llm_provider": MockLLMProvider(),  # pack:llm
            "search_engine": MockSearch(),  # pack:websearch
            "scholar_index": MockIndex(),  # pack:scholar
            "email_sender": MockEmailSender(),  # pack:resend
            "reranker": MockReranker(),  # pack:rerank
        }
        overrides.update(container_overrides)
        container = build_container(settings, **overrides)
        analytics.allowed = container.kernel.analytics_events
        app = create_app(container)
        app.add_middleware(Recorder, sink=RECORDS)  # outermost: sees every response, for the contract check below
        client = TestClient(app, raise_server_exceptions=False)
        harness = Harness(
            container=container,
            client=client,
            verifier=verifier,
            directory=directory,
            billing=billing,  # pack:stripe
            clock=clock,
            analytics=analytics,
            database_url=db,
        )
        created.append(harness)
        return harness

    yield factory
    for harness in created:
        harness.container.close()


@pytest.fixture
def harness(make_harness: Callable[..., Harness]) -> Harness:
    return make_harness()
