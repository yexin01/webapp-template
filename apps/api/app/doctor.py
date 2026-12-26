"""Setup checks that need no browser and no sign-in: ``app.cli check-config`` and ``app.cli diagnose``.

``check-config`` only loads the settings: no network, no database. ``diagnose`` runs the integration probes
the /integrations page runs, as a synthetic user, checks that an outbox insert policy allows each event type the
modules record in requests (DB-06), and prints an evidence block for ``dev-docs/evidence/`` (spec section 20). It
refuses production, and sends no test event to a provider unless asked. Nothing here prints a secret: settings
errors and probe summaries name variables, never values.
"""

from __future__ import annotations

import importlib
import logging
import pkgutil
import platform
import re
import shutil
import subprocess
import sys
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import TextIO

import psycopg

import app.modules
from app.bootstrap import Container, build_container
from app.kernel.diagnostics import (
    CheckResult,
    IntegrationInfo,
    IntegrationKey,
    IntegrationMode,
    IntegrationProbe,
    Outcome,
)
from app.kernel.errors import DomainError
from app.kernel.events import DomainEvent
from app.kernel.infrastructure.config import REPO_ROOT, AppEnv, ConfigError
from app.kernel.infrastructure.integrations import describe_database
from app.kernel.infrastructure.observability import NoopAnalytics, NoopErrorReporter, configure_logging
from app.kernel.infrastructure.posthog import describe_analytics  # pack:posthog
from app.kernel.infrastructure.sentry import describe_error_reporting, init_error_reporting  # pack:sentry
from app.kernel.infrastructure.store import OutboxInsertNotGrantedError, refused_outbox_event_types
from app.kernel.tenancy import ContextKind, TenantContext
from app.modules.billing.module import describe as describe_billing  # pack:stripe
from app.modules.connectors.module import describe as describe_connectors  # pack:connectors
from app.modules.diagnostics.service import run_probe
from app.modules.email.module import describe as describe_email  # pack:resend
from app.modules.files.module import describe as describe_files  # pack:files
from app.modules.identity.module import clerk_not_configured
from app.modules.identity.module import describe as describe_identity
from app.modules.llm.module import describe as describe_llm  # pack:llm
from app.modules.ocr.module import describe as describe_ocr  # pack:ocr
from app.modules.rerank.module import describe as describe_rerank  # pack:rerank
from app.modules.scholar.module import describe as describe_scholar  # pack:scholar
from app.modules.scholar.settings import production_needs as scholar_production_needs  # pack:scholar
from app.modules.scrape.module import describe as describe_scrape  # pack:scrape
from app.modules.websearch.module import describe as describe_websearch  # pack:websearch
from app.settings import Settings, load_settings

# One user for every command-line run: no row in the database, no account at any provider.
CLI_CONTEXT = TenantContext(
    user_id=uuid.uuid5(uuid.NAMESPACE_URL, "app.cli diagnose"),
    external_user_id="user_cli_diagnose",
    kind=ContextKind.PERSONAL,
)

# The checks that send a test event, and what each sends: run only with --send-test-events.
_TEST_EVENT_KEYS: dict[IntegrationKey, str] = {
    # Each telemetry adapter's check, and its test event.
    IntegrationKey.ANALYTICS: "one PostHog event",  # pack:posthog
    IntegrationKey.ERROR_REPORTING: "one Sentry issue",  # pack:sentry
}
_LABELS = {
    Outcome.PASSED: "PASS",
    Outcome.FAILED: "FAIL",
    Outcome.SKIPPED: "SKIPPED",
    Outcome.SENT: "SENT",
}
_MODE_LABELS = {IntegrationMode.MOCK: "mocked"}
# The optional telemetry integrations' manual steps: the key, the name, and what to confirm once its test event is sent.
_TELEMETRY_STEPS: tuple[tuple[IntegrationKey, str, str], ...] = (
    # Each telemetry adapter's.
    (IntegrationKey.ANALYTICS, "PostHog", "that integration_test_sent arrived under Activity"),  # pack:posthog
    (IntegrationKey.ERROR_REPORTING, "Sentry", "the event ID shown above in Issues"),  # pack:sentry
)


def _mode_label(mode: IntegrationMode) -> str:
    return _MODE_LABELS.get(mode, mode.value)


_NOT_SENT = "Not sent: run `pnpm check:setup --send-test-events` to send {what} to your {mode} project."
# What --send-test-events sends: one of each, from each of these integrations that is in sandbox mode.
_TEST_EVENTS = (
    "one PostHog event",  # pack:posthog
    "one Sentry issue",  # pack:sentry
    "one email to delivered@resend.dev",  # pack:resend
)
_IDENTITY_NOTE = (
    "The Clerk Backend API accepted the secret key for a membership read. The command line has no session, so "
    "no session token was verified: sign in and run the Clerk check on /integrations for that."
)
_PROBLEM_PREFIX = "Invalid configuration: "


def load(env_file: str | None) -> Settings:
    """The settings from the process environment and the repository ``.env``, or from ``env_file`` instead."""
    if env_file is None:
        return load_settings()
    if not Path(env_file).is_file():
        raise ConfigError(f"The env file {env_file} does not exist")
    return load_settings(_env_file=env_file)


def _problems(error: ConfigError) -> list[str]:
    """One entry per problem. The settings joins them with " | " or "; " before a variable name."""
    text = str(error).removeprefix(_PROBLEM_PREFIX)
    return [p for chunk in text.split(" | ") for p in re.split(r"; (?=[A-Z][A-Z0-9_]{2,}[ ,=])", chunk)]


def _report_config_error(error: ConfigError, err: TextIO) -> None:
    print("The configuration is not valid:", file=err)
    for problem in _problems(error):
        print(f"  - {problem}", file=err)
    print("Edit .env (see .env.example and docs/setup.md), then run this again.", file=err)


def _infos(settings: Settings) -> list[IntegrationInfo]:
    return [
        describe_database(settings),
        describe_identity(settings),
        describe_billing(settings),  # pack:stripe
        describe_email(settings),  # pack:resend
        describe_llm(settings),  # pack:llm
        describe_files(settings),  # pack:files
        describe_websearch(settings),  # pack:websearch
        describe_scrape(settings),  # pack:scrape
        describe_scholar(settings),  # pack:scholar
        describe_connectors(settings),  # pack:connectors
        describe_analytics(settings),  # pack:posthog
        describe_error_reporting(settings),  # pack:sentry
        describe_rerank(settings),  # pack:rerank
        describe_ocr(settings),  # pack:ocr
    ]


def check_config(env_file: str | None, out: TextIO | None = None, err: TextIO | None = None) -> int:
    """Validate the settings and print the environment and each integration's mode. Exit status 1 on error."""
    out, err = out or sys.stdout, err or sys.stderr
    try:
        settings = load(env_file)
    except ConfigError as exc:
        _report_config_error(exc, err)
        return 1
    print(f"APP_ENV={settings.app_env.value}", file=out)
    for info in _infos(settings):
        note = f" - {info.details[0]}" if info.key is IntegrationKey.IDENTITY else ""
        print(f"{info.name:<14} {info.mode.value}{note}", file=out)
    # Outgoing webhooks call no provider of yours, so they have a mode and no check.  # pack:outgoing-webhooks
    print(f"{'Webhooks':<14} {settings.outgoing_webhooks_mode.value}", file=out)  # pack:outgoing-webhooks
    if clerk_not_configured(settings):
        print(
            "Note: the Clerk keys are the placeholders from .env.example: sign-in is unavailable, and `pnpm dev` "
            "cannot load pages. Paste your Clerk development keys into .env (docs/setup.md#clerk).",
            file=out,
        )
    return 0


def _cli_result(result: CheckResult) -> CheckResult:
    if result.key is IntegrationKey.IDENTITY and result.outcome is Outcome.PASSED:
        return CheckResult(result.key, result.mode, result.outcome, _IDENTITY_NOTE, result.latency_ms)
    return result


def run_checks(probes: Sequence[IntegrationProbe], send_test_events: bool) -> list[CheckResult]:
    """Run every probe in catalog order. The checks that send a test event are run only when test events are wanted."""
    by_key = {p.info.key: p for p in probes}
    results: list[CheckResult] = []
    for key in IntegrationKey:
        probe = by_key.get(key)
        if probe is None:
            continue
        info = probe.info
        if (
            key in _TEST_EVENT_KEYS
            and not send_test_events
            and info.mode in (IntegrationMode.SANDBOX, IntegrationMode.LIVE)
        ):
            reason = _NOT_SENT.format(what=_TEST_EVENT_KEYS[key], mode=info.mode.value)
            results.append(CheckResult(key, info.mode, Outcome.SKIPPED, reason))
            continue
        results.append(_cli_result(run_probe(probe, CLI_CONTEXT)))
    return results


def _name(key: IntegrationKey, infos: dict[IntegrationKey, IntegrationInfo]) -> str:
    return infos[key].name if key in infos else key.value


def _evidence_status(result: CheckResult) -> str:
    if result.outcome is Outcome.PASSED:
        return "PASS"
    return "FAIL" if result.outcome is Outcome.FAILED else "NOT VERIFIED"


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _in_words(items: Sequence[str]) -> str:
    """``a``, ``a and b``, ``a, b and c``."""
    return f"{', '.join(items[:-1])} and {items[-1]}" if len(items) > 1 else "".join(items)


def _interpreter() -> str:
    """The interpreter the probes ran on, in full: a patch release changes what parts of the standard library answer,
    and CI pins one that an adopter's machine or a deployment need not run."""
    return f"{sys.version.split()[0]} ({platform.python_implementation()}, {sys.platform})"


def evidence_block(
    settings: Settings,
    results: Sequence[CheckResult],
    infos: dict[IntegrationKey, IntegrationInfo],
    *,
    commit: str,
    today: str,
    send_test_events: bool,
) -> str:
    """A spec section 20 record, from actual results only. Mock and skipped integrations are NOT VERIFIED."""
    contacted = [
        _name(r.key, infos)
        for r in results
        if r.outcome is not Outcome.SKIPPED and r.key is not IntegrationKey.DATABASE
    ]
    # As scripts/lib/verify-sandbox.mjs words it, also when no integration of the app has a test event.
    if not send_test_events:
        events = "none (run with --send-test-events to send them)"
    elif _TEST_EVENTS:
        events = f"{_in_words(_TEST_EVENTS)}, for each of them in sandbox mode"
    else:
        events = "none (no integration has a test event)"
    command = "pnpm check:setup --send-test-events" if send_test_events else "pnpm check:setup"
    lines = [
        f"## Evidence: integration diagnostics ({today})",
        "",
        "| Field | Value |",
        "|---|---|",
        "| Requirements | DEC-006, TEST-04 (integration verification) |",
        f"| Date | {today} |",
        f"| Commit | {commit} |",
        f"| Environment | APP_ENV={settings.app_env.value}; API Python {_interpreter()} |",
        f"| Command | `{command}` (`python -m app.cli diagnose`) |",
        f"| Providers contacted | {', '.join(contacted) or 'none'} |",
        f"| Test events sent | {events} |",
        "",
        "| Integration | Integration mode | Outcome | Status | Result |",
        "|---|---|---|---|---|",
    ]
    for r in results:
        result = _cell(r.summary + (f" Reference: {r.reference}." if r.reference else ""))
        outcome = "SENT (unconfirmed)" if r.outcome is Outcome.SENT else _LABELS[r.outcome]
        row = (_name(r.key, infos), _mode_label(r.mode), outcome, _evidence_status(r), result)
        lines.append("| " + " | ".join(row) + " |")
    lines += [
        "",
        "Limitations: `mocked` and disabled integrations were not contacted and stay NOT VERIFIED; "
        "a `sandbox` pass proves connectivity with test credentials only (TEST-04); `local` is a PostgreSQL "
        "server on this machine. "
        "Sentry's SDK does not confirm delivery. "  # pack:sentry
        "The Clerk row verified no session token. "
        "The command ran as a synthetic user, so no tenant data was read or written. "
        "No secrets, tokens, or personal data are recorded here.",
    ]
    return "\n".join(lines)


def manual_steps(
    settings: Settings, results: Sequence[CheckResult], *, send_test_events: bool, checks_failed: bool = False
) -> list[str]:
    """What only a person can still do, from what was skipped or failed and from what no API can check.

    ``checks_failed``: a check besides the integrations' failed (the outbox insert policies)."""
    by_key = {r.key: r for r in results}
    steps: list[str] = []

    def failed(key: IntegrationKey) -> bool:
        return key in by_key and by_key[key].outcome is Outcome.FAILED

    def mode(key: IntegrationKey) -> IntegrationMode | None:
        return by_key[key].mode if key in by_key else None

    if failed(IntegrationKey.DATABASE):
        steps.append(
            "Database: start it and apply the migrations (`pnpm db:up`, then `pnpm db:migrate`), "
            "or fix DATABASE_URL in .env."
        )
    if clerk_not_configured(settings):
        steps.append(
            "Clerk: create a free development instance at https://dashboard.clerk.com, enable Organizations with "
            "Membership optional (Personal accounts), and paste its publishable and secret keys into "
            "NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY and CLERK_SECRET_KEY in .env (docs/setup.md#clerk)."
        )
    else:
        steps.append(
            "Clerk (not checkable by API): Organizations enabled with Membership optional (Personal accounts) in the "
            "dashboard (docs/setup.md#clerk), and CLERK_AUTHORIZED_PARTIES listing every origin that serves the web "
            "app. Then sign in and select 'Run all server checks' on /integrations, which also verifies session "
            "tokens."
        )
        if settings.clerk_webhook_signing_secret is None:
            steps.append(
                "Clerk membership webhook (optional, recommended): add the endpoint "
                "<your-api-host>/api/v1/webhooks/clerk in the Clerk dashboard and put its signing secret in "
                "CLERK_WEBHOOK_SIGNING_SECRET."
            )
    # pack:stripe:start
    if mode(IntegrationKey.BILLING) is IntegrationMode.MOCK:
        steps.append(
            "Stripe: create a sandbox, put its sk_test_ key in STRIPE_SECRET_KEY, run "
            "`pnpm setup:stripe --currency usd --monthly 900 --yearly 9000`, and paste the lines it prints into .env "
            "(it sets BILLING_MODE=sandbox)."
        )
    elif mode(IntegrationKey.BILLING) is not None:
        steps.append(
            "Stripe (dashboard only): save the Customer Portal (payment methods, invoices, cancel at period end, "
            "switch between the two Pro prices), and under Billing > Revenue recovery > Retries choose to cancel or "
            "mark unpaid when all retries fail. Webhooks: `pnpm dev` forwards them through the Stripe CLI; a deployed "
            "environment needs the endpoint <your-api-host>/api/v1/webhooks/stripe (payload format Snapshot) and its "
            "own signing secret in STRIPE_WEBHOOK_SECRET."
        )
    # pack:stripe:end
    # pack:llm:start
    if mode(IntegrationKey.LLM) is IntegrationMode.MOCK:
        steps.append(
            "LLM provider: set LLM_MODE=sandbox, LLM_PROVIDER, LLM_API_KEY and LLM_MODEL in .env, and set a spending "
            "limit at the provider."
        )
    elif mode(IntegrationKey.LLM) is not None:
        steps.append("LLM provider: set a spending limit at the provider (not checkable by API).")
    # pack:llm:end
    # pack:websearch:start
    if mode(IntegrationKey.WEB_SEARCH) is IntegrationMode.MOCK:
        steps.append(
            "Web search (optional): get an API key from Tavily (https://tavily.com), Brave "
            "(https://api-dashboard.search.brave.com) or Exa (https://exa.ai), then set WEBSEARCH_MODE=sandbox, "
            "WEBSEARCH_PROVIDER and WEBSEARCH_API_KEY in .env (docs/features/websearch.md)."
        )
    elif mode(IntegrationKey.WEB_SEARCH) in (IntegrationMode.SANDBOX, IntegrationMode.LIVE):
        steps.append("Web search: set a usage limit at the provider (not checkable by API).")
    # pack:websearch:end
    # pack:scrape:start
    scrape_mode = mode(IntegrationKey.SCRAPE)
    if scrape_mode is IntegrationMode.MOCK:
        steps.append(
            "Web pages (optional): set SCRAPE_MODE=sandbox to read real pages with the API's own fetcher, which needs "
            "no account; a page that needs JavaScript also needs SCRAPE_PROVIDER=firecrawl and SCRAPE_API_KEY."
        )
    elif scrape_mode not in (None, IntegrationMode.DISABLED) and settings.scrape_provider == "firecrawl":
        steps.append("Firecrawl: watch the account's credits in its dashboard (not checkable beyond the key).")
    # pack:scrape:end
    # pack:rerank:start
    rerank_mode = mode(IntegrationKey.RERANK)
    if rerank_mode is IntegrationMode.MOCK:
        steps.append(
            "Reranking (optional): get an API key from Cohere, Voyage or Jina, or run a reranker of your own, then "
            "set RERANK_MODE=sandbox, RERANK_PROVIDER and RERANK_API_KEY (for a server of your own, RERANK_BASE_URL) "
            "in .env (docs/features/rerank.md)."
        )
    elif rerank_mode in (IntegrationMode.SANDBOX, IntegrationMode.LIVE) and settings.rerank_provider != "compatible":
        steps.append("Reranking: set a usage limit at the provider (not checkable by API).")
    # pack:rerank:end
    # pack:ocr:start
    ocr_mode = mode(IntegrationKey.OCR)
    if ocr_mode is IntegrationMode.MOCK:
        steps.append(
            "Reading scans (optional): get an API key from Mistral (https://console.mistral.ai), then set "
            "OCR_MODE=sandbox and OCR_API_KEY in .env (docs/features/ocr.md). What users upload as a scan or a "
            "picture is then sent to Mistral."
        )
    elif ocr_mode in (IntegrationMode.SANDBOX, IntegrationMode.LIVE):
        steps.append("Reading scans: set a spending limit at Mistral (not checkable by API).")
    # pack:ocr:end
    # pack:scholar:start
    scholar_mode = mode(IntegrationKey.SCHOLAR)
    if scholar_mode is IntegrationMode.MOCK:
        steps.append(
            "Scholarly works (optional): set SCHOLAR_MODE=sandbox and SCHOLAR_PROVIDER (openalex, crossref or "
            "semantic_scholar) in .env to search a real index, which needs no account (docs/features/scholar.md)."
        )
    elif scholar_mode is IntegrationMode.SANDBOX:
        # What production will refuse to start without, said while there is time.
        steps += [f"Scholarly works, before production: {need}." for need in scholar_production_needs(settings)]
    # pack:scholar:end
    # pack:connectors:start
    if mode(IntegrationKey.CONNECTORS) is IntegrationMode.MOCK:
        steps.append(
            "Tools of other systems (optional): name a server and the tools the assistant may use of it in "
            "CONNECTORS_SERVERS, then set CONNECTORS_MODE=sandbox in .env (docs/features/connectors.md)."
        )
    # pack:connectors:end
    # pack:resend:start
    email_mode = mode(IntegrationKey.EMAIL)
    if email_mode is IntegrationMode.MOCK:
        steps.append(
            "Resend (email, optional): create an account at https://resend.com, add and verify your sending domain "
            "under Domains, create an API key, then set EMAIL_MODE=sandbox, RESEND_API_KEY and EMAIL_FROM in .env "
            "(docs/setup.md#resend)."
        )
    elif email_mode in (None, IntegrationMode.DISABLED):
        pass  # turned off on purpose: nothing to set up
    elif not send_test_events:
        steps.append(
            "Resend: run `pnpm check:setup --send-test-events` to send one email to delivered@resend.dev, then find "
            "it under Emails in the Resend dashboard."
        )
    else:
        steps.append(
            "Resend: find the test email under Emails in the Resend dashboard (its ID is the reference above)."
        )
    # pack:resend:end
    # pack:files:start
    files_mode = mode(IntegrationKey.FILES)
    if files_mode is IntegrationMode.MOCK:
        steps.append(
            "File store (optional): create a private bucket at an S3-compatible store (Cloudflare R2, AWS S3, "
            "Supabase Storage), allow PUT from your web origin in its CORS rules (R2 and AWS; .env.example says what "
            "the others have), then set FILES_MODE=sandbox, FILES_S3_ENDPOINT, FILES_S3_REGION, FILES_S3_BUCKET, "
            "FILES_S3_ACCESS_KEY_ID and FILES_S3_SECRET_ACCESS_KEY in .env (docs/features/files.md)."
        )
    elif files_mode not in (None, IntegrationMode.DISABLED):
        steps.append(
            "File store: keep the bucket private, and on R2 or AWS allow PUT from your web origin only in its CORS "
            "rules."
        )
    # pack:files:end
    for key, name, what in _TELEMETRY_STEPS:
        key_mode = mode(key)
        if key_mode in (IntegrationMode.DISABLED, IntegrationMode.MOCK):
            steps.append(
                f"{name} (optional): set its mode to sandbox with its key or DSN in .env "
                "(docs/setup.md#part-2-sandbox-accounts-and-keys)."
            )
        elif key_mode is not None and not send_test_events:
            steps.append(
                f"{name}: run `pnpm check:setup --send-test-events` to send the test event, then confirm {what}."
            )
        elif key_mode is not None:
            steps.append(f"{name}: confirm {what}, and that no emails, tokens, or query strings were captured.")
    if checks_failed or any(r.outcome is Outcome.FAILED for r in results):
        steps.append("Fix the FAIL lines above (each says why), then run `pnpm check:setup` again.")
    steps.append(
        "To keep this result as evidence (spec section 20), paste the block above into a new file under "
        "dev-docs/evidence/. Skipped and mocked lines stay NOT VERIFIED until they run in sandbox mode and pass."
    )
    return steps


# -- The outbox insert policies (DB-06; decided by the owner on 2026-12-16) -------------------------------------------

# Event types only system work records, and where. A request may not append them, so no app_api outbox insert policy
# lists them: a request that could append identity.user_deleted could have that event's handlers act on another user.
# A module that records a type only in system work (a webhook, a job, an event handler) lists it here. Every other type
# a module's events declare needs a policy, which `pnpm new:module` writes into the module's migration.
WORKER_EVENT_TYPES: Mapping[str, str] = MappingProxyType(
    {
        "identity.user_deleted": "the Clerk webhook (IdentityWebhookService._apply)",
        "billing.entitlement_changed": "synchronization and reconciliation (BillingService._store)",  # pack:stripe
        "files.file_ready": "the extraction handler (FileService.extract)",  # pack:files
        "files.file_failed": "the extraction handler and the job sweep-files (FileService)",  # pack:files
        "rag.passages_stored": "the ingestion handlers and the job reindex-knowledge",  # pack:rag
        "rag.document_ready": "the embedding handler (Ingestion.embed)",  # pack:rag
        "rag.document_failed": "the ingestion handlers and the job reindex-knowledge",  # pack:rag
    }
)

# The policy as scripts/templates/module/migration.sql.tmpl writes it; tests/unit/test_doctor.py holds the two together.
_OUTBOX_POLICY = """\
CREATE POLICY {module}_outbox_api_insert ON app.outbox FOR INSERT TO app_api
  WITH CHECK (
    (SELECT app.ctx_user_id()) IS NOT NULL AND status = 'pending' AND attempts = 0
    AND event_type IN ({event_types})
  );"""
# A type no module can declare, which the table's CHECK accepts: a module's name has no two underscores in a row
# (scripts/new-module.mjs). The check appends it too. If a policy allows it, the policies do not list the types a
# request may append, and allowing the modules' types then says nothing about the policies a release brings.
UNDECLARED_EVENT_TYPE = "doctor__undeclared.event"
_POLICY_CHECK_FAILED = "Could not check the outbox insert policies"
_DISCOVERY_FAILED = (
    "Could not find the event types the modules declare: importing the packages under app.modules raised {kind}. "
    "`cd apps/api && uv run pytest tests/architecture/test_events.py` shows where."
)
_TYPES_NOT_LISTED = (
    "Not checked: a request may append here an event type no module declares, so this database's outbox insert "
    "policies do not list the types a request may append, and the check cannot tell which ones the release allows. "
    "Either migration 20261212000100 is not applied here (migrate this database with the release's migrations, "
    "`pnpm db:migrate`, and run the check again), or a policy allows types it does not list."
)
_INSERT_NOT_GRANTED = (
    "app_api may not insert into app.outbox at all: PostgreSQL refused its privilege, not a policy, so a request that "
    "records an event fails whatever the policies allow (a dump restored without its privileges, for example). Grant "
    "it again as migration 20261014000002 does: GRANT INSERT ON app.outbox TO app_api;"
)
_POLICY_FIX = (
    "The fix: a migration with the policy each module lacks, as `pnpm new:module` writes it, applied before the "
    "release that records these types:"
)
_POLICY_FIX_NOTES = (
    "A module generated before migration 20261212000100 needs its policy before that migration: its creates fail "
    "once that migration is applied. On a database that has not applied it yet, give the policy's migration a version "
    'that sorts before 20261212000100, or deploy it first (docs/operations.md, "Migration 20261212000100: narrower '
    'runtime privileges"). On one that has, as here, the runner refuses a version before the latest applied one: '
    "give it a later version (the module's creates fail until it is applied), or recreate a local database "
    "(`pnpm db:reset`), which applies every migration in order.",
    "A module that has its policy already: add the types to its list instead (ALTER POLICY ... WITH CHECK, keeping "
    "the types it lists).",
    "A type that only system work records needs no policy: list it in WORKER_EVENT_TYPES in apps/api/app/doctor.py.",
    "Checked as a user acting for themselves, outside any organization: a policy that allows a type only in an "
    "organization is reported too. Keep such a policy, and check it by hand.",
)


def declared_event_types() -> dict[str, str]:
    """The event type of every DomainEvent a module defines, with that module (its package under ``app.modules``).

    Every module is imported first, so an event that no other code imports yet is found too."""
    for info in pkgutil.walk_packages(app.modules.__path__, "app.modules."):
        importlib.import_module(info.name)
    found: dict[str, str] = {}
    pending: list[type[DomainEvent]] = [DomainEvent]
    while pending:
        for event in pending.pop().__subclasses__():
            pending.append(event)
            event_type = getattr(event, "event_type", None)
            if event.__module__.startswith("app.modules.") and isinstance(event_type, str):
                found[event_type] = event.__module__.split(".")[2]
    return found


def request_event_types(declared: Mapping[str, str] | None = None) -> dict[str, str]:
    """The declared event types (``declared_event_types()`` unless given) that requests record: all but
    WORKER_EVENT_TYPES. An app_api outbox insert policy must list each."""
    declared = declared_event_types() if declared is None else declared
    return {event_type: module for event_type, module in declared.items() if event_type not in WORKER_EVENT_TYPES}


def outbox_policy_fix(module: str, event_types: Iterable[str]) -> str:
    """The outbox insert policy that lets a request of ``module`` append ``event_types``, as the module template
    writes it."""
    listed = ", ".join("'" + event_type.replace("'", "''") + "'" for event_type in event_types)
    return _OUTBOX_POLICY.format(module=module, event_types=listed)


@dataclass(frozen=True, slots=True)
class OutboxPolicyCheck:
    """What ``check_outbox_policies`` found. ``refused`` maps each module to the event types it records in requests
    that no app_api outbox insert policy allows; both sorted."""

    outcome: Outcome
    summary: str
    refused: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    def policies(self) -> list[str]:
        """The fix: the policy each module of ``refused`` lacks."""
        return [outbox_policy_fix(module, event_types) for module, event_types in self.refused.items()]


def _event_types(count: int) -> str:
    return f"{count} event type" if count == 1 else f"{count} event types"


def check_outbox_policies(container: Container, declared: Mapping[str, str] | None = None) -> OutboxPolicyCheck:
    """Whether an app_api outbox insert policy allows each event type the modules record in requests.

    It asks the database what a request asks: in a transaction of the request role, for the command line's synthetic
    user (``CLI_CONTEXT``, acting for themselves), it appends one event of each type, and one of
    ``UNDECLARED_EVENT_TYPE``, each in a savepoint that is always rolled back (``refused_outbox_event_types``). It
    reads no catalog, and keeps nothing. If the undeclared type is allowed too, the policies list no types: it cannot
    tell, and says so (``SKIPPED``) rather than pass.
    """
    try:
        request_types = request_event_types(declared)
    except Exception as error:  # noqa: BLE001 - a module that fails to import must not stop the rest of the report
        return OutboxPolicyCheck(Outcome.FAILED, _DISCOVERY_FAILED.format(kind=type(error).__name__))
    if not request_types:
        return OutboxPolicyCheck(Outcome.PASSED, "No module records an event in requests: no policy is needed.")
    try:
        with container.kernel.transactions(lambda conn: conn).as_tenant(CLI_CONTEXT) as tx:
            refused = refused_outbox_event_types(tx.repo, [*request_types, UNDECLARED_EVENT_TYPE])
    except DomainError as error:
        return OutboxPolicyCheck(Outcome.FAILED, f"{_POLICY_CHECK_FAILED}: {error.public_message}")
    except OutboxInsertNotGrantedError:
        return OutboxPolicyCheck(Outcome.FAILED, _INSERT_NOT_GRANTED)
    except psycopg.Error as error:  # its message can name the server: the kind of error only
        return OutboxPolicyCheck(Outcome.FAILED, f"{_POLICY_CHECK_FAILED} ({type(error).__name__}).")
    if UNDECLARED_EVENT_TYPE not in refused:
        return OutboxPolicyCheck(Outcome.SKIPPED, _TYPES_NOT_LISTED)
    refused = [event_type for event_type in refused if event_type != UNDECLARED_EVENT_TYPE]
    if not refused:
        return OutboxPolicyCheck(
            Outcome.PASSED,
            "An app_api outbox insert policy allows each event type the modules record in requests: "
            + ", ".join(sorted(request_types))
            + ".",
        )
    by_module: dict[str, list[str]] = {}
    for event_type in refused:
        by_module.setdefault(request_types[event_type], []).append(event_type)
    grouped = {module: tuple(sorted(event_types)) for module, event_types in sorted(by_module.items())}
    listing = "; ".join(f"{', '.join(event_types)} (module {module})" for module, event_types in grouped.items())
    return OutboxPolicyCheck(
        Outcome.FAILED,
        f"No app_api outbox insert policy allows {_event_types(len(refused))} the modules record in requests, so a "
        f"request that records one fails: {listing}.",
        grouped,
    )


def _outbox_policies(container: Container, results: Sequence[CheckResult]) -> OutboxPolicyCheck:
    """The outbox policy check, once the database check has passed: before, it could only fail the same way."""
    if not any(r.key is IntegrationKey.DATABASE and r.outcome is Outcome.PASSED for r in results):
        return OutboxPolicyCheck(Outcome.SKIPPED, "Not checked: it needs the database check above to pass.")
    return check_outbox_policies(container)


def _print_outbox_policies(check: OutboxPolicyCheck, out: TextIO) -> None:
    indent = " " * 11
    print("Outbox insert policies:\n", file=out)
    print(f"  {_LABELS[check.outcome]:<8} {check.summary}", file=out)
    if check.refused:
        print(f"{indent}{_POLICY_FIX}", file=out)
        for policy in check.policies():
            print(file=out)
            for line in policy.splitlines():
                print(f"{indent}  {line}", file=out)
        print(file=out)
        for note in _POLICY_FIX_NOTES:
            print(f"{indent}{note}", file=out)
    print(file=out)


def _commit(root: Path | None) -> str:
    git = shutil.which("git")
    if git is None or root is None:
        return "unknown"
    try:
        sha = subprocess.run(  # noqa: S603 - fixed arguments
            [git, "rev-parse", "--short", "HEAD"], cwd=root, capture_output=True, text=True, timeout=5, check=True
        ).stdout.strip()
        dirty = subprocess.run(  # noqa: S603 - fixed arguments
            [git, "status", "--porcelain"], cwd=root, capture_output=True, text=True, timeout=5, check=True
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return f"{sha} (uncommitted changes)" if dirty else sha


def run_diagnose(
    container: Container,
    *,
    send_test_events: bool,
    out: TextIO,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    commit: Callable[[], str] = lambda: _commit(REPO_ROOT),
) -> int:
    """Run the container's probes and the outbox policy check, and print the results, an evidence block, and the
    manual steps still needed."""
    settings = container.settings
    with _quiet_logs():
        results = run_checks(container.probes, send_test_events)
        policies = _outbox_policies(container, results)
    infos = {probe.info.key: probe.info for probe in container.probes}
    print(f"Integration checks, APP_ENV={settings.app_env.value}:\n", file=out)
    for r in results:
        print(f"  {_LABELS[r.outcome]:<8} {_name(r.key, infos):<14} {_mode_label(r.mode):<9} {r.summary}", file=out)
        if r.error_code:
            print(f"{'':<34}error code: {r.error_code}", file=out)
        if r.reference:
            print(f"{'':<34}reference: {r.reference}", file=out)
    print(file=out)
    _print_outbox_policies(policies, out)
    print(
        evidence_block(
            settings,
            results,
            infos,
            commit=commit(),
            today=now().date().isoformat(),
            send_test_events=send_test_events,
        ),
        file=out,
    )
    print("\nManual steps still needed:", file=out)
    policies_failed = policies.outcome is Outcome.FAILED
    steps = manual_steps(settings, results, send_test_events=send_test_events, checks_failed=policies_failed)
    for number, step in enumerate(steps, start=1):
        print(f"  {number}. {step}", file=out)
    return 1 if policies_failed or any(r.outcome is Outcome.FAILED for r in results) else 0


@contextmanager
def _quiet_logs() -> Iterator[None]:
    """Log records of the probes' libraries (a failed connection names its host) stay out of the output."""
    root = logging.getLogger()
    handler = logging.NullHandler()
    root.addHandler(handler)
    try:
        yield
    finally:
        root.removeHandler(handler)


def diagnose(env_file: str | None, send_test_events: bool, out: TextIO | None = None, err: TextIO | None = None) -> int:
    """Load the settings, build the container, and run ``run_diagnose``.

    Exit status 0 when no check failed, 1 when one did or the configuration is invalid, 2 when refused.
    Without ``send_test_events`` the container gets no-op analytics and error-reporting adapters, so no check
    sends an analytics event or an error report.
    """
    out, err = out or sys.stdout, err or sys.stderr
    try:
        settings = load(env_file)
    except ConfigError as exc:
        _report_config_error(exc, err)
        return 1
    if settings.app_env is AppEnv.PRODUCTION:
        print(
            "Refusing to run diagnostics with APP_ENV=production (ENV-01). Use the /integrations page there, "
            "and never run this against production credentials.",
            file=err,
        )
        return 2
    if send_test_events:
        configure_logging(settings.log_level)
        init_error_reporting(settings)  # pack:sentry
        container = build_container(settings)
    else:
        container = build_container(
            settings,
            analytics=NoopAnalytics(),
            error_reporter=NoopErrorReporter(),
            # pack:resend:start
            # The Resend check reads the sending domain without sending an email.
            email_test_sends=False,
            # pack:resend:end
        )
    try:
        return run_diagnose(container, send_test_events=send_test_events, out=out)
    finally:
        container.close()
