"""Sentry configuration: its DSN, refused by name at startup when malformed (ENV-03)."""

from __future__ import annotations

import pytest

from app.kernel.infrastructure.config import ConfigError
from tests.conftest import make_settings


@pytest.mark.parametrize(
    "dsn", ["not-a-dsn", "https://o1.ingest.sentry.io/2", "ftp://key@host/1", "https://key@host/abc"]
)
def test_a_malformed_sentry_dsn_is_refused_by_name_at_startup(dsn: str) -> None:
    """Otherwise sentry_sdk.init raises BadDsn from bootstrap, naming no variable (ENV-03)."""
    for mode in ("disabled", "sandbox"):
        with pytest.raises(ConfigError) as excinfo:
            make_settings(error_reporting_mode=mode, sentry_dsn=dsn)
        message = str(excinfo.value)
        assert "SENTRY_DSN must be a Sentry DSN" in message
        assert dsn not in message
        assert "Unsupported scheme" not in message
        assert "Missing public key" not in message
