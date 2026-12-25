"""API keys: configuration (KEY-01, KEY-07)."""

from __future__ import annotations

from pydantic import BaseModel, Field, SecretStr

from app.kernel.infrastructure.config import AppEnv, CoreSettings, secret


class ApiKeysSettings(BaseModel):
    # Off by default: while false no key is taken and none is made.
    api_keys_enabled: bool = False
    # The requests one key may send each minute. Its owner's own limits apply besides.
    api_keys_requests_per_key_per_minute: int = Field(default=60, ge=1, le=6000)


def api_keys_problems(
    s: ApiKeysSettings, core: CoreSettings, *, clerk_webhook_signing_secret: SecretStr | None
) -> list[str]:
    """What stops keys from being turned on: nothing while they are off."""
    if not s.api_keys_enabled:
        return []
    # A session token dies with its session; a key does not. Only Clerk's user.deleted, which the webhook verifies,
    # ends the keys of a user deleted there.
    if core.app_env is AppEnv.PRODUCTION and not secret(clerk_webhook_signing_secret):
        return [
            "API_KEYS_ENABLED needs CLERK_WEBHOOK_SIGNING_SECRET in production: a deleted user's keys stop only once "
            "Clerk's user.deleted arrives"
        ]
    return []
