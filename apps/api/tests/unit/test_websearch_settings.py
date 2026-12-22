"""Web search configuration (WEB-01, ENV-02): what startup refuses, which adapter a setting picks, and what the
composition root closes. Nothing here calls a provider."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.kernel.infrastructure.config import ConfigError, Mode
from app.modules.websearch.adapters import BraveSearch, ExaSearch, MockSearch, TavilySearch
from app.modules.websearch.module import WebSearchModule, build_websearch
from tests.conftest import make_settings

KEY = "test-key-not-a-real-one"


def build(settings: Any, **overrides: Any) -> WebSearchModule:
    kernel = SimpleNamespace(rate_limiter=None)  # only handed on to the service
    auth = SimpleNamespace(personal=lambda: None, organization=lambda: None)
    return build_websearch(settings, kernel, auth, overrides)  # type: ignore[arg-type]


def test_the_default_is_the_mock_and_needs_no_key() -> None:
    """WEB-01, ENV-02: a clone works without an account."""
    settings = make_settings()
    assert (settings.websearch_mode, settings.websearch_provider) == (Mode.MOCK, "tavily")
    module = build(settings)
    assert isinstance(module.service._engine, MockSearch)
    assert module.contribution.closers == []


@pytest.mark.parametrize("mode", ["sandbox", "live"])
def test_a_provider_without_a_key_is_refused_at_startup_naming_the_settings(mode: str) -> None:
    """WEB-01, ENV-02."""
    with pytest.raises(ConfigError, match=r"WEBSEARCH_API_KEY is required when WEBSEARCH_MODE is sandbox or live"):
        make_settings(websearch_mode=mode)


@pytest.mark.parametrize("key", ["two words", "line\nbreak", "tab\there", "clé"])
def test_a_key_that_cannot_go_in_a_header_is_refused_at_startup_without_echoing_it(key: str) -> None:
    """WEB-05: the message names the setting and holds none of its value."""
    with pytest.raises(ConfigError) as refused:
        make_settings(websearch_mode="sandbox", websearch_api_key=key)
    assert "WEBSEARCH_API_KEY must be printable ASCII" in str(refused.value)
    assert key not in str(refused.value)


@pytest.mark.parametrize(
    ("provider", "adapter"), [("tavily", TavilySearch), ("brave", BraveSearch), ("exa", ExaSearch)]
)
def test_the_provider_setting_picks_the_adapter_and_its_client_is_closed_by_the_container(
    provider: str, adapter: type
) -> None:
    """WEB-01: a setting picks the adapter."""
    module = build(make_settings(websearch_mode="sandbox", websearch_provider=provider, websearch_api_key=KEY))
    engine = module.service._engine
    assert isinstance(engine, adapter)
    assert module.service.provider == provider
    assert module.contribution.closers == [engine.close]
    for closer in module.contribution.closers:
        closer()


def test_a_disabled_search_builds_no_adapter() -> None:
    """ENV-02: ``disabled`` calls nothing."""
    module = build(make_settings(websearch_mode="disabled"))
    assert module.service._engine is None
    assert module.service.provider == ""
    assert module.contribution.closers == []


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("websearch_provider", "google"),
        ("websearch_timeout_seconds", 31),
        ("websearch_timeout_seconds", 0),
        ("websearch_searches_per_user_per_minute", 0),
        ("websearch_searches_global_per_day", 0),
        ("websearch_max_concurrent_searches", 17),
    ],
)
def test_the_limits_and_the_provider_are_bounded(setting: str, value: Any) -> None:
    """WEB-03: the bounds on cost are bounded too."""
    with pytest.raises((ConfigError, ValueError)):
        make_settings(**{setting: value})
