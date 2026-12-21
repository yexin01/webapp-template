"""PostHog configuration: the project token the browser bundle inlines, and the host it sends to (ENV-03)."""

from __future__ import annotations

import pytest

from app.kernel.infrastructure.config import ConfigError
from tests.conftest import make_settings
from tests.unit.test_config import SECRET_MARKER


@pytest.mark.parametrize("host", ["not a url", "eu.i.posthog.com", "ftp://eu.i.posthog.com", "https://"])
def test_a_malformed_posthog_host_is_refused_by_name(host: str) -> None:
    with pytest.raises(ConfigError) as excinfo:
        make_settings(posthog_host=host)
    assert "NEXT_PUBLIC_POSTHOG_HOST (or POSTHOG_HOST) must be an absolute http(s) URL" in str(excinfo.value)
    assert make_settings(posthog_host="https://eu.i.posthog.com").posthog_host == "https://eu.i.posthog.com"


@pytest.mark.parametrize("prefix", ["phx", "phs", "pha", "phr"])
@pytest.mark.parametrize("mode", ["disabled", "sandbox"])
def test_a_secret_posthog_credential_never_reaches_the_browser_bundle(prefix: str, mode: str) -> None:
    """NEXT_PUBLIC_POSTHOG_KEY is inlined into every browser bundle, whatever ANALYTICS_MODE says."""
    key = f"{prefix}_{SECRET_MARKER}"
    with pytest.raises(ConfigError) as excinfo:
        make_settings(analytics_mode=mode, posthog_project_api_key=key)
    message = str(excinfo.value)
    assert "holds a secret PostHog credential" in message
    assert key not in message
    assert SECRET_MARKER not in message


@pytest.mark.parametrize("key", ["pk_live_x", "sk_test_x", "phc", "phc_ x", "token"])
def test_a_posthog_key_must_be_a_project_token(key: str) -> None:
    with pytest.raises(ConfigError, match="must be a PostHog project token"):
        make_settings(posthog_project_api_key=key)
    assert make_settings(posthog_project_api_key="phc_x").posthog_project_api_key == "phc_x"
