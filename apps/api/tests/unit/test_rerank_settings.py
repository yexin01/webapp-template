"""Reranking configuration (RRK-01, ENV-02): what startup refuses, which adapter a setting picks and with which
model, where a call may be sent, and what the composition root closes. Nothing here calls a provider."""

from __future__ import annotations

import inspect
from types import SimpleNamespace
from typing import Any

import pytest

from app.kernel.diagnostics import IntegrationKey, IntegrationMode
from app.kernel.infrastructure.config import AppEnv, ConfigError, Mode
from app.modules.rerank import settings as rerank_settings
from app.modules.rerank.adapters import CohereReranker, CompatibleReranker, JinaReranker, MockReranker, VoyageReranker
from app.modules.rerank.adapters import http as adapter_http
from app.modules.rerank.module import RerankModule, build_rerank, describe
from app.modules.rerank.settings import RerankSettings, rerank_problems, rerank_reservations
from app.settings import request_thread_reservations
from tests.conftest import make_settings
from tests.unit.test_rerank_adapters import REFUSED_ADDRESSES, TAKEN_ADDRESSES

KEY = "test-key-not-a-real-one"
OWN_SERVER = "http://127.0.0.1:7997"
HOSTED = [
    ("cohere", CohereReranker, "rerank-v5.0-pro", "https://api.cohere.com"),
    ("voyage", VoyageReranker, "rerank-3", "https://api.voyageai.com"),
    ("jina", JinaReranker, "jina-reranker-v3.5", "https://api.jina.ai"),
]


def build(settings: Any, **overrides: Any) -> RerankModule:
    kernel = SimpleNamespace(rate_limiter=None)  # only handed on to the service
    auth = SimpleNamespace(personal=lambda: None, organization=lambda: None)
    return build_rerank(settings, kernel, auth, overrides)


def address_of(module: RerankModule) -> str:
    return str(module.service._reranker._client.base_url)


def test_the_default_is_the_mock_and_needs_no_key() -> None:
    """RRK-01, ENV-02: a clone works without an account."""
    settings = make_settings()
    assert (settings.rerank_mode, settings.rerank_provider) == (Mode.MOCK, "cohere")
    module = build(settings)
    assert isinstance(module.service._reranker, MockReranker)
    assert (module.service.provider, module.service.model) == ("mock", "shared-words")
    assert module.contribution.closers == []


@pytest.mark.parametrize("mode", ["sandbox", "live"])
@pytest.mark.parametrize("provider", ["cohere", "voyage", "jina"])
def test_a_provider_without_a_key_is_refused_at_startup_naming_the_settings(mode: str, provider: str) -> None:
    """RRK-01, ENV-02."""
    with pytest.raises(ConfigError, match=r"RERANK_API_KEY is required when RERANK_MODE is sandbox or live"):
        make_settings(rerank_mode=mode, rerank_provider=provider)


@pytest.mark.parametrize("mode", ["sandbox", "live"])
def test_a_server_of_ones_own_without_its_address_is_refused_at_startup_naming_the_settings(mode: str) -> None:
    """RRK-01: there is no address to guess."""
    with pytest.raises(ConfigError, match=r"RERANK_BASE_URL is required when RERANK_PROVIDER is compatible"):
        make_settings(rerank_mode=mode, rerank_provider="compatible", rerank_api_key=KEY)


def test_a_server_of_ones_own_may_ask_for_no_key_and_names_no_model() -> None:
    """RRK-01: RERANK_API_KEY and RERANK_MODEL are optional for ``compatible``; no key is no header."""
    module = build(make_settings(rerank_mode="sandbox", rerank_provider="compatible", rerank_base_url=OWN_SERVER))
    reranker = module.service._reranker
    assert isinstance(reranker, CompatibleReranker)
    assert (module.service.provider, module.service.model) == ("compatible", "")
    assert "authorization" not in reranker._client.headers
    assert address_of(module).rstrip("/") == OWN_SERVER
    module.contribution.closers[0]()


def test_a_server_of_ones_own_is_sent_the_key_and_the_model_that_are_set() -> None:
    settings = make_settings(
        rerank_mode="sandbox",
        rerank_provider="compatible",
        rerank_base_url=OWN_SERVER,
        rerank_api_key=KEY,
        rerank_model="BAAI/bge-reranker-v2-m3",
    )
    module = build(settings)
    assert module.service._reranker._client.headers["authorization"] == f"Bearer {KEY}"
    assert module.service.model == "BAAI/bge-reranker-v2-m3"
    module.contribution.closers[0]()


@pytest.mark.parametrize("key", ["two words", "line\nbreak", "tab\there", "clé"])
def test_a_key_that_cannot_go_in_a_header_is_refused_at_startup_without_echoing_it(key: str) -> None:
    """RRK-05: the message names the setting and holds none of its value."""
    with pytest.raises(ConfigError) as refused:
        make_settings(rerank_mode="sandbox", rerank_api_key=key)
    assert "RERANK_API_KEY must be printable ASCII" in str(refused.value)
    assert key not in str(refused.value)


@pytest.mark.parametrize(("provider", "adapter", "model", "address"), HOSTED)
def test_the_provider_setting_picks_the_adapter_its_model_and_its_address(
    provider: str, adapter: type, model: str, address: str
) -> None:
    """RRK-01: a setting picks the adapter; the model is the provider's current one unless RERANK_MODEL names one; and
    the client is closed by the container."""
    module = build(make_settings(rerank_mode="sandbox", rerank_provider=provider, rerank_api_key=KEY))
    reranker = module.service._reranker
    assert isinstance(reranker, adapter)
    assert (module.service.provider, module.service.model) == (provider, model)
    assert address_of(module).rstrip("/") == address
    assert reranker._client.headers["authorization"] == f"Bearer {KEY}"
    assert module.contribution.closers == [reranker.close]
    for closer in module.contribution.closers:
        closer()


@pytest.mark.parametrize(("provider", "_adapter", "_model", "_address"), HOSTED)
def test_a_model_and_an_address_that_are_set_take_the_place_of_the_providers_own(
    provider: str, _adapter: type, _model: str, _address: str
) -> None:
    """RRK-01: RERANK_MODEL, and RERANK_BASE_URL for a gateway or a regional endpoint."""
    settings = make_settings(
        rerank_mode="sandbox",
        rerank_provider=provider,
        rerank_api_key=KEY,
        rerank_model="another-model",
        rerank_base_url="https://gateway.internal.example/rerankers",
    )
    module = build(settings)
    assert module.service.model == "another-model"
    assert address_of(module).rstrip("/") == "https://gateway.internal.example/rerankers"
    module.contribution.closers[0]()


def test_a_disabled_reranker_builds_no_adapter_and_is_asked_for_nothing() -> None:
    """ENV-02: ``disabled`` calls nothing, so nothing of a provider is required."""
    module = build(make_settings(rerank_mode="disabled", rerank_provider="compatible"))
    assert module.service._reranker is None
    assert (module.service.provider, module.service.model) == ("", "")
    assert module.contribution.closers == []


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("rerank_provider", "google"),
        ("rerank_timeout_seconds", 31),
        ("rerank_timeout_seconds", 0),
        ("rerank_max_document_characters", 99),
        ("rerank_max_document_characters", 32_001),
        ("rerank_calls_per_user_per_minute", 0),
        ("rerank_calls_per_user_per_day", 0),
        ("rerank_calls_global_per_day", 0),
        ("rerank_max_concurrent_calls", 0),
        ("rerank_max_concurrent_calls", 17),
        ("rerank_model", "m" * 201),
    ],
)
def test_the_limits_and_the_provider_are_bounded(setting: str, value: Any) -> None:
    """RRK-02, RRK-03: the bounds on cost are bounded too."""
    with pytest.raises((ConfigError, ValueError)):
        make_settings(**{setting: value})


def test_the_defaults_are_the_bounds_the_specification_names() -> None:
    """Specification §15.3: 10 s; 100 documents of at most 4,000 characters; 60 a minute and 2,000 a day per user,
    20,000 a day for everyone."""
    settings = make_settings()
    assert settings.rerank_timeout_seconds == 10
    assert settings.rerank_max_document_characters == 4_000
    assert settings.rerank_calls_per_user_per_minute == 60
    assert settings.rerank_calls_per_user_per_day == 2_000
    assert settings.rerank_calls_global_per_day == 20_000
    assert settings.rerank_max_concurrent_calls == 4


# -- Where a call may be sent (RRK-01) ------------------------------------------------------------------------------


class TestTheAddress:
    """RRK-01: RERANK_BASE_URL is ``https``, except to this machine while APP_ENV is local or test. The settings and
    the adapters hold the same rule, each its own copy (a settings file imports nothing of its module)."""

    @pytest.mark.parametrize("url", REFUSED_ADDRESSES.values(), ids=REFUSED_ADDRESSES)
    @pytest.mark.parametrize("provider", ["compatible", "cohere"])
    def test_an_address_the_adapters_refuse_is_refused_at_startup_without_echoing_it(
        self, provider: str, url: str
    ) -> None:
        if not url:  # nothing set: the provider's own address, and for a server of one's own a missing setting
            url, provider = "", "compatible"
        with pytest.raises(ConfigError) as refused:
            make_settings(rerank_mode="sandbox", rerank_provider=provider, rerank_api_key=KEY, rerank_base_url=url)
        assert "RERANK_BASE_URL" in str(refused.value)
        if url:
            assert "RERANK_BASE_URL must be an https URL" in str(refused.value)
            assert url not in str(refused.value)

    def test_no_address_is_the_providers_own(self) -> None:
        settings = make_settings(
            rerank_mode="sandbox", rerank_provider="cohere", rerank_api_key=KEY, rerank_base_url=""
        )
        assert settings.rerank_base_url in (None, "")
        module = build(settings)
        assert address_of(module).rstrip("/") == "https://api.cohere.com"
        module.contribution.closers[0]()

    @pytest.mark.parametrize("url", TAKEN_ADDRESSES)
    def test_an_address_the_adapters_take_is_taken_at_startup(self, url: str) -> None:
        settings = make_settings(rerank_mode="sandbox", rerank_provider="compatible", rerank_base_url=url)
        build(settings).contribution.closers[0]()

    @pytest.mark.parametrize("url", [*TAKEN_ADDRESSES, *REFUSED_ADDRESSES.values()])
    def test_the_settings_and_the_adapters_read_an_address_alike(self, url: str) -> None:
        assert rerank_settings._scheme_and_host(url) == adapter_http._scheme_and_host(url)
        assert rerank_settings._is_provider_address(url, AppEnv.TEST) is adapter_http.may_be_sent(url)

    def test_the_two_copies_of_the_rule_are_the_same_text(self) -> None:
        """One that drifts would take at startup what the adapter refuses, or the other way round."""
        for name in ("_scheme_and_host", "_is_this_machine"):
            ours, theirs = getattr(rerank_settings, name), getattr(adapter_http, name)
            assert inspect.getsource(ours) == inspect.getsource(theirs), name
        assert (rerank_settings._LOOPBACK_V4, rerank_settings._LOOPBACK_V6) == (
            adapter_http._LOOPBACK_V4,
            adapter_http._LOOPBACK_V6,
        )

    @pytest.mark.parametrize(
        ("app_env", "taken"),
        [(AppEnv.LOCAL, True), (AppEnv.TEST, True), (AppEnv.PREVIEW, False), (AppEnv.PRODUCTION, False)],
    )
    @pytest.mark.parametrize("url", [OWN_SERVER, "http://localhost:7997", "http://[::1]:7997"])
    def test_http_to_this_machine_is_for_development_only(self, url: str, app_env: AppEnv, taken: bool) -> None:
        """A deployment has no reranker on its own machine: there, the address is https."""
        own = RerankSettings(rerank_mode=Mode.SANDBOX, rerank_provider="compatible", rerank_base_url=url)
        problems = rerank_problems(own, SimpleNamespace(app_env=app_env))
        assert any("RERANK_BASE_URL must be an https URL" in problem for problem in problems) is not taken

    @pytest.mark.parametrize("app_env", list(AppEnv))
    def test_https_is_taken_in_every_environment(self, app_env: AppEnv) -> None:
        own = RerankSettings(
            rerank_mode=Mode.SANDBOX, rerank_provider="compatible", rerank_base_url="https://rerank.internal.example"
        )
        assert not any(
            "RERANK_BASE_URL" in problem for problem in rerank_problems(own, SimpleNamespace(app_env=app_env))
        )

    def test_the_mock_is_held_to_it_too_and_a_disabled_reranker_is_not(self) -> None:
        """A wrong address is found before the mode is changed to one that uses it; ``disabled`` reads nothing."""
        with pytest.raises(ConfigError, match="RERANK_BASE_URL must be an https URL"):
            make_settings(rerank_mode="mock", rerank_base_url="http://rerank.internal.example")
        make_settings(rerank_mode="disabled", rerank_base_url="http://rerank.internal.example")


# pack:rag:start
# -- The knowledge base's switch (RRK-05) ---------------------------------------------------------------------------


@pytest.mark.parametrize(("written", "read"), [("true", True), ("false", False), ("0", False), ("1", True)])
def test_the_knowledge_bases_switch_is_read_as_yes_or_no(written: str, read: bool) -> None:
    assert make_settings(rerank_knowledge=written).rerank_knowledge is read


@pytest.mark.parametrize(
    ("settings", "given"),
    [
        ({}, False),  # the mock, the default: it never reorders what the knowledge base answers
        ({"rerank_mode": "disabled"}, False),
        ({"rerank_mode": "sandbox", "rerank_api_key": KEY}, True),
        ({"rerank_mode": "sandbox", "rerank_api_key": KEY, "rerank_knowledge": False}, False),
        ({"rerank_mode": "sandbox", "rerank_provider": "compatible", "rerank_base_url": OWN_SERVER}, True),
    ],
    ids=["the mock", "disabled", "set up", "set up, switched off", "a server of one's own"],
)
def test_the_knowledge_base_is_given_a_reranker_only_where_one_is_set_up(
    settings: dict[str, object], given: bool
) -> None:
    """RRK-05, ADR-0010 G5: where the search is, tests/integration/test_rag_rerank.py proves what that means."""
    assert make_settings().rerank_knowledge is True  # on by default: a provider's key is all it takes
    assert make_settings(**settings).reranks_knowledge is given
    assert RerankSettings(rerank_mode=Mode.LIVE).reranks_knowledge is True


def test_a_switch_that_is_neither_yes_nor_no_is_refused_at_startup() -> None:
    with pytest.raises((ConfigError, ValueError)):
        make_settings(rerank_knowledge="sometimes")


# pack:rag:end
# -- What the operator is told (RRK-01) -----------------------------------------------------------------------------


def test_the_request_threads_it_reserves_are_none_and_the_reason_is_said() -> None:
    """ADR-0003: a call runs on a thread of its own, or on the thread its caller already has."""
    settings = make_settings()
    [reservation] = rerank_reservations(settings)
    assert (reservation.setting, reservation.threads) == ("RERANK_MAX_CONCURRENT_CALLS", 0)
    assert reservation.reason
    assert reservation in request_thread_reservations(settings)


def test_the_description_names_the_provider_the_model_and_the_limits_and_no_secret() -> None:
    """RRK-05: the integrations page shows which provider and model are asked, never the key or the address."""
    settings = make_settings(
        rerank_mode="sandbox",
        rerank_provider="compatible",
        rerank_api_key=KEY,
        rerank_base_url="https://rerank.internal.example/v1",
        rerank_model="BAAI/bge-reranker-v2-m3",
    )
    info = describe(settings)
    assert (info.key, info.name, info.mode) == (IntegrationKey.RERANK, "Reranking", IntegrationMode.SANDBOX)
    assert info.details == (
        "Provider: compatible",
        "Model: BAAI/bge-reranker-v2-m3",
        "Limits: 60/min and 2000/day per user, 20000/day overall",
    )
    assert KEY not in repr(info)
    assert "rerank.internal.example" not in repr(info)


@pytest.mark.parametrize(
    ("overrides", "details"),
    [
        ({}, ("Mock provider", "Limits: 60/min and 2000/day per user, 20000/day overall")),
        ({"rerank_mode": "disabled"}, ("Disabled: no provider is called",)),
        (
            {"rerank_mode": "sandbox", "rerank_provider": "voyage", "rerank_api_key": KEY},
            ("Provider: voyage", "Model: rerank-3", "Limits: 60/min and 2000/day per user, 20000/day overall"),
        ),
        (
            {"rerank_mode": "sandbox", "rerank_provider": "compatible", "rerank_base_url": OWN_SERVER},
            (
                "Provider: compatible",
                "Model: the server's own",
                "Limits: 60/min and 2000/day per user, 20000/day overall",
            ),
        ),
    ],
)
def test_the_description_of_each_mode(overrides: dict[str, Any], details: tuple[str, ...]) -> None:
    assert describe(make_settings(**overrides)).details == details
