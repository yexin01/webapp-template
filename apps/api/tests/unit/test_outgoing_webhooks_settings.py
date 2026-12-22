"""OUTGOING_WEBHOOKS_MODE and its signing key (HOOK-08, ENV-02): startup refuses what could not sign."""

from __future__ import annotations

import pytest

from app.kernel.infrastructure.config import ConfigError, Mode
from tests.conftest import make_settings

KEY = "k" * 32


def test_mock_is_the_default_and_needs_no_key() -> None:
    settings = make_settings()

    assert settings.outgoing_webhooks_mode is Mode.MOCK
    assert settings.outgoing_webhooks_signing_key is None


@pytest.mark.parametrize("mode", ["disabled", "mock", "sandbox"])
def test_every_mode_but_live_starts_outside_production(mode: str) -> None:
    make_settings(outgoing_webhooks_mode=mode, outgoing_webhooks_signing_key=KEY)


@pytest.mark.parametrize("mode", ["sandbox", "live"])
def test_a_mode_that_sends_needs_the_key(mode: str) -> None:
    with pytest.raises(ConfigError, match="OUTGOING_WEBHOOKS_SIGNING_KEY is required"):
        make_settings(outgoing_webhooks_mode=mode)


def test_live_is_for_production_alone() -> None:
    with pytest.raises(ConfigError, match="OUTGOING_WEBHOOKS_MODE=live is only allowed"):
        make_settings(outgoing_webhooks_mode="live", outgoing_webhooks_signing_key=KEY)


@pytest.mark.parametrize("mode", ["disabled", "mock", "sandbox"])
def test_a_key_too_short_to_be_one_is_refused_without_being_quoted(mode: str) -> None:
    with pytest.raises(ConfigError) as raised:
        make_settings(outgoing_webhooks_mode=mode, outgoing_webhooks_signing_key="short-key-value")

    assert "OUTGOING_WEBHOOKS_SIGNING_KEY must be at least 32 characters" in str(raised.value)
    assert "short-key-value" not in str(raised.value)
