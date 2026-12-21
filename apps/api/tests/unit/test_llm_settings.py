"""LLM configuration: the bound that protects the server's threads."""

from __future__ import annotations

import pytest

from app.kernel.infrastructure.config import ConfigError
from tests.conftest import make_settings


def test_llm_concurrency_stays_well_below_the_server_threads() -> None:
    with pytest.raises((ConfigError, ValueError)):
        make_settings(llm_max_concurrent_checks=17)
