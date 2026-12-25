"""The Resend check (DEC-015), on the /integrations page and in ``app.cli diagnose``, against a fake Resend."""

from __future__ import annotations

import io
import json
from collections.abc import Callable
from typing import Any

import pytest

from app import doctor
from app.kernel.errors import ProviderRejectedError
from app.modules.email.domain import TEST_RECIPIENT, DomainReport, EmailMessage, SendingDomain
from tests.conftest import Harness

pytestmark = pytest.mark.db

BASE = "/api/v1/diagnostics/integrations"
# A test-only placeholder, assembled at run time so secret scanners do not flag it.
RESEND_API_KEY = "re_" + "r" * 30
SANDBOX = {
    "diagnostics_operator_ids": "user_a",
    "email_mode": "sandbox",
    "email_from": "Example <noreply@example.com>",
    "resend_api_key": RESEND_API_KEY,
}


class FakeEmailSender:
    """Answers as Resend does for an account where example.com is verified, and keeps what is sent."""

    name = "fake"

    def __init__(self, report: DomainReport | None = None) -> None:
        self.report = report or DomainReport((SendingDomain("example.com", "verified", True),))
        self.sent: list[tuple[str, EmailMessage, str]] = []

    def send(self, sender: str, message: EmailMessage, *, idempotency_key: str) -> str:
        self.sent.append((sender, message, idempotency_key))
        return "4ef9a417-02e9-4d39-ad75-9611e0fcc33c"

    def domains(self) -> DomainReport:
        return self.report


@pytest.fixture
def sandbox(make_harness: Callable[..., Harness]) -> Callable[..., Harness]:
    """A harness with email in sandbox mode, on a fake Resend, and the other integrations at their defaults."""

    def factory(settings: dict[str, Any] | None = None, **overrides: Any) -> Harness:
        overrides.setdefault("email_sender", FakeEmailSender())
        return make_harness({**SANDBOX, **(settings or {})}, **overrides)

    return factory


def check(h: Harness, key: str, user: str = "user_a") -> dict[str, Any]:
    response = h.client.post(f"{BASE}/{key}/check", headers=h.login(user))
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


# --- the /integrations check ---------------------------------------------------------------------------------


def test_the_email_check_reads_the_domain_then_sends_one_email_to_resends_test_inbox(
    sandbox: Callable[..., Harness],
) -> None:
    sender = FakeEmailSender()
    h = sandbox(email_sender=sender)
    body = check(h, "email")
    assert (body["outcome"], body["mode"]) == ("passed", "sandbox")
    assert "example.com is verified" in body["summary"]
    assert TEST_RECIPIENT in body["summary"]
    assert body["reference"] == "4ef9a417-02e9-4d39-ad75-9611e0fcc33c"
    [(sent_from, message, key)] = sender.sent
    assert sent_from == "Example <noreply@example.com>"
    assert message.to == (TEST_RECIPIENT,)
    assert key.startswith("integration-check-")
    assert RESEND_API_KEY not in json.dumps(body)


@pytest.mark.parametrize(
    ("report", "code", "words"),
    [
        (DomainReport((SendingDomain("example.com", "not_started"),)), "domain_not_verified", "as not started"),
        (DomainReport((SendingDomain("other.example", "verified"),)), "domain_missing", "no domain example.com"),
        (DomainReport((SendingDomain("example.com", "verified", False),)), "sending_disabled", "turned off"),
        (
            DomainReport((SendingDomain("example.com", "partially_verified", False),)),
            "sending_disabled",
            "turned off",
        ),
    ],
)
def test_the_email_check_stops_at_a_domain_that_cannot_send(
    sandbox: Callable[..., Harness], report: DomainReport, code: str, words: str
) -> None:
    sender = FakeEmailSender(report)
    body = check(sandbox(email_sender=sender), "email")
    assert (body["outcome"], body["error_code"]) == ("failed", code)
    assert words in body["summary"]
    assert sender.sent == []  # nothing is sent from a domain that cannot send


@pytest.mark.parametrize("status", ["partially_verified", "partially_failed"])
def test_a_partly_verified_domain_is_judged_by_the_test_email(sandbox: Callable[..., Harness], status: str) -> None:
    """Resend's word covers receiving too, and a second sending record, so it does not say that sending fails."""
    sender = FakeEmailSender(DomainReport((SendingDomain("example.com", status, True),)))
    body = check(sandbox(email_sender=sender), "email")
    assert body["outcome"] == "passed"
    assert status.replace("_", " ") in body["summary"]
    assert len(sender.sent) == 1


def test_a_partly_verified_domain_whose_test_email_is_refused_names_both(sandbox: Callable[..., Harness]) -> None:
    """The refusal alone would not say that Resend has the domain down as partly verified."""

    class Refusing(FakeEmailSender):
        def send(self, sender: str, message: EmailMessage, *, idempotency_key: str) -> str:
            raise ProviderRejectedError("Resend refused the request (validation_error).")

    report = DomainReport((SendingDomain("example.com", "partially_failed", True),))
    body = check(sandbox(email_sender=Refusing(report)), "email")
    assert (body["outcome"], body["error_code"]) == ("failed", "not_configured")
    assert "partially failed" in body["summary"]
    assert "Resend refused the request (validation_error)." in body["summary"]


def test_a_partly_verified_domain_fails_where_no_test_email_would_tell(sandbox: Callable[..., Harness]) -> None:
    sender = FakeEmailSender(DomainReport((SendingDomain("example.com", "partially_verified", True),)))
    h = sandbox(email_sender=sender, email_test_sends=False)
    out = io.StringIO()
    assert doctor.run_diagnose(h.container, send_test_events=False, out=out, commit=lambda: "abc1234") == 1
    text = out.getvalue()
    assert "FAIL     Resend" in text
    assert "partially verified" in text
    assert "--send-test-events" in text
    assert sender.sent == []


def test_resends_testing_domain_is_named_and_sends_nothing(sandbox: Callable[..., Harness]) -> None:
    """onboarding@resend.dev delivers only to the Resend account's own address: no user could get an email."""
    sender = FakeEmailSender()
    body = check(sandbox({"email_from": "Onboarding <onboarding@Resend.dev>"}, email_sender=sender), "email")
    assert (body["outcome"], body["error_code"]) == ("failed", "testing_domain")
    assert "Resend accepted the API key" in body["summary"]
    assert "verify a domain of yours" in body["summary"]
    assert sender.sent == []


def test_a_key_that_may_only_send_still_gets_the_test_email(sandbox: Callable[..., Harness]) -> None:
    sender = FakeEmailSender(DomainReport(sending_only_key=True))
    body = check(sandbox(email_sender=sender), "email")
    assert body["outcome"] == "passed"
    assert "may only send" in body["summary"]
    assert len(sender.sent) == 1


def test_a_domain_list_too_long_to_read_is_not_called_missing(sandbox: Callable[..., Harness]) -> None:
    """The domain may be among those the check did not read: the send to the test inbox is what tells."""
    sender = FakeEmailSender(DomainReport((SendingDomain("other.example", "verified", True),), truncated=True))
    body = check(sandbox(email_sender=sender), "email")
    assert body["outcome"] == "passed"
    assert "more domains than the check reads" in body["summary"]
    assert len(sender.sent) == 1


def test_the_sandbox_check_never_reaches_a_real_inbox(sandbox: Callable[..., Harness]) -> None:
    """The check's own email goes to Resend's test inbox, which the sandbox policy always allows."""
    sender = FakeEmailSender()
    h = sandbox({"email_sandbox_recipients": ""}, email_sender=sender)
    assert check(h, "email")["outcome"] == "passed"
    # all() over nothing is true: first make sure the check sent an email, to someone.
    recipients = [address for _, message, _ in sender.sent for address in message.to]
    assert recipients
    assert all(address.endswith("@resend.dev") for address in recipients)


# --- app.cli diagnose ----------------------------------------------------------------------------------------


def test_without_the_flag_the_resend_check_reads_the_domain_and_sends_nothing(
    sandbox: Callable[..., Harness],
) -> None:
    sender = FakeEmailSender()
    h = sandbox(email_sender=sender, email_test_sends=False)
    out = io.StringIO()
    assert doctor.run_diagnose(h.container, send_test_events=False, out=out, commit=lambda: "abc1234") == 0
    text = out.getvalue()
    assert "PASS     Resend" in text
    assert "No email was sent" in text
    assert sender.sent == []
    assert "--send-test-events` to send one email to delivered@resend.dev" in text  # the manual step


def test_with_the_flag_one_email_goes_to_resends_test_inbox(sandbox: Callable[..., Harness]) -> None:
    sender = FakeEmailSender()
    h = sandbox(email_sender=sender)
    out = io.StringIO()
    assert doctor.run_diagnose(h.container, send_test_events=True, out=out, commit=lambda: "abc1234") == 0
    text = out.getvalue()
    assert "PASS     Resend" in text
    assert "reference: 4ef9a417-02e9-4d39-ad75-9611e0fcc33c" in text
    assert [message.to for _, message, _ in sender.sent] == [("delivered@resend.dev",)]
