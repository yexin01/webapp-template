"""API keys: what startup refuses (KEY-01)."""

from __future__ import annotations

from tests.unit.test_platform_config import PRODUCTION, refusal, settings

WEBHOOK_SECRET = "whsec_" + "w" * 30
NEEDS = "API_KEYS_ENABLED needs CLERK_WEBHOOK_SIGNING_SECRET in production"


def test_in_production_keys_need_the_webhook_that_ends_a_deleted_user_s_keys() -> None:
    assert NEEDS in refusal(PRODUCTION, api_keys_enabled=True, clerk_webhook_signing_secret=...)
    assert settings(PRODUCTION, api_keys_enabled=True, clerk_webhook_signing_secret=WEBHOOK_SECRET).api_keys_enabled
    # While keys are off, nothing of theirs is asked for.
    assert not settings(PRODUCTION, clerk_webhook_signing_secret=...).api_keys_enabled
