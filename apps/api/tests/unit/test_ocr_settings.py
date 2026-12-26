"""OCR configuration (OCR-06, ENV-02): what startup refuses, what a setting builds, and what the composition root
closes. Nothing here calls a provider."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.kernel.diagnostics import IntegrationKey, IntegrationMode
from app.kernel.infrastructure.config import ConfigError, Mode
from app.modules.ocr.adapters import MistralRecognizer, MockRecognizer
from app.modules.ocr.module import OcrModule, build_ocr, describe
from app.modules.ocr.settings import OcrSettings, model_of, ocr_problems, ocr_reservations
from app.settings import request_thread_reservations
from tests.conftest import make_settings

KEY = "test-key-not-a-real-one"


def build(settings: Any, **overrides: Any) -> OcrModule:
    # The limiter is only handed on to the service; the gate of the status reads takes its size and wait from the
    # database.
    kernel = SimpleNamespace(rate_limiter=None, database=SimpleNamespace(api_pool_size=5, connect_timeout=3.0))
    auth = SimpleNamespace(authenticate=lambda: None, personal=lambda: None, organization=lambda: None)
    return build_ocr(settings, kernel, auth, overrides)


def test_the_default_is_the_mock_and_needs_no_key() -> None:
    """OCR-06, ENV-02: a clone works without an account."""
    assert OcrSettings().ocr_mode is Mode.MOCK
    settings = make_settings(ocr_mode="mock")
    assert (settings.ocr_mode, settings.ocr_provider) == (Mode.MOCK, "mistral")
    module = build(settings)
    assert isinstance(module.service._recognizer, MockRecognizer)
    assert (module.service.available, module.service.provider, module.service.model) == (True, "mock", "")
    assert module.contribution.closers == []


def test_the_defaults_are_the_bounds_the_specification_names() -> None:
    """Specification §15.3: 120 s; the first 50 pages of a file; 2 calls at once; 100 pages a day per user and 1,000
    for everyone."""
    settings = make_settings()
    assert settings.ocr_timeout_seconds == 120
    assert settings.ocr_max_pages_per_file == 50
    assert settings.ocr_max_concurrent_calls == 2
    assert settings.ocr_pages_per_user_per_day == 100
    assert settings.ocr_pages_global_per_day == 1_000


@pytest.mark.parametrize("mode", ["sandbox", "live"])
def test_a_provider_without_a_key_is_refused_at_startup_naming_the_settings(mode: str) -> None:
    with pytest.raises(ConfigError, match=r"OCR_API_KEY is required when OCR_MODE is sandbox or live"):
        make_settings(ocr_mode=mode)


@pytest.mark.parametrize("key", ["with space", "line\nbreak", "umlaut-ü"])
def test_a_key_that_cannot_go_in_a_header_is_refused_at_startup_without_echoing_it(key: str) -> None:
    with pytest.raises(ConfigError) as raised:
        make_settings(ocr_mode="sandbox", ocr_api_key=key)
    assert "OCR_API_KEY must be printable ASCII" in str(raised.value)
    assert key not in str(raised.value)


def test_a_key_builds_mistral_with_its_model_and_closes_its_client() -> None:
    module = build(make_settings(ocr_mode="sandbox", ocr_api_key=KEY))
    recognizer = module.service._recognizer
    assert isinstance(recognizer, MistralRecognizer)
    assert (module.service.provider, module.service.model) == ("mistral", "mistral-ocr-latest")
    assert recognizer._client.headers["authorization"] == f"Bearer {KEY}"
    assert recognizer._timeout == 120
    [close] = module.contribution.closers
    close()
    assert recognizer._client.is_closed


def test_a_model_that_is_set_takes_the_place_of_the_default() -> None:
    settings = make_settings(ocr_mode="sandbox", ocr_api_key=KEY, ocr_model="mistral-ocr-4-1")
    assert model_of(settings) == "mistral-ocr-4-1"
    module = build(settings)
    assert module.service.model == "mistral-ocr-4-1"
    module.contribution.closers[0]()


def test_a_disabled_reader_builds_no_adapter() -> None:
    module = build(make_settings(ocr_mode="disabled"))
    assert module.service._recognizer is None
    assert not module.service.available
    assert module.contribution.closers == []


def test_an_override_takes_the_place_of_the_adapter() -> None:
    recognizer = MockRecognizer()
    assert build(make_settings(ocr_mode="disabled"), text_recognizer=recognizer).service._recognizer is recognizer


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("ocr_provider", "tesseract"),
        ("ocr_timeout_seconds", 0),
        ("ocr_timeout_seconds", 241),
        ("ocr_max_pages_per_file", 0),
        ("ocr_max_pages_per_file", 1_001),
        ("ocr_max_concurrent_calls", 0),
        ("ocr_max_concurrent_calls", 17),
        ("ocr_pages_per_user_per_day", 0),
        ("ocr_pages_global_per_day", 0),
        ("ocr_model", "m" * 201),
    ],
)
def test_the_bounds_are_bounded(setting: str, value: Any) -> None:
    with pytest.raises((ConfigError, ValueError)):
        make_settings(**{setting: value})


@pytest.mark.parametrize("setting", ["ocr_pages_per_user_per_day", "ocr_pages_global_per_day"])
def test_a_day_that_holds_less_than_a_file_is_refused_naming_the_settings(setting: str) -> None:
    """A file of the most pages one may have would never be read."""
    with pytest.raises(ConfigError, match=f"{setting.upper()} must be at least OCR_MAX_PAGES_PER_FILE"):
        make_settings(ocr_mode="mock", **{setting: 49})
    make_settings(ocr_mode="mock", **{setting: 49, "ocr_max_pages_per_file": 49})


def test_a_disabled_reader_is_held_to_nothing_of_a_provider() -> None:
    settings = make_settings(ocr_mode="disabled", ocr_api_key="with space", ocr_pages_per_user_per_day=1)
    assert ocr_problems(settings, settings) == []


def test_the_request_threads_it_reserves_are_none_and_the_reason_is_said() -> None:
    settings = make_settings()
    [reservation] = ocr_reservations(settings)
    assert (reservation.setting, reservation.threads) == ("OCR_MAX_CONCURRENT_CALLS", 0)
    assert reservation.reason
    assert reservation in request_thread_reservations(settings)


@pytest.mark.parametrize(
    ("overrides", "details"),
    [
        (
            {"ocr_mode": "mock"},
            (
                "Mock provider: it reads no file",
                "Limits: 50 pages a file, 100 pages a day per user, 1000 pages a day overall",
            ),
        ),
        ({"ocr_mode": "disabled"}, ("Disabled: no provider is called",)),
        (
            {"ocr_mode": "sandbox", "ocr_api_key": KEY},
            (
                "Provider: mistral",
                "Model: mistral-ocr-latest",
                "Limits: 50 pages a file, 100 pages a day per user, 1000 pages a day overall",
            ),
        ),
    ],
)
def test_the_description_names_the_provider_the_model_and_the_limits_and_no_key(
    overrides: dict[str, Any], details: tuple[str, ...]
) -> None:
    info = describe(make_settings(**overrides))
    assert (info.key, info.name, info.mode) == (
        IntegrationKey.OCR,
        "Reading scans",
        IntegrationMode(overrides["ocr_mode"]),
    )
    assert info.details == details
    assert KEY not in repr(info)
