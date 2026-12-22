"""Outgoing webhooks: configuration (HOOK-08)."""

from __future__ import annotations

from pydantic import BaseModel, SecretStr

from app.kernel.infrastructure.config import CoreSettings, Mode, mode_problems, secret

# Long enough that it cannot be guessed, however it was made.
MIN_SIGNING_KEY_LENGTH = 32


class OutgoingWebhooksSettings(BaseModel):
    outgoing_webhooks_mode: Mode = Mode.MOCK
    # Every endpoint's secret is derived from it, so changing it changes them all (docs/features/outgoing-webhooks.md).
    outgoing_webhooks_signing_key: SecretStr | None = None


def outgoing_webhooks_problems(s: OutgoingWebhooksSettings, core: CoreSettings) -> list[str]:
    problems = mode_problems("OUTGOING_WEBHOOKS_MODE", s.outgoing_webhooks_mode, core.app_env)
    key = secret(s.outgoing_webhooks_signing_key)
    if not key and s.outgoing_webhooks_mode in (Mode.SANDBOX, Mode.LIVE):
        problems.append("OUTGOING_WEBHOOKS_SIGNING_KEY is required when OUTGOING_WEBHOOKS_MODE is sandbox or live")
    elif key and len(key) < MIN_SIGNING_KEY_LENGTH:
        problems.append(f"OUTGOING_WEBHOOKS_SIGNING_KEY must be at least {MIN_SIGNING_KEY_LENGTH} characters")
    return problems
