"""LLM configuration: which providers there are, what each needs, where a base URL may point, and the bounds that
protect the server's threads (ENV-02, LLM-16); which model makes vectors, and the budgets of a day (LLM-14, 15)."""

from __future__ import annotations

import re
from typing import Any

import pytest

from app.kernel.infrastructure.config import REPO_ROOT, ConfigError
from app.modules.llm.domain import NOT_CONFIGURED, Effort
from app.modules.llm.module import describe
from app.modules.llm.settings import LLMProviderName, LLMSettings, embedding_settings, llm_reservations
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


# ------------------------------------------------------------------------------------------------ effort (LLM-16)


def test_no_effort_is_named_until_someone_sets_it() -> None:
    """Each model has a level of its own, and an older one takes none."""
    assert LLMSettings().llm_effort is None
    assert not any("Effort" in detail for detail in describe(make_settings(**sandbox())).details)


@pytest.mark.parametrize("effort", ["low", "medium", "high", "xhigh", "max"])
def test_an_effort_is_one_of_the_levels_of_the_api(effort: str) -> None:
    settings = make_settings(**sandbox(llm_effort=effort))
    assert settings.llm_effort == Effort(effort)
    assert f"Effort: {effort}" in describe(settings).details


def test_an_effort_nobody_knows_is_refused() -> None:
    assert "llm_effort" in refused(**sandbox(llm_effort="maximum")).lower()


@pytest.mark.parametrize("mode", ["mock", "sandbox"])
@pytest.mark.parametrize("provider", [p for p in PROVIDERS if p != "anthropic"])
def test_an_effort_that_no_adapter_would_send_is_refused(provider: str, mode: str) -> None:
    """It would change nothing, without a word."""
    said = refused(**sandbox(llm_mode=mode, llm_provider=provider, llm_base_url=URL, llm_effort="low"))
    assert "LLM_EFFORT" in said
    make_settings(llm_mode="disabled", llm_provider=provider, llm_effort="low")  # nothing is read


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
        "http://[::ffff:127.0.0.1]:11434/v1",  # an IPv4 address written as an IPv6 one: some releases call it loopback
        "https://10.0.0.256/v1",  # no address, though it has the shape of one
        "https://r\u00e9seau.internal.example/v1",  # a name in another script is written in its xn-- form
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


# ------------------------------------------------------------------------------------------- embeddings (LLM-14)


@pytest.mark.parametrize(
    ("provider", "model"),
    [("openai", "text-embedding-3-small"), ("gemini", "gemini-embedding-2"), ("mistral", "mistral-embed")],
)
def test_vectors_come_from_the_chat_provider_where_it_offers_them(provider: str, model: str) -> None:
    chosen = embedding_settings(make_settings(**sandbox(llm_provider=provider, llm_base_url=URL)))
    assert chosen is not None
    assert (chosen.provider.value, chosen.model, chosen.base_url) == (provider, model, URL)
    assert chosen.api_key is not None
    assert chosen.api_key.get_secret_value() == KEY


@pytest.mark.parametrize("provider", ["anthropic", "openai_compatible"])
def test_no_vectors_where_the_chat_provider_names_no_model_for_them(provider: str) -> None:
    """Anthropic offers none, and a server of one's own may serve none: nothing is asked of the operator."""
    settings = make_settings(**sandbox(llm_provider=provider, llm_base_url=URL))
    assert embedding_settings(settings) is None


def test_a_compatible_server_makes_vectors_once_a_model_is_named() -> None:
    settings = make_settings(**sandbox(llm_provider="openai_compatible", llm_base_url=URL, llm_embedding_model="bge"))
    chosen = embedding_settings(settings)
    assert chosen is not None
    assert (chosen.provider.value, chosen.model, chosen.base_url) == ("openai_compatible", "bge", URL)


def test_another_provider_gets_nothing_of_the_chat_providers() -> None:
    """Its key and address are not sent to, or taken from, someone else."""
    said = refused(**sandbox(llm_provider="anthropic", llm_base_url=URL, llm_embedding_provider="openai"))
    assert "LLM_EMBEDDING_API_KEY" in said
    other = "embedding-key-not-real-" + "e" * 12
    chosen = embedding_settings(
        make_settings(**sandbox(llm_base_url=URL, llm_embedding_provider="openai", llm_embedding_api_key=other))
    )
    assert chosen is not None
    assert chosen.api_key is not None
    assert (chosen.api_key.get_secret_value(), chosen.base_url) == (other, None)


def test_settings_of_its_own_come_before_the_chat_providers() -> None:
    other = "embedding-key-not-real-" + "e" * 12
    chosen = embedding_settings(
        make_settings(
            **sandbox(
                llm_provider="openai",
                llm_base_url=URL,
                llm_embedding_provider="openai",
                llm_embedding_model="text-embedding-3-large",
                llm_embedding_api_key=other,
                llm_embedding_base_url="https://vectors.example.com/v1",
            )
        )
    )
    assert chosen is not None
    assert chosen.api_key is not None
    assert (chosen.model, chosen.api_key.get_secret_value()) == ("text-embedding-3-large", other)
    assert chosen.base_url == "https://vectors.example.com/v1"


ELSEWHERE = "https://vectors.example.com/v1"


def test_the_chat_key_is_not_sent_to_another_address() -> None:
    """Another address is another party until an embedding key says otherwise."""
    said = refused(**sandbox(llm_provider="openai", llm_base_url=URL, llm_embedding_base_url=ELSEWHERE))
    assert "LLM_EMBEDDING_API_KEY is required" in said
    assert "LLM_BASE_URL" in said
    assert KEY not in said
    said = refused(**sandbox(llm_provider="openai", llm_embedding_base_url=ELSEWHERE))  # the provider's own
    assert "LLM_EMBEDDING_API_KEY is required" in said
    mock = make_settings(**sandbox(llm_mode="mock", llm_provider="openai", llm_embedding_base_url=ELSEWHERE))
    chosen = embedding_settings(mock)
    assert chosen is not None
    assert (chosen.api_key, chosen.base_url) == (None, ELSEWHERE)


def test_a_compatible_server_at_another_address_is_called_without_the_chat_key() -> None:
    settings = make_settings(
        **sandbox(
            llm_provider="openai_compatible",
            llm_base_url=URL,
            llm_embedding_model="bge",
            llm_embedding_base_url=ELSEWHERE,
        )
    )
    chosen = embedding_settings(settings)
    assert chosen is not None
    assert (chosen.api_key, chosen.base_url) == (None, ELSEWHERE)


@pytest.mark.parametrize("address", [URL, URL + "/"])
def test_the_chat_key_serves_the_chats_own_address_named_again(address: str) -> None:
    settings = make_settings(**sandbox(llm_provider="openai", llm_base_url=URL, llm_embedding_base_url=address))
    chosen = embedding_settings(settings)
    assert chosen is not None
    assert chosen.api_key is not None
    assert chosen.api_key.get_secret_value() == KEY


def test_an_embedding_key_without_an_address_of_its_own_goes_to_the_chats() -> None:
    other = "embedding-key-not-real-" + "e" * 12
    settings = make_settings(**sandbox(llm_provider="openai", llm_base_url=URL, llm_embedding_api_key=other))
    chosen = embedding_settings(settings)
    assert chosen is not None
    assert chosen.api_key is not None
    assert (chosen.api_key.get_secret_value(), chosen.base_url) == (other, URL)


@pytest.mark.parametrize("mode", ["mock", "sandbox"])
def test_anthropic_offers_no_embeddings(mode: str) -> None:
    said = refused(**sandbox(llm_mode=mode, llm_embedding_provider="anthropic"))
    assert "LLM_EMBEDDING_PROVIDER" in said


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("llm_embedding_model", "text-embedding-3-small"),
        ("llm_embedding_api_key", KEY),
        ("llm_embedding_base_url", URL),
    ],
)
def test_a_setting_for_vectors_that_no_provider_would_read_is_refused(name: str, value: str) -> None:
    """It would leave search switched off without a word."""
    said = refused(**sandbox(llm_provider="anthropic", **{name: value}))
    assert "LLM_EMBEDDING_PROVIDER" in said
    assert name.upper() in said
    assert KEY not in said


def test_a_compatible_server_for_vectors_needs_its_model_and_address() -> None:
    said = refused(**sandbox(llm_provider="anthropic", llm_embedding_provider="openai_compatible"))
    assert "LLM_EMBEDDING_MODEL is required" in said
    assert "LLM_EMBEDDING_BASE_URL is required" in said
    assert "LLM_EMBEDDING_API_KEY" not in said  # a server of one's own may ask for none
    make_settings(
        **sandbox(llm_embedding_provider="openai_compatible", llm_embedding_model="bge", llm_embedding_base_url=URL)
    )
    said = refused(**sandbox(llm_provider="openai_compatible", llm_base_url=URL, llm_embedding_api_key=KEY))
    assert "LLM_EMBEDDING_MODEL" in said


@pytest.mark.parametrize("key", ["kéy-not-real", "key with a space"])
def test_an_embedding_key_that_cannot_go_into_a_header_is_refused_by_name_only(key: str) -> None:
    said = refused(**sandbox(llm_provider="openai", llm_embedding_api_key=key))
    assert "LLM_EMBEDDING_API_KEY" in said
    assert key not in said


@pytest.mark.parametrize("url", ["http://gateway.example.com/v1", "https://user:pw@gateway.example.com/v1"])
def test_an_embedding_address_is_held_to_the_same_rules(url: str) -> None:
    said = refused(**sandbox(llm_provider="openai", llm_embedding_base_url=url))
    assert "LLM_EMBEDDING_BASE_URL" in said
    assert "pw@" not in said


def test_a_disabled_integration_reads_no_setting_for_vectors() -> None:
    make_settings(llm_mode="disabled", llm_embedding_provider="anthropic", llm_embedding_base_url="nonsense")


# --------------------------------------------------------------------------------------------- budgets (LLM-15)


def test_the_budgets_of_a_day() -> None:
    settings = LLMSettings()
    assert (settings.llm_tokens_per_user_per_day, settings.llm_tokens_global_per_day) == (500_000, 5_000_000)


@pytest.mark.parametrize("name", ["llm_tokens_per_user_per_day", "llm_tokens_global_per_day"])
def test_a_budget_is_at_least_one_token(name: str) -> None:
    """``LLM_MODE=disabled`` is how calls are switched off."""
    assert name in refused(**{name: 0}).lower()


def test_the_web_reads_the_code_a_disabled_integration_answers() -> None:
    """The web's LLM card shows its "turned off" notice for this one error_code. The OpenAPI document types
    error_code as a string, so nothing else ties the two copies: renamed on one side, every suite and the contract
    check would still pass, and the card would show a failed check instead."""
    assert REPO_ROOT is not None
    card = REPO_ROOT / "apps" / "web" / "src" / "features" / "llm" / "llm-check.tsx"
    declared = re.search(r'^const NOT_CONFIGURED = "([^"]*)";$', card.read_text(encoding="utf-8"), re.MULTILINE)
    assert declared is not None, f"{card.name} no longer declares NOT_CONFIGURED as a string: tie its new form here"
    assert declared[1] == NOT_CONFIGURED
