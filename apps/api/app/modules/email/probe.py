"""Diagnostics probe for Resend: the sending domain, then one email to Resend's test inbox (DEC-015).

The domain check reads the account's domains and sends nothing. The test email goes to
``delivered@resend.dev``, which reaches no person, and counts toward the account's quota; the /integrations page
sends it, and ``pnpm check:setup`` only with ``--send-test-events``.
"""

from __future__ import annotations

import uuid

from app.kernel.diagnostics import IntegrationInfo, Outcome, Verdict
from app.kernel.errors import DomainError
from app.kernel.tenancy import TenantContext
from app.modules.email.domain import (
    PARTLY_VERIFIED,
    RESEND_TEST_DOMAIN,
    TEST_RECIPIENT,
    VERIFIED,
    EmailMessage,
)
from app.modules.email.service import EmailService

_NOT_SENT = "No email was sent: `pnpm check:setup --send-test-events` sends one to " + TEST_RECIPIENT + "."


class EmailProbe:
    def __init__(self, info: IntegrationInfo, email: EmailService, *, send_test_email: bool = True) -> None:
        self._info = info
        self._email = email
        self._send_test_email = send_test_email

    @property
    def info(self) -> IntegrationInfo:
        return self._info

    def check(self, ctx: TenantContext) -> Verdict:
        domain = self._email.sender_domain or ""
        report = self._email.domains()  # a key Resend refuses fails here, before anything is sent
        if domain == RESEND_TEST_DOMAIN:
            return Verdict(
                Outcome.FAILED,
                f"Resend accepted the API key, but EMAIL_FROM is on {RESEND_TEST_DOMAIN}, Resend's testing domain, "
                "which delivers only to your Resend account's own address: verify a domain of yours under Domains "
                "in Resend, then set EMAIL_FROM to an address on it.",
                "testing_domain",
            )
        listed = report.find(domain)
        if report.sending_only_key:
            found = "Resend accepted the API key, which may only send, so the domain of EMAIL_FROM was not read."
        elif listed is None and report.truncated:
            found = (
                "Resend accepted the API key. The account has more domains than the check reads, so the state of "
                f"{domain} was not read."
            )
        elif listed is None:
            return Verdict(
                Outcome.FAILED,
                f"Resend lists no domain {domain} in this account: add it under Domains and verify it, or set "
                "EMAIL_FROM to an address on a verified domain.",
                "domain_missing",
            )
        elif listed.sending is False:
            return Verdict(Outcome.FAILED, f"Sending is turned off for {domain} in Resend.", "sending_disabled")
        elif listed.status == VERIFIED:
            found = f"Resend accepted the API key, and {domain} is verified for sending."
        elif listed.status in PARTLY_VERIFIED and self._send_test_email:
            found = (
                f"Resend accepted the API key and reports {domain} as {listed.status.replace('_', ' ')}, which does "
                "not say whether sending is verified, so the test email decides."
            )
        else:
            asks = (
                " `pnpm check:setup --send-test-events` sends a test email that tells whether Resend takes it as it is."
                if listed.status in PARTLY_VERIFIED
                else ""
            )
            return Verdict(
                Outcome.FAILED,
                f"Resend reports the domain {domain} as {listed.status.replace('_', ' ')}: add the DNS records "
                f"it lists under Domains, then verify the domain.{asks}",
                "domain_not_verified",
            )
        if not self._send_test_email:
            return Verdict(Outcome.PASSED, f"{found} {_NOT_SENT}")
        message = EmailMessage(
            to=(TEST_RECIPIENT,),
            subject="Integration check",
            text="A test email from the /integrations check. Resend's test inbox receives it; nobody reads it.",
            tags=(("source", "integration_check"),),
        )
        try:
            email_id = self._email.send(message, idempotency_key=f"integration-check-{uuid.uuid4()}")
        except DomainError as exc:
            if listed is None or listed.status not in PARTLY_VERIFIED:
                raise
            return Verdict(
                Outcome.FAILED,
                f"Resend reports the domain {domain} as {listed.status.replace('_', ' ')}. {exc.public_message}",
                exc.code.lower(),
            )
        return Verdict(
            Outcome.PASSED,
            f"{found} Resend accepted a test email to {TEST_RECIPIENT}: find it under Emails in the Resend dashboard.",
            reference=email_id,
        )
