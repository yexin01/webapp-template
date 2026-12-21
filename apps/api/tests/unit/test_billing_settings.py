"""Billing configuration: the Pro product and the bounds that protect shared capacity."""

from __future__ import annotations

from typing import Any

import pytest

from app.bootstrap import build_container
from app.kernel.infrastructure.config import ConfigError, Mode
from app.modules.billing.module import describe
from app.modules.billing.settings import BillingSettings, cancels_on_user_deleted, reconcile_applies
from app.settings import request_thread_reservations
from tests.conftest import PRICE_MONTHLY, PRODUCT_PRO, make_settings
from tests.unit.test_config import SECRET_MARKER
from tests.unit.test_platform_config import PRODUCTION, refusal, settings

SANDBOX = {"billing_mode": "sandbox", "stripe_secret_key": "sk_test_" + "o" * 24}


@pytest.mark.parametrize("product", [None, "", "price_test_monthly", "pro", "Prod_abc"])
def test_a_sandbox_needs_the_pro_product_as_a_stripe_product_id(product: str | None) -> None:
    with pytest.raises(ConfigError, match="STRIPE_PRODUCT_PRO is required and must be a Stripe product ID"):
        make_settings(**SANDBOX, stripe_product_pro=product)


def test_a_sandbox_with_the_pro_product_is_valid() -> None:
    assert make_settings(**SANDBOX).stripe_product_pro == PRODUCT_PRO


@pytest.mark.parametrize("product", [None, "", "prod_abc"])
def test_the_pro_product_is_optional_in_mock_mode(product: str | None) -> None:
    assert make_settings(stripe_product_pro=product).billing_mode.value == "mock"


def test_the_report_says_whether_the_pro_product_is_set() -> None:
    assert "Pro product: configured" in describe(make_settings()).details
    assert "Pro product: missing" in describe(make_settings(stripe_product_pro=None)).details


def test_the_worker_pool_keeps_a_connection_beside_billing_synchronization() -> None:
    """Synchronization may hold all but one worker connection (BILL-10), so one is too few."""
    with pytest.raises((ConfigError, ValueError)):
        make_settings(database_worker_pool_max_size=1)
    assert make_settings(database_worker_pool_max_size=2).database_worker_pool_max_size == 2


@pytest.mark.parametrize("value", [0, 17])
def test_stripe_call_concurrency_stays_well_below_the_server_threads(value: int) -> None:
    with pytest.raises(ConfigError, match="BILLING_MAX_CONCURRENT_STRIPE_CALLS"):
        make_settings(billing_max_concurrent_stripe_calls=value)
    assert make_settings().billing_max_concurrent_stripe_calls == 4


@pytest.mark.parametrize("value", [0, 1_001])
def test_portal_sessions_per_user_are_bounded(value: int) -> None:
    with pytest.raises(ConfigError, match="PORTAL_SESSIONS_PER_USER_PER_HOUR"):
        make_settings(portal_sessions_per_user_per_hour=value)
    assert make_settings().portal_sessions_per_user_per_hour == 20


@pytest.mark.parametrize(
    "value", ["https://payments.example.com", "payments.example.com/x", "payments", "Payments.Example.com", "a.b:8080"]
)
def test_a_custom_domain_is_a_bare_hostname(value: str) -> None:
    with pytest.raises(ConfigError, match="STRIPE_CUSTOM_DOMAIN must be a hostname"):
        make_settings(stripe_custom_domain=value)


def test_a_custom_domain_is_optional() -> None:
    assert make_settings().stripe_custom_domain is None
    assert make_settings(stripe_custom_domain="").stripe_custom_domain is None  # empty means unset
    assert make_settings(stripe_custom_domain="payments.example.com").stripe_custom_domain == "payments.example.com"


@pytest.mark.parametrize("value", [0, 1_001])
def test_user_syncs_per_hour_are_bounded(value: int) -> None:
    with pytest.raises(ConfigError, match="BILLING_SYNCS_PER_USER_PER_HOUR"):
        make_settings(billing_syncs_per_user_per_hour=value)
    assert make_settings().billing_syncs_per_user_per_hour == 30


@pytest.mark.parametrize(
    ("mode", "setting", "applies"),
    [
        (Mode.MOCK, None, False),  # there is no Stripe to compare with
        (Mode.SANDBOX, None, True),
        (Mode.LIVE, None, True),
        (Mode.MOCK, True, True),
        (Mode.SANDBOX, False, False),
        (Mode.LIVE, False, False),
    ],
)
def test_the_scheduled_job_applies_stripes_state_unless_billing_is_mocked_or_told_to_only_report(
    mode: Mode, setting: bool | None, applies: bool
) -> None:
    assert reconcile_applies(BillingSettings(billing_mode=mode, billing_reconcile_apply=setting)) is applies


@pytest.mark.parametrize(("value", "expected"), [("", None), ("true", True), ("false", False)])
def test_the_apply_setting_reads_true_false_and_empty_as_unset(
    monkeypatch: pytest.MonkeyPatch, value: str, expected: bool | None
) -> None:
    monkeypatch.setenv("BILLING_RECONCILE_APPLY", value)
    assert make_settings().billing_reconcile_apply is expected


@pytest.mark.parametrize(
    ("mode", "setting", "cancels"),
    [
        (Mode.MOCK, None, False),  # there is no Stripe subscription to end
        (Mode.SANDBOX, None, True),
        (Mode.LIVE, None, True),
        (Mode.MOCK, "cancel_at_period_end", True),
        (Mode.LIVE, "log", False),
    ],
)
def test_a_deleted_users_subscription_is_ended_at_the_period_end_unless_billing_is_mocked_or_told_to_log(
    mode: Mode, setting: str | None, cancels: bool
) -> None:
    assert cancels_on_user_deleted(BillingSettings(billing_mode=mode, billing_on_user_deleted=setting)) is cancels


@pytest.mark.parametrize(
    ("value", "expected"), [("", None), ("log", "log"), ("cancel_at_period_end", "cancel_at_period_end")]
)
def test_the_user_deleted_setting_reads_its_two_values_and_empty_as_unset(
    monkeypatch: pytest.MonkeyPatch, value: str, expected: str | None
) -> None:
    monkeypatch.setenv("BILLING_ON_USER_DELETED", value)
    assert make_settings().billing_on_user_deleted == expected


def test_any_other_value_of_the_user_deleted_setting_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BILLING_ON_USER_DELETED", "cancel_now")  # immediate cancellation is not built
    with pytest.raises(ConfigError, match="BILLING_ON_USER_DELETED"):
        make_settings()


# Live billing in a production deployment (moved from test_platform_config.py).


@pytest.mark.parametrize("prefix", ["sk_" + "test_", "rk_" + "test_"])
def test_live_billing_refuses_a_test_mode_stripe_key(prefix: str) -> None:
    """ENV-04: a production deployment must not start charging through a sandbox. The reverse is in test_config.py."""
    key = prefix + "x" * 24
    message = refusal(PRODUCTION, stripe_secret_key=key)
    assert "STRIPE_SECRET_KEY does not match BILLING_MODE=live" in message
    assert key not in message


@pytest.mark.parametrize("prefix", ["sk_" + "live_", "rk_" + "live_"])
def test_live_billing_takes_a_secret_or_a_restricted_live_key(prefix: str) -> None:
    assert settings(PRODUCTION, stripe_secret_key=prefix + "x" * 24).billing_mode.value == "live"


@pytest.mark.parametrize("product", [..., "", PRICE_MONTHLY, "pro"])
def test_live_billing_needs_the_pro_product_as_a_stripe_product_id(product: Any) -> None:
    assert "STRIPE_PRODUCT_PRO is required and must be a Stripe product ID" in refusal(
        PRODUCTION, stripe_product_pro=product
    )


def test_live_mode_rejected_outside_production() -> None:
    with pytest.raises(ConfigError, match="BILLING_MODE=live is only allowed"):
        make_settings(billing_mode="live")


def test_live_stripe_key_in_sandbox_mode_rejected_without_echoing_value() -> None:
    with pytest.raises(ConfigError) as excinfo:
        make_settings(billing_mode="sandbox", stripe_secret_key=SECRET_MARKER)
    message = str(excinfo.value)
    assert "STRIPE_SECRET_KEY does not match BILLING_MODE=sandbox" in message
    assert SECRET_MARKER not in message


def test_sandbox_billing_requires_prices_and_webhook_secret() -> None:
    with pytest.raises(ConfigError) as excinfo:
        make_settings(
            billing_mode="sandbox",
            stripe_secret_key="sk_test_only_abcdefghijklmnop",
            stripe_webhook_secret="",
            stripe_price_pro_monthly="",
        )
    message = str(excinfo.value)
    assert "STRIPE_WEBHOOK_SECRET" in message
    assert "STRIPE_PRICE_PRO_MONTHLY" in message


@pytest.mark.parametrize("worker_pool", [2, 3, 10])
def test_billing_reserves_as_many_threads_as_it_gives_synchronizations_slots(worker_pool: int) -> None:
    """BILL-10: synchronizations hold all but one worker connection across Stripe calls."""
    configured = make_settings(database_worker_pool_max_size=worker_pool)
    [reserved] = [r for r in request_thread_reservations(configured) if r.setting == "DATABASE_WORKER_POOL_MAX_SIZE"]
    container = build_container(configured)
    try:
        assert container.billing.service.sync_slots == reserved.threads == worker_pool - 1
    finally:
        container.close()
