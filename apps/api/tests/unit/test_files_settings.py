"""The files configuration (FILE-01, ENV-02): what each mode needs, what refuses startup, and that no key is
ever quoted."""

from __future__ import annotations

from typing import Any

import pytest

from app.kernel.infrastructure.config import ConfigError
from app.settings import request_thread_reservations, reserved_request_threads
from tests.conftest import make_settings

KEY_ID = "AKIAIOSFODNN7EXAMPLE"
SECRET = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
S3 = {
    "files_s3_endpoint": "https://account.r2.cloudflarestorage.com",
    "files_s3_bucket": "files-bucket",
    "files_s3_access_key_id": KEY_ID,
    "files_s3_secret_access_key": SECRET,
}


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({"files_mode": "live"}, "FILES_MODE=live is only allowed when APP_ENV=production"),
        ({"files_mode": "sandbox"}, "FILES_S3_ENDPOINT is required"),
        ({"files_mode": "sandbox"}, "FILES_S3_BUCKET is required"),
        ({"files_mode": "sandbox"}, "FILES_S3_ACCESS_KEY_ID is required"),
        ({"files_mode": "sandbox"}, "FILES_S3_SECRET_ACCESS_KEY is required"),
        ({"files_s3_endpoint": "http://files.example.com"}, "FILES_S3_ENDPOINT must use https"),
        ({"files_s3_endpoint": "account.r2.cloudflarestorage.com"}, "FILES_S3_ENDPOINT must be a URL"),
        ({"files_s3_endpoint": "https://user:pw@store.example.com"}, "FILES_S3_ENDPOINT must be a URL"),
        ({"files_s3_endpoint": "https://store.example.com?x=1"}, "FILES_S3_ENDPOINT must be a URL"),
        ({"files_s3_endpoint": "https://store.example.com:abc"}, "FILES_S3_ENDPOINT must be a URL"),
        ({"files_s3_endpoint": "https://10.0.0.256"}, "FILES_S3_ENDPOINT must be a URL"),
        ({"files_s3_endpoint": "https://r\u00e9serve.example.com"}, "FILES_S3_ENDPOINT must be a URL"),
        ({"files_s3_endpoint": "http://[::ffff:127.0.0.1]:9000"}, "FILES_S3_ENDPOINT must use https"),
        ({"files_s3_bucket": "files/evil"}, "FILES_S3_BUCKET must be a bucket name"),
        ({"files_s3_region": "eu central"}, "FILES_S3_REGION must be a region name"),
        ({"files_s3_access_key_id": "AKIA /x"}, "FILES_S3_ACCESS_KEY_ID must be an access key ID"),
    ],
)
def test_the_settings_refuse_an_unusable_files_configuration(settings: dict[str, Any], message: str) -> None:
    with pytest.raises(ConfigError) as excinfo:
        make_settings(**settings)
    assert message in str(excinfo.value)
    assert SECRET not in str(excinfo.value)


@pytest.mark.parametrize("value", ["two words", "line\nbreak", "tab\there", "clé-0123"])
@pytest.mark.parametrize(
    ("setting", "message"),
    [
        ("files_s3_access_key_id", "FILES_S3_ACCESS_KEY_ID must be an access key ID"),
        ("files_s3_secret_access_key", "FILES_S3_SECRET_ACCESS_KEY must be printable ASCII"),
    ],
)
def test_a_key_that_no_call_could_be_signed_with_is_refused_without_echoing_it(
    setting: str, message: str, value: str
) -> None:
    """The ID goes into a header and a pasted line break makes every signature wrong: both are said at startup."""
    with pytest.raises(ConfigError) as refused:
        make_settings(files_mode="sandbox", **{**S3, setting: value})
    assert message in str(refused.value)
    assert value not in str(refused.value)


def test_mock_and_disabled_need_nothing_and_sandbox_takes_a_store() -> None:
    assert make_settings().files_mode.value == "mock"
    assert make_settings(files_mode="disabled").files_mode.value == "disabled"
    configured = make_settings(files_mode="sandbox", **S3)
    assert (configured.files_mode.value, configured.files_s3_region) == ("sandbox", "auto")
    # A store on this machine over http, such as MinIO, at any of this machine's addresses.
    for endpoint in ("http://127.0.0.1:9000", "http://127.0.0.2:9000", "http://[::1]:9000", "http://localhost:9000"):
        assert make_settings(files_mode="sandbox", **{**S3, "files_s3_endpoint": endpoint})


def test_completions_are_capped_but_hold_no_counted_thread() -> None:
    """They wait for the store on threads of their own: the bound is declared with 0."""
    settings = make_settings(files_max_concurrent_store_calls=64)
    [files] = [r for r in request_thread_reservations(settings) if r.setting == "FILES_MAX_CONCURRENT_STORE_CALLS"]
    assert files.threads == 0
    assert reserved_request_threads(settings) == reserved_request_threads(make_settings())
