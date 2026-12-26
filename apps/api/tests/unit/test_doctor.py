"""``app.cli check-config`` and the pure parts of ``app.cli diagnose`` (no database, no network)."""

from __future__ import annotations

import base64
import io
import os
import platform
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app import cli, doctor
from app.kernel.diagnostics import (
    CheckResult,
    IntegrationInfo,
    IntegrationKey,
    IntegrationMode,
    Outcome,
    Verdict,
)
from app.kernel.errors import DependencyUnavailableError
from app.kernel.infrastructure.config import REPO_ROOT, AppEnv, ConfigError, Mode
from tests.conftest import make_settings

assert REPO_ROOT is not None
ENV_EXAMPLE = REPO_ROOT / ".env.example"
# Assembled at runtime so secret scanners do not flag them.
STRIPE_KEY = "sk_" + "test_" + "x" * 30  # pack:stripe
CLERK_WEBHOOK_SECRET = "whsec_" + "w" * 30
PUBLISHABLE = "pk_test_" + base64.b64encode(b"example.clerk.accounts.dev$").decode()


@pytest.fixture(name="env_file")
def env_file_fixture(tmp_path: Path) -> Callable[[str], str]:
    def write(text: str) -> str:
        path = tmp_path / "env"
        path.write_text(text, encoding="utf-8")
        return str(path)

    return write


def example_with(env_file: Callable[[str], str], **replacements: str) -> str:
    """The shipped .env.example with some variables replaced."""
    lines = []
    for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        name = line.split("=", 1)[0]
        lines.append(f"{name}={replacements[name]}" if name in replacements and not line.startswith("#") else line)
    return env_file("\n".join(lines) + "\n")


def run(function: Callable[..., int], *args: Any) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    status = function(*args, out, err)
    return status, out.getvalue(), err.getvalue()


# --- check-config -----------------------------------------------------------------------------


def test_the_shipped_env_example_is_valid_and_reports_clerk_as_not_configured() -> None:
    status, out, err = run(doctor.check_config, str(ENV_EXAMPLE))
    assert (status, err) == (0, "")
    assert "APP_ENV=local" in out
    for name in (
        "PostgreSQL",
        "Clerk",
        "Stripe",  # pack:stripe
        "LLM provider",  # pack:llm
        "Web search",  # pack:websearch
        "Scholarly works",  # pack:scholar
        "PostHog",  # pack:posthog
        "Sentry",  # pack:sentry
        "Reranking",  # pack:rerank
        "Reading scans",  # pack:ocr
    ):
        assert name in out
    assert "Clerk          mock - Not configured" in out
    assert "placeholders" in out
    assert "(docs/setup.md#clerk)" in out


def test_every_integration_has_its_line() -> None:
    assert {info.key for info in doctor._infos(make_settings())} == set(IntegrationKey)


def test_every_mode_of_its_own_shows_in_the_report(env_file: Callable[[str], str]) -> None:
    """A pack with a ``..._MODE`` of its own is read at once from what is printed: switching it changes the report."""
    modes = [name.upper() for name, field in type(make_settings()).model_fields.items() if field.annotation is Mode]
    for name in modes:
        reports = [run(doctor.check_config, example_with(env_file, **{name: mode}))[1] for mode in ("mock", "disabled")]
        assert reports[0] != reports[1], name


def test_the_shipped_placeholder_pair_cannot_start_in_production(env_file: Callable[[str], str]) -> None:
    status, _, err = run(doctor.check_config, example_with(env_file, APP_ENV="production"))
    assert status == 1
    assert "  - NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY must be a live key when APP_ENV=production" in err
    assert "  - CLERK_SECRET_KEY must be a live key when APP_ENV=production" in err


def test_real_clerk_keys_are_not_reported_as_placeholders(env_file: Callable[[str], str]) -> None:
    path = example_with(
        env_file,
        NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY=PUBLISHABLE,
        CLERK_SECRET_KEY="sk_" + "test_" + "c" * 30,
    )
    status, out, _ = run(doctor.check_config, path)
    assert status == 0
    assert "Clerk          sandbox" in out
    assert "placeholders" not in out


def test_the_old_placeholder_pair_is_refused_without_a_traceback(env_file: Callable[[str], str]) -> None:
    path = example_with(env_file, NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY="pk_test_replace_me")
    status, out, err = run(doctor.check_config, path)
    assert status == 1
    assert out == ""
    assert "  - NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY is still the .env.example placeholder" in err
    assert "Traceback" not in err
    assert "docs/setup.md" in err


def test_each_problem_of_a_deployment_is_on_its_own_line_and_names_variables_only(
    env_file: Callable[[str], str],
) -> None:
    path = example_with(env_file, APP_ENV="production", CLERK_SECRET_KEY="sk_" + "test_" + "z" * 30)
    status, _, err = run(doctor.check_config, path)
    assert status == 1
    problem_lines = [line for line in err.splitlines() if line.startswith("  - ")]
    for name in ("APP_BASE_URL", "NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY", "CLERK_SECRET_KEY"):
        assert any(line.startswith(f"  - {name}") for line in problem_lines), name
    assert all("; " not in line for line in problem_lines)
    assert "z" * 30 not in err


def test_a_missing_env_file_is_reported(tmp_path: Path) -> None:
    status, _, err = run(doctor.check_config, str(tmp_path / "missing"))
    assert status == 1
    assert "does not exist" in err


def test_the_command_is_wired_into_the_cli(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["check-config", "--env-file", str(ENV_EXAMPLE)]) == 0
    assert "APP_ENV=local" in capsys.readouterr().out


def test_problems_split_on_variable_names_not_on_sentences() -> None:
    error = ConfigError(
        "Invalid configuration: A_VAR is a live key; live keys are only allowed when APP_ENV=production; "
        "B_VAR is required | C_VAR must be set"
    )
    assert doctor._problems(error) == [
        "A_VAR is a live key; live keys are only allowed when APP_ENV=production",
        "B_VAR is required",
        "C_VAR must be set",
    ]


# --- diagnose: refusal and checks ---------------------------------------------------------------


def test_diagnose_refuses_production_before_building_anything(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(doctor, "load", lambda env_file: SimpleNamespace(app_env=AppEnv.PRODUCTION))

    def fail(*args: object, **kwargs: object) -> None:
        raise AssertionError("a container was built for production")

    monkeypatch.setattr(doctor, "build_container", fail)
    out, err = io.StringIO(), io.StringIO()
    assert doctor.diagnose(None, False, out, err) == 2
    assert "APP_ENV=production" in err.getvalue()
    assert out.getvalue() == ""


def test_diagnose_reports_invalid_configuration_without_running_anything(env_file: Callable[[str], str]) -> None:
    out, err = io.StringIO(), io.StringIO()
    path = example_with(env_file, NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY="pk_test_replace_me")
    assert doctor.diagnose(path, False, out, err) == 1
    assert "NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY" in err.getvalue()
    assert out.getvalue() == ""


class FakeProbe:
    def __init__(
        self,
        key: IntegrationKey,
        mode: IntegrationMode,
        verdict: Verdict | Exception | None = None,
    ) -> None:
        self.info = IntegrationInfo(key, key.value.title(), mode)
        self._verdict = verdict or Verdict(Outcome.PASSED, "Fine.")
        self.calls = 0

    def check(self, ctx: object) -> Verdict:
        self.calls += 1
        if isinstance(self._verdict, Exception):
            raise self._verdict
        return self._verdict


def sandbox_probes() -> dict[IntegrationKey, FakeProbe]:
    modes = {
        IntegrationKey.DATABASE: IntegrationMode.LOCAL,
        IntegrationKey.IDENTITY: IntegrationMode.SANDBOX,
        IntegrationKey.BILLING: IntegrationMode.SANDBOX,  # pack:stripe
        IntegrationKey.EMAIL: IntegrationMode.SANDBOX,  # pack:resend
        IntegrationKey.LLM: IntegrationMode.SANDBOX,  # pack:llm
        IntegrationKey.FILES: IntegrationMode.SANDBOX,  # pack:files
        IntegrationKey.WEB_SEARCH: IntegrationMode.SANDBOX,  # pack:websearch
        IntegrationKey.CONNECTORS: IntegrationMode.SANDBOX,  # pack:connectors
        IntegrationKey.SCRAPE: IntegrationMode.SANDBOX,  # pack:scrape
        IntegrationKey.SCHOLAR: IntegrationMode.SANDBOX,  # pack:scholar
        IntegrationKey.ANALYTICS: IntegrationMode.SANDBOX,  # pack:posthog
        IntegrationKey.ERROR_REPORTING: IntegrationMode.SANDBOX,  # pack:sentry
        IntegrationKey.RERANK: IntegrationMode.SANDBOX,  # pack:rerank
        IntegrationKey.OCR: IntegrationMode.SANDBOX,  # pack:ocr
    }
    probes = {key: FakeProbe(key, mode) for key, mode in modes.items()}
    probes[IntegrationKey.IDENTITY] = FakeProbe(
        IntegrationKey.IDENTITY,
        IntegrationMode.SANDBOX,
        Verdict(
            Outcome.PASSED, "Session token verified, and the Clerk Backend API returned 0 organization memberships."
        ),
    )
    # pack:sentry:start
    probes[IntegrationKey.ERROR_REPORTING] = FakeProbe(
        IntegrationKey.ERROR_REPORTING, IntegrationMode.SANDBOX, Verdict(Outcome.SENT, "Queued.", reference="abc123")
    )
    # pack:sentry:end
    return probes


def test_test_events_are_sent_only_when_asked() -> None:
    probes = sandbox_probes()
    results = doctor.run_checks(list(probes.values()), send_test_events=False)
    by_key = {r.key: r for r in results}
    assert list(doctor._TEST_EVENT_KEYS) == [
        IntegrationKey.ANALYTICS,  # pack:posthog
        IntegrationKey.ERROR_REPORTING,  # pack:sentry
    ]
    for key in doctor._TEST_EVENT_KEYS:
        assert probes[key].calls == 0
        assert by_key[key].outcome is Outcome.SKIPPED
        assert "--send-test-events" in by_key[key].summary
    assert all(probes[key].calls == 1 for key in probes if key not in doctor._TEST_EVENT_KEYS)

    results = doctor.run_checks(list(probes.values()), send_test_events=True)
    assert all(probes[key].calls == 1 for key in doctor._TEST_EVENT_KEYS)
    assert {r.key: r.outcome for r in results}[IntegrationKey.ERROR_REPORTING] is Outcome.SENT  # pack:sentry


def test_results_follow_the_catalog_and_reuse_the_pages_skip_and_failure_wording() -> None:
    probes = sandbox_probes()
    probes[IntegrationKey.BILLING] = FakeProbe(IntegrationKey.BILLING, IntegrationMode.MOCK)  # pack:stripe
    probes[IntegrationKey.IDENTITY] = FakeProbe(IntegrationKey.IDENTITY, IntegrationMode.DISABLED)
    probes[IntegrationKey.DATABASE] = FakeProbe(
        IntegrationKey.DATABASE, IntegrationMode.LOCAL, DependencyUnavailableError()
    )
    results = doctor.run_checks(list(reversed(probes.values())), send_test_events=True)
    assert [r.key for r in results] == list(IntegrationKey)
    by_key = {r.key: r for r in results}
    # pack:stripe:start
    assert by_key[IntegrationKey.BILLING].outcome is Outcome.SKIPPED
    assert by_key[IntegrationKey.BILLING].summary.startswith("Mock mode: no network call was made")
    assert probes[IntegrationKey.BILLING].calls == 0
    # pack:stripe:end
    assert by_key[IntegrationKey.IDENTITY].summary.startswith("Disabled: set its mode to sandbox")
    assert by_key[IntegrationKey.DATABASE].outcome is Outcome.FAILED
    assert by_key[IntegrationKey.DATABASE].error_code == "dependency_unavailable"


@pytest.mark.parametrize(
    ("mode", "summary"),
    [
        (IntegrationMode.DISABLED, "Disabled: set its mode to sandbox"),
        (IntegrationMode.MOCK, "Mock mode: no network call was made"),
    ],
)
def test_a_disabled_or_mock_integration_is_never_told_to_send_test_events(mode: IntegrationMode, summary: str) -> None:
    """The flag is offered where it would send something: for these two it would send nothing, so each is skipped
    for its own reason."""
    probes = [FakeProbe(key, mode) for key in doctor._TEST_EVENT_KEYS]
    results = doctor.run_checks(probes, send_test_events=False)
    assert [r.key for r in results] == list(doctor._TEST_EVENT_KEYS)
    for result in results:
        assert result.outcome is Outcome.SKIPPED
        assert result.summary.startswith(summary)
        assert "--send-test-events" not in result.summary
    assert [probe.calls for probe in probes] == [0] * len(doctor._TEST_EVENT_KEYS)


def test_a_live_integration_is_not_contacted_until_test_events_are_asked_for() -> None:
    probes = [FakeProbe(key, IntegrationMode.LIVE) for key in doctor._TEST_EVENT_KEYS]
    results = doctor.run_checks(probes, send_test_events=False)
    for result in results:
        assert result.outcome is Outcome.SKIPPED
        assert "--send-test-events" in result.summary
        assert "your live project" in result.summary
    assert [probe.calls for probe in probes] == [0] * len(doctor._TEST_EVENT_KEYS)


def test_the_clerk_pass_does_not_claim_a_verified_session_token() -> None:
    results = doctor.run_checks(list(sandbox_probes().values()), send_test_events=False)
    identity = next(r for r in results if r.key is IntegrationKey.IDENTITY)
    assert identity.outcome is Outcome.PASSED
    assert "no session token was verified" in identity.summary
    assert "Session token verified" not in identity.summary


# --- evidence and manual steps -------------------------------------------------------------------------


def results_of(*pairs: tuple[IntegrationKey, IntegrationMode, Outcome, str]) -> list[CheckResult]:
    return [CheckResult(key, mode, outcome, summary) for key, mode, outcome, summary in pairs]


def test_the_evidence_block_follows_spec_section_20_and_labels_by_mode() -> None:
    settings = make_settings()
    infos = {p.info.key: p.info for p in sandbox_probes().values()}
    results = results_of(
        (IntegrationKey.DATABASE, IntegrationMode.LOCAL, Outcome.PASSED, "Connected."),
        (IntegrationKey.IDENTITY, IntegrationMode.SANDBOX, Outcome.PASSED, "Accepted | the key."),
        # pack:stripe:start
        (
            IntegrationKey.BILLING,
            IntegrationMode.MOCK,
            Outcome.SKIPPED,
            "Mock mode: no network call was made.",
        ),
        # pack:stripe:end
        # pack:sentry:start
        (
            IntegrationKey.ERROR_REPORTING,
            IntegrationMode.SANDBOX,
            Outcome.FAILED,
            "Sentry did not queue the test error.",
        ),
        # pack:sentry:end
    )
    block = doctor.evidence_block(
        settings, results, infos, commit="abc1234", today="2026-10-30", send_test_events=False
    )
    assert "| Date | 2026-10-30 |" in block
    assert "| Commit | abc1234 |" in block
    # The interpreter the probes ran on: CI pins a patch release, an adopter's machine and a deployment do not.
    python = f"API Python {sys.version.split()[0]} ({platform.python_implementation()}, {sys.platform})"
    assert f"| Environment | APP_ENV=test; {python} |" in block
    assert "| Test events sent | none" in block
    assert "| Billing | mocked | SKIPPED | NOT VERIFIED |" in block  # pack:stripe
    assert "| Database | local | PASS | PASS |" in block
    assert "| Identity | sandbox | PASS | PASS | Accepted \\| the key. |" in block
    assert "| Error_Reporting | sandbox | FAIL | FAIL |" in block  # pack:sentry
    contacted = [
        "Identity",
        "Error_Reporting",  # pack:sentry
    ]
    assert f"| Providers contacted | {', '.join(contacted)} |" in block
    assert "| mocked |" in block  # pack:stripe
    assert "| mock |" not in block


def test_a_result_in_mock_mode_is_labelled_mocked() -> None:
    """Spec section 20's label, never the mode's own name."""
    result = CheckResult(
        IntegrationKey.IDENTITY, IntegrationMode.MOCK, Outcome.SKIPPED, "Mock mode: no network call was made."
    )
    infos = {IntegrationKey.IDENTITY: IntegrationInfo(IntegrationKey.IDENTITY, "Clerk", IntegrationMode.MOCK)}
    block = doctor.evidence_block(make_settings(), [result], infos, commit="c", today="d", send_test_events=False)
    assert "| Clerk | mocked | SKIPPED | NOT VERIFIED |" in block
    assert "| mock |" not in block


def test_a_sent_test_event_is_never_a_pass() -> None:
    """The evidence block reads a result's outcome, whichever integration sent the test event."""
    result = CheckResult(IntegrationKey.IDENTITY, IntegrationMode.SANDBOX, Outcome.SENT, "Queued.", reference="e1")
    infos = {IntegrationKey.IDENTITY: IntegrationInfo(IntegrationKey.IDENTITY, "Clerk", IntegrationMode.SANDBOX)}
    block = doctor.evidence_block(make_settings(), [result], infos, commit="c", today="d", send_test_events=True)
    assert "| Clerk | sandbox | SENT (unconfirmed) | NOT VERIFIED | Queued. Reference: e1. |" in block
    sent = f"{doctor._in_words(doctor._TEST_EVENTS)}, for each of them in sandbox mode"
    if not doctor._TEST_EVENTS:
        sent = "none (no integration has a test event)"
    assert f"| Test events sent | {sent} |" in block
    assert "one PostHog event" in doctor._TEST_EVENTS  # pack:posthog
    assert "one Sentry issue" in doctor._TEST_EVENTS  # pack:sentry
    assert "one email to delivered@resend.dev" in doctor._TEST_EVENTS  # pack:resend


def test_an_app_without_test_events_records_none_when_asked_to_send_them(monkeypatch: pytest.MonkeyPatch) -> None:
    """An app whose integrations have no test event (core) says so, rather than a list with nothing in it."""
    monkeypatch.setattr(doctor, "_TEST_EVENTS", ())
    block = doctor.evidence_block(make_settings(), [], {}, commit="c", today="d", send_test_events=True)
    assert "| Test events sent | none (no integration has a test event) |" in block


# pack:sentry:start
def test_a_sent_test_error_is_never_a_pass() -> None:
    result = CheckResult(
        IntegrationKey.ERROR_REPORTING, IntegrationMode.SANDBOX, Outcome.SENT, "Queued.", reference="e1"
    )
    infos = {
        IntegrationKey.ERROR_REPORTING: IntegrationInfo(
            IntegrationKey.ERROR_REPORTING, "Sentry", IntegrationMode.SANDBOX
        )
    }
    block = doctor.evidence_block(make_settings(), [result], infos, commit="c", today="d", send_test_events=True)
    assert "| Sentry | sandbox | SENT (unconfirmed) | NOT VERIFIED | Queued. Reference: e1. |" in block


# pack:sentry:end


def test_a_list_is_written_in_words() -> None:
    lists: list[tuple[str, ...]] = [(), ("a",), ("a", "b"), ("a", "b", "c")]
    assert [doctor._in_words(items) for items in lists] == ["", "a", "a and b", "a, b and c"]


def steps_for(settings: Any, results: list[CheckResult], send: bool = False) -> str:
    return "\n".join(doctor.manual_steps(settings, results, send_test_events=send))


def assert_clerk_step_names_membership_optional(steps: str) -> None:
    """Clerk's default since 2025-08-22, Membership required, removes the personal workspace: the step says which to pick."""
    clerk = next(line for line in steps.splitlines() if line.startswith("Clerk"))
    assert "Organizations" in clerk
    assert "Membership optional (Personal accounts)" in clerk
    assert "docs/setup.md#clerk" in clerk


def test_manual_steps_follow_what_was_skipped_or_failed() -> None:
    placeholder = make_settings(
        app_env="local",
        clerk_publishable_key="pk_test_" + base64.b64encode(b"clerk.not-configured-yet.invalid$").decode(),
        clerk_secret_key="sk_test_clerk_not_configured_yet",
        clerk_authorized_parties="http://localhost:3000",
    )
    results = results_of(
        (IntegrationKey.DATABASE, IntegrationMode.LOCAL, Outcome.FAILED, "x"),
        (IntegrationKey.IDENTITY, IntegrationMode.MOCK, Outcome.SKIPPED, "x"),
        (IntegrationKey.BILLING, IntegrationMode.MOCK, Outcome.SKIPPED, "x"),  # pack:stripe
        (IntegrationKey.LLM, IntegrationMode.MOCK, Outcome.SKIPPED, "x"),  # pack:llm
        (IntegrationKey.WEB_SEARCH, IntegrationMode.MOCK, Outcome.SKIPPED, "x"),  # pack:websearch
        (IntegrationKey.SCHOLAR, IntegrationMode.MOCK, Outcome.SKIPPED, "x"),  # pack:scholar
        (IntegrationKey.ANALYTICS, IntegrationMode.DISABLED, Outcome.SKIPPED, "x"),  # pack:posthog
        (IntegrationKey.ERROR_REPORTING, IntegrationMode.DISABLED, Outcome.SKIPPED, "x"),  # pack:sentry
        (IntegrationKey.RERANK, IntegrationMode.MOCK, Outcome.SKIPPED, "x"),  # pack:rerank
        (IntegrationKey.OCR, IntegrationMode.MOCK, Outcome.SKIPPED, "x"),  # pack:ocr
    )
    steps = steps_for(placeholder, results)
    for expected in (
        "pnpm db:up",
        "Clerk: create a free development instance",
        "pnpm setup:stripe",  # pack:stripe
        "LLM_MODE=sandbox",  # pack:llm
        "WEBSEARCH_MODE=sandbox",  # pack:websearch
        "SCHOLAR_MODE=sandbox",  # pack:scholar
        "PostHog (optional)",  # pack:posthog
        "Sentry (optional)",  # pack:sentry
        "RERANK_MODE=sandbox",  # pack:rerank
        "OCR_MODE=sandbox",  # pack:ocr
        "Fix the FAIL lines",
    ):
        assert expected in steps, expected
    assert "Organizations enabled" not in steps
    assert_clerk_step_names_membership_optional(steps)
    # Each optional telemetry integration that is off points at its setup (``_TELEMETRY_STEPS``).
    assert ("(docs/setup.md#part-2-sandbox-accounts-and-keys)" in steps) == bool(doctor._TELEMETRY_STEPS)


def test_manual_steps_name_what_no_api_can_check_once_keys_are_in() -> None:
    settings = make_settings(
        app_env="local",
        clerk_publishable_key=PUBLISHABLE,
        clerk_secret_key="sk_test_" + "c" * 30,
        clerk_authorized_parties="http://localhost:3000",
    )
    results = results_of(
        (IntegrationKey.IDENTITY, IntegrationMode.SANDBOX, Outcome.PASSED, "x"),
        (IntegrationKey.BILLING, IntegrationMode.SANDBOX, Outcome.PASSED, "x"),  # pack:stripe
        (IntegrationKey.LLM, IntegrationMode.SANDBOX, Outcome.PASSED, "x"),  # pack:llm
        (IntegrationKey.WEB_SEARCH, IntegrationMode.SANDBOX, Outcome.PASSED, "x"),  # pack:websearch
        (IntegrationKey.SCHOLAR, IntegrationMode.SANDBOX, Outcome.PASSED, "x"),  # pack:scholar
        (IntegrationKey.ANALYTICS, IntegrationMode.SANDBOX, Outcome.SKIPPED, "x"),  # pack:posthog
        (IntegrationKey.ERROR_REPORTING, IntegrationMode.SANDBOX, Outcome.SKIPPED, "x"),  # pack:sentry
        (IntegrationKey.RERANK, IntegrationMode.SANDBOX, Outcome.PASSED, "x"),  # pack:rerank
        (IntegrationKey.OCR, IntegrationMode.SANDBOX, Outcome.PASSED, "x"),  # pack:ocr
    )
    steps = steps_for(settings, results)
    assert "Organizations enabled" in steps
    assert_clerk_step_names_membership_optional(steps)
    assert "Clerk membership webhook" in steps
    assert "Customer Portal" in steps  # pack:stripe
    assert "api/v1/webhooks/stripe" in steps  # pack:stripe
    assert "spending limit" in steps  # pack:llm
    assert "Reranking: set a usage limit" in steps  # pack:rerank
    assert "Reading scans: set a spending limit" in steps  # pack:ocr
    # What production refuses to start without is said while the index is still tried out.
    assert "Scholarly works, before production: SCHOLAR_API_KEY is required" in steps  # pack:scholar
    # Each integration that sends a test event (``_TEST_EVENT_KEYS``) offers the command while its event is unsent.
    assert ("pnpm check:setup --send-test-events" in steps) == bool(doctor._TEST_EVENT_KEYS)
    assert "Fix the FAIL" not in steps
    assert "pnpm check:setup --send-test-events" not in steps_for(settings, results, send=True)
    sent = steps_for(settings, results, send=True)
    assert ("no emails, tokens, or query strings" in sent) == bool(doctor._TELEMETRY_STEPS)


def test_the_membership_webhook_step_is_not_listed_once_its_secret_is_set() -> None:
    keys = {
        "app_env": "local",
        "clerk_publishable_key": PUBLISHABLE,
        "clerk_secret_key": "sk_test_" + "c" * 30,
        "clerk_authorized_parties": "http://localhost:3000",
    }
    results = results_of((IntegrationKey.IDENTITY, IntegrationMode.SANDBOX, Outcome.PASSED, "x"))
    assert "Clerk membership webhook" in steps_for(make_settings(**keys), results)  # what the secret takes away
    steps = steps_for(make_settings(**keys, clerk_webhook_signing_secret=CLERK_WEBHOOK_SECRET), results)
    assert "Clerk membership webhook" not in steps
    assert "Organizations enabled" in steps  # the rest of the Clerk step stays


# pack:resend:start
def test_the_resend_step_follows_the_email_mode() -> None:
    settings = make_settings()

    def resend_lines(mode: IntegrationMode | None, send: bool = False) -> list[str]:
        rows = [] if mode is None else [(IntegrationKey.EMAIL, mode, Outcome.SKIPPED, "x")]
        steps = steps_for(settings, results_of(*rows), send)
        return [line for line in steps.splitlines() if line.startswith("Resend")]

    [mock] = resend_lines(IntegrationMode.MOCK)
    assert "Resend (email, optional)" in mock
    assert "docs/setup.md#resend" in mock
    assert resend_lines(IntegrationMode.DISABLED) == []  # turned off on purpose: nothing to set up
    assert resend_lines(None) == []
    [sandbox] = resend_lines(IntegrationMode.SANDBOX)
    assert "pnpm check:setup --send-test-events" in sandbox
    [sent] = resend_lines(IntegrationMode.SANDBOX, send=True)
    assert "under Emails in the Resend dashboard" in sent
    assert "--send-test-events" not in sent


# pack:resend:end
# pack:files:start
def test_the_files_step_follows_the_files_mode() -> None:
    settings = make_settings()

    def files_lines(mode: IntegrationMode | None) -> list[str]:
        rows = [] if mode is None else [(IntegrationKey.FILES, mode, Outcome.SKIPPED, "x")]
        return [line for line in steps_for(settings, results_of(*rows)).splitlines() if line.startswith("File store")]

    [mock] = files_lines(IntegrationMode.MOCK)
    assert "FILES_MODE=sandbox" in mock
    assert "CORS" in mock
    assert files_lines(IntegrationMode.DISABLED) == []  # turned off on purpose: nothing to set up
    assert files_lines(None) == []
    [sandbox] = files_lines(IntegrationMode.SANDBOX)
    assert "private" in sandbox
    assert "CORS" in sandbox


# pack:files:end
# --- the commit in the evidence block -------------------------------------------------------------------


def git(root: Path, *args: str) -> str:
    """A git command in ``root`` with an identity given on the command line: no configuration is read or changed."""
    binary = shutil.which("git")
    assert binary is not None
    return subprocess.run(  # noqa: S603 - fixed arguments
        [binary, "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    ).stdout.strip()


@pytest.fixture
def repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A repository with one commit and a clean tree, apart from the developer's git configuration."""
    # A signing or hook setting of the developer must not decide these tests, and a directory made here must not
    # belong to a repository that a parent of the temporary directory happens to be.
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", os.devnull)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    root = tmp_path / "repository"
    root.mkdir()
    git(root, "init", "--quiet")
    (root / "notes.txt").write_text("first\n", encoding="utf-8")
    git(root, "add", "notes.txt")
    git(root, "commit", "--quiet", "--message", "first")
    return root


def test_the_commit_of_a_clean_tree_is_its_short_sha(repository: Path) -> None:
    commit = doctor._commit(repository)
    assert re.fullmatch(r"[0-9a-f]{7,40}", commit)
    assert git(repository, "rev-parse", "HEAD").startswith(commit)


def test_the_commit_of_a_tree_with_edits_says_so(repository: Path) -> None:
    (repository / "notes.txt").write_text("edited\n", encoding="utf-8")
    sha, _, note = doctor._commit(repository).partition(" ")
    assert git(repository, "rev-parse", "HEAD").startswith(sha)
    assert note == "(uncommitted changes)"


def test_the_commit_is_unknown_without_a_root_or_a_repository_or_git(
    tmp_path: Path, repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert doctor._commit(None) == "unknown"
    plain = tmp_path / "plain"
    plain.mkdir()
    assert doctor._commit(plain) == "unknown"
    assert doctor._commit(repository) != "unknown"  # the same call, with git in reach
    monkeypatch.setenv("PATH", "")
    assert doctor._commit(repository) == "unknown"


# --- the outbox policy check (DB-06) ------------------------------------------------------------


def test_the_policy_the_doctor_names_is_the_one_the_module_template_writes() -> None:
    """A module generated before migration 20261212000100 lacks the outbox insert policy the module template adds
    today: the doctor names that statement, for the module's name and the types it records in requests."""
    template = (REPO_ROOT / "scripts" / "templates" / "module" / "migration.sql.tmpl").read_text(encoding="utf-8")
    written = re.search(r"^CREATE POLICY __module___outbox_api_insert .*?\);$", template, re.DOTALL | re.MULTILINE)
    assert written is not None
    assert doctor.outbox_policy_fix("notes", ["notes.created"]) == written.group(0).replace("__module__", "notes")


def test_the_types_requests_record_are_the_declared_ones_but_the_worker_only_types() -> None:
    declared = doctor.declared_event_types()
    assert declared["projects.created"] == "projects"
    assert {declared[event_type] for event_type in doctor.WORKER_EVENT_TYPES} == {
        "identity",
        "billing",  # pack:stripe
        "files",  # pack:files
        "rag",  # pack:rag
    }
    requests = doctor.request_event_types()
    assert requests == {t: m for t, m in declared.items() if t not in doctor.WORKER_EVENT_TYPES}
    assert doctor.request_event_types({"notes.created": "notes", "identity.user_deleted": "identity"}) == {
        "notes.created": "notes"
    }


def test_the_type_the_check_appends_to_find_unlisted_policies_is_one_no_module_can_declare() -> None:
    """The outbox table accepts it, the module generator refuses its first part as a name, and no module declares it,
    so only a policy that lists no types allows it."""
    table = (REPO_ROOT / "supabase" / "migrations" / "20261014000002_outbox.sql").read_text(encoding="utf-8")
    generator = (REPO_ROOT / "scripts" / "new-module.mjs").read_text(encoding="utf-8")
    check_rule = r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$"
    name_rule = r"^[a-z][a-z0-9]*(_[a-z0-9]+)*$"
    assert f"CHECK (event_type ~ '{check_rule}')" in table
    assert f"!/{name_rule}/.test(name)" in generator
    module, _, _ = doctor.UNDECLARED_EVENT_TYPE.partition(".")
    assert re.fullmatch(check_rule, doctor.UNDECLARED_EVENT_TYPE)
    assert not re.fullmatch(name_rule, module)
    assert doctor.UNDECLARED_EVENT_TYPE not in doctor.declared_event_types()
