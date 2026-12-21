"""The doctor's configuration report of Stripe's settings (moved from test_doctor.py)."""

from __future__ import annotations

from collections.abc import Callable

from app import doctor
from tests.unit.test_doctor import env_file_fixture, example_with, run  # noqa: F401


def test_each_problem_is_on_its_own_line_and_names_variables_only(env_file: Callable[[str], str]) -> None:
    path = example_with(env_file, BILLING_MODE="sandbox", STRIPE_SECRET_KEY="sk_" + "live_" + "z" * 30)
    status, _, err = run(doctor.check_config, path)
    assert status == 1
    problem_lines = [line for line in err.splitlines() if line.startswith("  - ")]
    for name in (
        "STRIPE_SECRET_KEY",
        "STRIPE_WEBHOOK_SECRET",
        "STRIPE_PRICE_PRO_MONTHLY",
        "STRIPE_PRICE_PRO_YEARLY",
        "STRIPE_PRODUCT_PRO",
    ):
        assert any(line.startswith(f"  - {name}") for line in problem_lines), name
    assert all("; " not in line.removeprefix("  - ").split(" is a live key")[0] for line in problem_lines)
    assert "z" * 30 not in err
