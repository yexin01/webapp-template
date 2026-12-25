"""Scholarly works configuration (SCH-01, ENV-02): what startup refuses, which adapter a setting picks, what it is
given, and what the composition root closes. Nothing here calls an index."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import Depends

from app.kernel.diagnostics import IntegrationKey, IntegrationMode
from app.kernel.infrastructure.config import ConfigError, Mode
from app.modules.scholar.adapters import CrossrefIndex, MockIndex, OpenAlexIndex, SemanticScholarIndex
from app.modules.scholar.module import ScholarModule, build_scholar, describe
from app.modules.scholar.settings import production_needs
from tests.conftest import make_settings
from tests.unit.test_platform_config import PRODUCTION, refusal
from tests.unit.test_platform_config import settings as deployed

KEY = "test-key-not-a-real-one"
ADDRESS = "canary.operator@example.com"
PROVIDERS = ["openalex", "crossref", "semantic_scholar"]
LIMITS = "Limits: 20/min and 500/day per user, 5000/day overall"


def build(settings: Any, **overrides: Any) -> ScholarModule:
    # Only handed on to the service and the routes: nothing here signs anyone in or reads the database.
    kernel = SimpleNamespace(
        rate_limiter=None, request_transaction=lambda: None, limit_writes=lambda auth: Depends(lambda: None)
    )
    auth = SimpleNamespace(authenticate=lambda: None, personal=lambda: None, organization=lambda: None)
    return build_scholar(settings, kernel, auth, overrides)  # type: ignore[arg-type]


def places(module: ScholarModule) -> int:
    """How many calls to the index the module's service lets be in flight at once."""
    in_flight = module.service._in_flight
    taken = 0
    while in_flight.acquire(blocking=False):
        taken += 1
    for _ in range(taken):
        in_flight.release()
    return taken


def test_the_default_is_the_mock_and_needs_no_key() -> None:
    """SCH-01, ENV-02: a clone works without an account."""
    settings = make_settings()
    assert (settings.scholar_mode, settings.scholar_provider) == (Mode.MOCK, "openalex")
    assert (settings.scholar_api_key, settings.scholar_contact_email) == (None, None)
    module = build(settings)
    assert isinstance(module.service._index, MockIndex)
    assert module.service.provider == "mock"
    assert module.contribution.closers == []


def test_the_bounds_on_cost_have_the_documented_defaults() -> None:
    """SCH-03, §15.3."""
    settings = make_settings()
    assert settings.scholar_timeout_seconds == 15
    assert settings.scholar_searches_per_user_per_minute == 20
    assert settings.scholar_searches_per_user_per_day == 500
    assert settings.scholar_searches_global_per_day == 5_000
    assert settings.scholar_max_concurrent_searches == 4


@pytest.mark.parametrize("provider", PROVIDERS)
def test_trying_a_real_index_needs_no_key_and_no_address(provider: str) -> None:
    """SCH-01: every index answers a caller it does not know, so ``sandbox`` asks for nothing; what production will
    ask for is known all the same, for the setup check to say."""
    settings = make_settings(scholar_mode="sandbox", scholar_provider=provider)
    assert settings.scholar_mode is Mode.SANDBOX
    [need] = production_needs(settings)
    assert f"when SCHOLAR_MODE is live and SCHOLAR_PROVIDER is {provider}" in need


@pytest.mark.parametrize(
    ("provider", "problem"),
    [
        ("openalex", "SCHOLAR_API_KEY is required when SCHOLAR_MODE is live and SCHOLAR_PROVIDER is openalex."),
        (
            "semantic_scholar",
            "SCHOLAR_API_KEY is required when SCHOLAR_MODE is live and SCHOLAR_PROVIDER is semantic_scholar.",
        ),
        (
            "crossref",
            "SCHOLAR_CONTACT_EMAIL is required when SCHOLAR_MODE is live and SCHOLAR_PROVIDER is crossref "
            "(or SCHOLAR_API_KEY, with Crossref's Metadata Plus).",
        ),
    ],
)
def test_production_is_refused_without_what_the_chosen_index_needs_naming_the_settings(
    provider: str, problem: str
) -> None:
    """SCH-01: without it the index's allowance is one the application shares with strangers."""
    message = refusal(PRODUCTION, scholar_provider=provider, scholar_api_key=..., scholar_contact_email=...)
    assert problem in message
    assert message.count("SCHOLAR_MODE") == 1  # this problem, and no other of the pack


@pytest.mark.parametrize(
    ("provider", "given"),
    [
        ("openalex", {"scholar_api_key": KEY}),
        ("semantic_scholar", {"scholar_api_key": KEY}),
        ("crossref", {"scholar_contact_email": ADDRESS}),
        ("crossref", {"scholar_api_key": KEY}),
        ("crossref", {"scholar_api_key": KEY, "scholar_contact_email": ADDRESS}),
    ],
)
def test_production_starts_with_what_the_chosen_index_needs(provider: str, given: dict[str, str]) -> None:
    """SCH-01."""
    values = {"scholar_api_key": ..., "scholar_contact_email": ..., **given}
    settings = deployed(PRODUCTION, scholar_provider=provider, **values)
    assert settings.scholar_mode is Mode.LIVE
    assert production_needs(settings) == []


@pytest.mark.parametrize("provider", ["openalex", "semantic_scholar"])
def test_an_address_does_not_stand_in_for_a_key_at_an_index_that_reads_none(provider: str) -> None:
    """SCH-01: only Crossref takes an address; the others would never see it."""
    message = refusal(PRODUCTION, scholar_provider=provider, scholar_api_key=..., scholar_contact_email=ADDRESS)
    assert f"SCHOLAR_API_KEY is required when SCHOLAR_MODE is live and SCHOLAR_PROVIDER is {provider}." in message
    assert ADDRESS not in message


def test_live_is_refused_outside_production_as_every_mode_is() -> None:
    """ENV-02."""
    with pytest.raises(ConfigError, match="SCHOLAR_MODE=live is only allowed when APP_ENV=production"):
        make_settings(scholar_mode="live", scholar_api_key=KEY)


@pytest.mark.parametrize("key", ["two words", "line\nbreak", "tab\there", "clé", "ends in a space "])
def test_a_key_that_cannot_go_in_a_header_is_refused_at_startup_without_echoing_it(key: str) -> None:
    """SCH-06: the message names the setting and holds none of its value."""
    with pytest.raises(ConfigError) as refused:
        make_settings(scholar_mode="sandbox", scholar_api_key=key)
    assert "SCHOLAR_API_KEY must be printable ASCII without spaces or line breaks" in str(refused.value)
    assert key not in str(refused.value)


@pytest.mark.parametrize(
    "address",
    [
        "canary.operator",  # no host
        "canary.operator@example",  # a host of one label
        "canary.operator@@example.com",
        "canary operator@example.com",
        " canary.operator@example.com",
        "canary.operator@example.com, canary.second@example.com",  # two addresses
        "Canary Operator <canary.operator@example.com>",  # a name beside it
        "(canary) canary.operator@example.com",  # a comment, which would close the header's own bracket early
        "canary.operator@example.com)",
        "canary.operator@example.com\r\nX-Canary: 1",  # a header of its own
        "canary.operator@example.com\n",
        "canary.operator@exämple.com",  # letters that no header carries as they are
        "canary.operator@-example.com",
        "canary.operator@example-.com",
        "canary.operator@example.com.",
        "canary.operator@example.c",
        "c" * 65 + "@example.com",  # the part before the @ is at most 64 characters
        "canary.operator@" + "a." * 120 + "com",  # an address is at most 254
    ],
)
def test_a_contact_address_that_is_not_one_address_is_refused_at_startup_without_echoing_it(address: str) -> None:
    """SCH-06: personal data never reaches an error, and what is not one address never reaches a header."""
    with pytest.raises(ConfigError) as refused:
        make_settings(scholar_contact_email=address)
    assert "SCHOLAR_CONTACT_EMAIL must be one email address, such as ops@example.com" in str(refused.value)
    assert address not in str(refused.value)
    assert "canary" not in str(refused.value).lower()


@pytest.mark.parametrize(
    "address", [ADDRESS, "ops+scholar@mail.example.org", "o_p-s%1@sub-domain.example.co", "a@b.co"]
)
def test_an_ordinary_address_is_accepted_in_any_mode(address: str) -> None:
    assert make_settings(scholar_contact_email=address).scholar_contact_email is not None


def test_the_key_and_the_address_are_not_in_what_the_settings_print() -> None:
    """SCH-06: both are secrets to every log line, the address because it is a person's."""
    settings = make_settings(scholar_mode="sandbox", scholar_api_key=KEY, scholar_contact_email=ADDRESS)
    for shown in (repr(settings), str(settings), repr(settings.scholar_contact_email)):
        assert KEY not in shown
        assert ADDRESS not in shown


@pytest.mark.parametrize(
    ("provider", "adapter"),
    [("openalex", OpenAlexIndex), ("crossref", CrossrefIndex), ("semantic_scholar", SemanticScholarIndex)],
)
def test_the_provider_setting_picks_the_adapter_and_its_client_is_closed_by_the_container(
    provider: str, adapter: type
) -> None:
    """SCH-01: a setting picks the adapter."""
    module = build(make_settings(scholar_mode="sandbox", scholar_provider=provider))
    index = module.service._index
    assert isinstance(index, adapter)
    assert module.service.provider == provider
    assert module.contribution.closers == [index.close]
    for closer in module.contribution.closers:
        closer()
    assert index._client.is_closed


def test_the_adapter_is_given_the_key_the_address_and_the_time_of_the_settings() -> None:
    """SCH-01: what the operator set is what the index is called with. Crossref reads both."""
    settings = make_settings(
        scholar_mode="sandbox",
        scholar_provider="crossref",
        scholar_api_key=KEY,
        scholar_contact_email=ADDRESS,
        scholar_timeout_seconds=7,
    )
    index = build(settings).service._index
    assert isinstance(index, CrossrefIndex)
    try:
        assert index._client.headers["crossref-api-key"] == f"Bearer {KEY}"
        assert index._client.headers["user-agent"].endswith(f"(mailto:{ADDRESS})")
        assert index._timeout == 7
    finally:
        index.close()


@pytest.mark.parametrize(
    ("given", "at_once"),
    [
        ({}, 1),  # a caller Crossref does not know
        ({"scholar_contact_email": ADDRESS}, 3),  # one that names an address
        ({"scholar_api_key": KEY}, 4),  # one with a key: the setting holds
        ({"scholar_contact_email": ADDRESS, "scholar_max_concurrent_searches": 2}, 2),  # the fewer of the two
    ],
)
def test_no_more_calls_are_in_flight_than_crossref_takes_from_the_caller_it_sees(
    given: dict[str, Any], at_once: int
) -> None:
    """SCH-03: the index's own bound holds beside the setting's."""
    module = build(make_settings(scholar_mode="sandbox", scholar_provider="crossref", **given))
    try:
        assert places(module) == at_once
    finally:
        for closer in module.contribution.closers:
            closer()


@pytest.mark.parametrize("provider", ["openalex", "semantic_scholar"])
def test_the_setting_alone_bounds_the_calls_to_an_index_that_names_no_bound(provider: str) -> None:
    module = build(make_settings(scholar_mode="sandbox", scholar_provider=provider))
    try:
        assert places(module) == 4
    finally:
        for closer in module.contribution.closers:
            closer()


def test_a_disabled_pack_builds_no_adapter() -> None:
    """ENV-02: ``disabled`` calls nothing."""
    module = build(make_settings(scholar_mode="disabled"))
    assert module.service._index is None
    assert module.service.provider == ""
    assert module.contribution.closers == []


def test_an_index_given_to_the_composition_root_is_the_one_used_and_is_not_closed_by_it() -> None:
    """ENV-08: a test's index wins over the settings, and whoever made it closes it."""
    given = MockIndex()
    module = build(make_settings(scholar_mode="sandbox"), scholar_index=given)
    assert module.service._index is given
    assert module.contribution.closers == []


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("scholar_provider", "google_scholar"),
        ("scholar_mode", "on"),
        ("scholar_timeout_seconds", 31),
        ("scholar_timeout_seconds", 0),
        ("scholar_searches_per_user_per_minute", 0),
        ("scholar_searches_per_user_per_minute", 601),
        ("scholar_searches_per_user_per_day", 0),
        ("scholar_searches_global_per_day", 0),
        ("scholar_max_concurrent_searches", 0),
        ("scholar_max_concurrent_searches", 17),
    ],
)
def test_the_limits_the_mode_and_the_index_are_bounded(setting: str, value: Any) -> None:
    """SCH-03: the bounds on cost are bounded too."""
    with pytest.raises((ConfigError, ValueError)):
        make_settings(**{setting: value})


# --- What the setup check and the /integrations page say of the pack ---------------------------------------------


def test_a_disabled_pack_says_that_no_index_is_called() -> None:
    info = describe(make_settings(scholar_mode="disabled"))
    assert (info.key, info.name, info.mode) == (IntegrationKey.SCHOLAR, "Scholarly works", IntegrationMode.DISABLED)
    assert info.details == ("Disabled: no index is called",)


def test_the_mock_says_so_with_the_limits() -> None:
    info = describe(make_settings())
    assert (info.mode, info.details) == (IntegrationMode.MOCK, ("Mock index", LIMITS))


@pytest.mark.parametrize(
    ("provider", "given", "known_as"),
    [
        ("openalex", {}, "without an API key (an allowance shared with others)"),
        ("openalex", {"scholar_contact_email": ADDRESS}, "without an API key (an allowance shared with others)"),
        ("openalex", {"scholar_api_key": KEY}, "with an API key"),
        ("semantic_scholar", {}, "without an API key (an allowance shared with others)"),
        ("semantic_scholar", {"scholar_api_key": KEY}, "with an API key"),
        ("crossref", {}, "without a contact address (one call at a time)"),
        ("crossref", {"scholar_contact_email": ADDRESS}, "naming the contact address"),
        ("crossref", {"scholar_api_key": KEY, "scholar_contact_email": ADDRESS}, "with an API key"),
    ],
)
def test_a_real_index_is_named_with_how_it_knows_the_caller_and_never_with_the_key_or_the_address(
    provider: str, given: dict[str, str], known_as: str
) -> None:
    """SCH-06: an operator reads whether a key or an address is sent, never what it is."""
    info = describe(make_settings(scholar_mode="sandbox", scholar_provider=provider, **given))
    assert (info.mode, info.details) == (IntegrationMode.SANDBOX, (f"Index: {provider}, {known_as}", LIMITS))
    assert KEY not in repr(info)
    assert ADDRESS not in repr(info)


def test_the_limits_shown_are_the_ones_set() -> None:
    settings = make_settings(
        scholar_searches_per_user_per_minute=3, scholar_searches_per_user_per_day=40, scholar_searches_global_per_day=90
    )
    assert describe(settings).details == ("Mock index", "Limits: 3/min and 40/day per user, 90/day overall")
