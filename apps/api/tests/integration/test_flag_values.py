"""The values a browser may see (FLAG-05), by request. These routes are in every app, so the tests use nothing of the
``flags`` pack: they declare flags of their own, and nothing overrides them, so each answers its default with the pack
and without it."""

from __future__ import annotations

from collections.abc import Collection
from typing import Any

import pytest

from app.bootstrap import build_container
from app.kernel.flags import Flag
from app.kernel.tenancy import ContextKind, Role, TenantContext
from app.modules.identity.domain import ExternalMembership
from tests.conftest import Harness, make_settings

pytestmark = pytest.mark.db

ORG = "org_acme"
HIDDEN_ON = Flag("tests.secret_rollout", "A flag no browser may see, on by default.", default=True)
SHOWN_ON = Flag("tests.shown_on", "Shown, and on by default.", default=True, browser_visible=True)
SHOWN_OFF = Flag("tests.shown_off", "Shown, and off by default.", browser_visible=True)


def declare(h: Harness) -> None:
    h.container.kernel.flag_registry.register([HIDDEN_ON, SHOWN_ON, SHOWN_OFF])


def of_the_tests(body: dict[str, Any]) -> dict[str, bool]:
    return {key: value for key, value in body["flags"].items() if key.startswith("tests.")}


@pytest.mark.parametrize("path", ["/api/v1/flags", f"/api/v1/orgs/{ORG}/flags"])
def test_the_values_name_each_flag_the_browser_may_see_and_no_other(harness: Harness, path: str) -> None:
    declare(harness)
    harness.directory.set("user_a", [ExternalMembership(ORG, Role.MEMBER)])
    response = harness.client.get(path, headers=harness.login("user_a"))
    assert response.status_code == 200
    assert of_the_tests(response.json()) == {"tests.shown_on": True, "tests.shown_off": False}
    assert "secret_rollout" not in response.text


def test_the_values_of_an_organization_are_only_for_its_members(harness: Harness) -> None:
    declare(harness)
    harness.directory.set("user_a", [ExternalMembership(ORG, Role.ADMIN)])
    harness.directory.set("user_b", [ExternalMembership("org_other", Role.ADMIN)])
    outsider = harness.client.get(f"/api/v1/orgs/{ORG}/flags", headers=harness.login("user_b"))
    assert (outsider.status_code, outsider.json()["code"]) == (404, "NOT_FOUND")
    assert "tests." not in outsider.text
    assert harness.client.get(f"/api/v1/orgs/{ORG}/flags").status_code == 401
    assert harness.client.get("/api/v1/flags").status_code == 401


class Recording:
    """A store that answers on for an organization and off for a user, and keeps what it was asked."""

    def __init__(self) -> None:
        self.asked: list[tuple[ContextKind, list[str]]] = []

    def is_on(self, ctx: TenantContext, key: str) -> bool:
        return self.values(ctx, [key])[key]

    def values(self, ctx: TenantContext, keys: Collection[str]) -> dict[str, bool]:
        self.asked.append((ctx.kind, list(keys)))
        return {key: ctx.kind is ContextKind.ORGANIZATION for key in keys}


def test_each_route_asks_once_for_all_keys_in_the_context_of_its_path(make_harness: Any) -> None:
    store = Recording()
    h: Harness = make_harness(flags=store)
    declare(h)
    h.directory.set("user_a", [ExternalMembership(ORG, Role.MEMBER)])
    a = h.login("user_a")
    assert set(h.client.get("/api/v1/flags", headers=a).json()["flags"].values()) == {False}
    assert set(h.client.get(f"/api/v1/orgs/{ORG}/flags", headers=a).json()["flags"].values()) == {True}
    assert [kind for kind, _ in store.asked] == [ContextKind.PERSONAL, ContextKind.ORGANIZATION]
    for _, keys in store.asked:
        assert {"tests.shown_off", "tests.shown_on"} <= set(keys)
        assert "tests.secret_rollout" not in keys


def test_a_key_that_two_modules_declare_stops_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    from app import bootstrap

    build = bootstrap.build_projects

    def declaring_twice(*args: Any, **kwargs: Any) -> Any:
        module = build(*args, **kwargs)
        module.contribution.flags += [SHOWN_ON, Flag("tests.shown_on", "The same key, from another module.")]
        return module

    monkeypatch.setattr(bootstrap, "build_projects", declaring_twice)
    with pytest.raises(ValueError, match="flag 'tests.shown_on' is declared twice"):
        build_container(make_settings())


def test_a_module_asks_about_its_flag_through_the_kernel(monkeypatch: pytest.MonkeyPatch, make_harness: Any) -> None:
    """A flag a module contributes is declared when the app starts, and ``is_on`` answers its default where nothing
    overrides it; a key no module contributes is refused."""
    from app import bootstrap

    build = bootstrap.build_projects

    def declaring(*args: Any, **kwargs: Any) -> Any:
        module = build(*args, **kwargs)
        module.contribution.flags += [SHOWN_ON]
        return module

    monkeypatch.setattr(bootstrap, "build_projects", declaring)
    h: Harness = make_harness()
    ctx = h.context("user_a")
    assert h.container.kernel.flags.is_on(ctx, "tests.shown_on") is True
    with pytest.raises(ValueError, match="no module declared the flag 'tests.nobody'"):
        h.container.kernel.flags.is_on(ctx, "tests.nobody")
