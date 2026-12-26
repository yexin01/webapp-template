"""The composition root fails loudly where a test would otherwise run on something it did not mean to inject."""

from __future__ import annotations

import pytest

from app.bootstrap import build_container
from app.kernel.wiring import Overrides, pick
from app.modules.billing.adapters.fakes import InMemoryBillingProvider  # pack:stripe
from app.modules.identity.adapters.fakes import StaticMembershipDirectory
from tests.conftest import make_settings


def test_a_misspelled_override_is_refused_by_name() -> None:
    """``directroy`` would be ignored, and the test would run on the settings' directory instead."""
    with pytest.raises(TypeError, match="directroy"):
        build_container(make_settings(), directroy=StaticMembershipDirectory())


def test_every_unknown_override_is_named() -> None:
    with pytest.raises(TypeError, match=r"analytcs, directroy$"):
        build_container(make_settings(), directroy=1, analytcs=2)


def test_known_overrides_build_a_container() -> None:
    directory = StaticMembershipDirectory()
    container = build_container(
        make_settings(),
        directory=directory,
        billing_provider=InMemoryBillingProvider(),  # pack:stripe
    )
    try:
        assert container.identity.resolver._directory is directory
        assert container.billing.service is not None  # pack:stripe
        built_from_the_modules = [
            container.flag_values,
            container.diagnostics,
            container.mcp,  # pack:mcp
            container.assistant,  # pack:assistant
        ]
        # The flag values' routes are a contribution of their own, which holds no module (FLAG-05).
        assert len(container.contributions()) == len(container.module_contributions()) + len(built_from_the_modules)
    finally:
        container.close()


def test_overrides_report_only_what_no_builder_asked_for() -> None:
    overrides = Overrides({"clock": 1, "verifier": 2, "directory": None})
    assert pick(overrides, "clock", lambda: 0) == 1
    assert pick(overrides, "directory", lambda: 0) is None  # an explicit None is an override
    assert pick(overrides, "analytics", lambda: 3) == 3
    assert overrides.unread() == ["verifier"]


@pytest.mark.parametrize("name", ["app_evn", "DATABASE_POOL_MAX_SIZ"])
def test_a_misspelled_setting_is_refused_by_name(name: str) -> None:
    with pytest.raises(TypeError, match=name):
        make_settings(**{name: "sandbox"})
