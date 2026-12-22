"""LLM configuration: which providers there are, what each needs, where a base URL may point, and the bounds that
protect the server's threads (ENV-02, LLM-16)."""

from __future__ import annotations

from typing import Any

import pytest

from app.kernel.infrastructure.config import ConfigError
from app.modules.llm.settings import LLMProviderName, LLMSettings, llm_reservations
from tests.conftest import make_settings

KEY = "llm-key-not-real-" + "k" * 12
PROVIDERS = ["anthropic", "openai", "gemini", "mistral", "openai_compatible"]
URL = "https://gateway.example.com/v1"
NAMES = ("LLM_API_KEY", "LLM_MODEL", "LLM_BASE_URL")


def refused(**settings: Any) -> str:
    with pytest.raises((ConfigError, ValueError)) as refusal:
        make_settings(**settings)
    return str(refusal.value)


def sandbox(**settings: Any) -> dict[str, Any]:
    return {"llm_mode": "sandbox", "llm_api_key": KEY, "llm_model": "model-x", **settings}


def test_llm_concurrency_stays_well_below_the_server_threads() -> None:
    refused(llm_max_concurrent_checks=17)


def test_the_providers() -> None:
    assert [provider.value for provider in LLMProviderName] == PROVIDERS
    assert LLMSettings().llm_provider is LLMProviderName.ANTHROPIC


def test_the_defaults_of_a_call() -> None:
    settings = LLMSettings()
    assert settings.llm_base_url is None
    assert (settings.llm_answer_timeout_seconds, settings.llm_max_output_tokens) == (120, 8192)
    assert (settings.llm_max_input_characters, settings.llm_calls_per_user_per_minute) == (400_000, 60)
    assert settings.llm_max_concurrent_calls == 8


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("llm_answer_timeout_seconds", 601),
        ("llm_answer_timeout_seconds", 0),
        ("llm_max_output_tokens", 15),
        ("llm_max_input_characters", 0),
        ("llm_calls_per_user_per_minute", 0),
        ("llm_max_concurrent_calls", 0),
        ("llm_max_concurrent_calls", 65),
    ],
)
def test_bounds(name: str, value: int) -> None:
    assert name in refused(**{name: value}).lower()


def test_calls_in_flight_hold_no_request_thread() -> None:
    """A route runs a call on a thread of its own (design R2), so the bound reserves none of the request threads."""
    [_, calls] = llm_reservations(LLMSettings(llm_max_concurrent_calls=8))
    assert (calls.setting, calls.threads) == ("LLM_MAX_CONCURRENT_CALLS", 0)


@pytest.mark.parametrize("provider", PROVIDERS)
def test_mock_needs_nothing(provider: str) -> None:
    assert make_settings(llm_mode="mock", llm_provider=provider).llm_provider.value == provider


@pytest.mark.parametrize("provider", [p for p in PROVIDERS if p != "openai_compatible"])
def test_a_provider_needs_its_key_and_model(provider: str) -> None:
    said = refused(llm_mode="sandbox", llm_provider=provider)
    assert {name for name in NAMES if name in said} == {"LLM_API_KEY", "LLM_MODEL"}
    make_settings(**sandbox(llm_provider=provider))


def test_a_compatible_server_needs_its_address_and_model_but_no_key() -> None:
    said = refused(llm_mode="sandbox", llm_provider="openai_compatible")
    assert {name for name in NAMES if name in said} == {"LLM_BASE_URL", "LLM_MODEL"}
    make_settings(llm_mode="sandbox", llm_provider="openai_compatible", llm_model="m", llm_base_url=URL)


@pytest.mark.parametrize("key", ["kéy-not-real", "key with a space", "key\nnot-real", "ключ"])
def test_a_key_that_cannot_go_into_a_header_is_refused_by_name_only(key: str) -> None:
    said = refused(**sandbox(llm_api_key=key))
    assert "LLM_API_KEY" in said
    assert key not in said


@pytest.mark.parametrize(
    "url",
    [
        URL,
        "https://gateway.example.com",
        "https://eu.example.com:8443/openai",
        "https://[2001:db8::1]/v1",
        "http://localhost:11434/v1",
        "http://127.0.0.1:11434/v1",
        "http://127.1.2.3/v1",
        "http://[::1]:8000/v1",
    ],
)
def test_an_address_that_is_accepted(url: str) -> None:
    assert make_settings(**sandbox(llm_base_url=url)).llm_base_url == url


@pytest.mark.parametrize(
    "url",
    [
        "gateway.example.com/v1",
        "//gateway.example.com/v1",
        "ftp://gateway.example.com",
        "http://gateway.example.com/v1",
        "http://10.0.0.1/v1",
        "http://192.168.1.5:11434/v1",
        "http://0.0.0.0:11434/v1",
        "http://localhost.example.com/v1",
        "http://127.0.0.1.example.com/v1",
        "https://user:pw@gateway.example.com/v1",
        "https://token@gateway.example.com/v1",
        "https://gateway.example.com/v1?key=1",
        "https://gateway.example.com/v1?",
        "https://gateway.example.com/v1#frag",
        "https://gateway.example.com:99999/v1",
        "https://gateway.example.com /v1",
        "https:///v1",
        "http://[::1/v1",
    ],
)
def test_an_address_that_is_refused_without_repeating_it(url: str) -> None:
    said = refused(**sandbox(llm_base_url=url))
    assert "LLM_BASE_URL" in said
    assert not any(secret in said for secret in ("pw@", "key=1", "token"))


@pytest.mark.parametrize("env", ["preview", "production"])
def test_a_loopback_address_without_tls_is_for_local_and_test_only(env: str) -> None:
    said = refused(**sandbox(app_env=env, llm_base_url="http://localhost:11434/v1"))
    assert "LLM_BASE_URL" in said


def test_a_disabled_integration_does_not_read_its_address_or_key() -> None:
    make_settings(llm_mode="disabled", llm_base_url="nonsense", llm_api_key="ключ")


def test_an_address_is_checked_in_mock_mode_too() -> None:
    """It is wrong already, and would only be found out on the day the mode changes."""
    assert "LLM_BASE_URL" in refused(llm_mode="mock", llm_base_url="http://gateway.example.com")
