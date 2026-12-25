"""The search's one setting (FIND-03, §15.3): its default and its bounds. The pack has no provider, no mode and no
key, so there is nothing else to configure."""

from __future__ import annotations

import pytest

from app.kernel.infrastructure.config import ConfigError
from app.modules.app_search.settings import AppSearchSettings
from tests.conftest import make_settings


@pytest.mark.parametrize("value", [0, -1, 601])
def test_searches_per_user_per_minute_is_bounded(value: int) -> None:
    with pytest.raises(ConfigError, match="APP_SEARCH_SEARCHES_PER_USER_PER_MINUTE"):
        make_settings(app_search_searches_per_user_per_minute=value)


def test_searches_per_user_per_minute_defaults_to_120_and_accepts_its_bounds() -> None:
    assert make_settings().app_search_searches_per_user_per_minute == 120
    assert make_settings(app_search_searches_per_user_per_minute=1).app_search_searches_per_user_per_minute == 1
    assert make_settings(app_search_searches_per_user_per_minute=600).app_search_searches_per_user_per_minute == 600


def test_the_limit_is_the_only_setting() -> None:
    """No provider, no mode, no key: a search reads the application's own database."""
    assert set(AppSearchSettings.model_fields) == {"app_search_searches_per_user_per_minute"}
