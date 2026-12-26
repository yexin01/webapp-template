"""The values a browser may see (FLAG-05), by request. These routes are in every app: the tests declare flags of
their own, and nothing overrides them, so each answers its default whether or not an app stores overrides."""

from __future__ import annotations

from collections.abc import Collection
from typing import Any

import anyio
import httpx
import pytest

from app.bootstrap import build_container
from app.kernel.flags import Flag
from app.kernel.infrastructure.db import API_ROLE, WORKER_ROLE
from app.kernel.tenancy import ContextKind, Role, TenantContext
from app.modules.identity.domain import ExternalMembership
from tests.conftest import Harness, make_settings
from tests.waiter_places import waiting_for_a_connection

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
        return dict.fromkeys(keys, ctx.kind is ContextKind.ORGANIZATION)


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
    with pytest.raises(ValueError, match=r"flag 'tests\.shown_on' is declared twice"):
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
    with pytest.raises(ValueError, match=r"no module declared the flag 'tests\.nobody'"):
        h.container.kernel.flags.is_on(ctx, "tests.nobody")


@pytest.mark.parametrize("path", ["/api/v1/flags", f"/api/v1/orgs/{ORG}/flags"])
def test_many_pages_asking_at_once_wait_their_turn_and_none_is_refused(
    make_harness: Any, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    """Every page that asks about a flag reads them once, so many ask at once. They wait for the database without a
    thread, as every request that only reads it does, and none is answered 503 (ARCH-08, FLAG-05)."""
    harness: Harness = make_harness({"database_connect_timeout_seconds": 30})  # only ends a broken test
    harness.directory.set("user_a", [ExternalMembership(ORG, Role.MEMBER)])
    headers = harness.login("user_a")
    assert harness.client.get(path, headers=headers).status_code == 200  # the user and membership are stored
    database = harness.container.kernel.database
    burst = 2 * database.role_waiters_limits[API_ROLE]

    gates: list[anyio.Semaphore] = []
    semaphore = anyio.Semaphore

    def recorded(initial_value: int) -> anyio.Semaphore:
        gates.append(semaphore(initial_value))
        return gates[-1]

    monkeypatch.setattr(anyio, "Semaphore", recorded)
    pool = database._pool(API_ROLE)
    held = [pool.getconn() for _ in range(pool.max_size)]
    answered: list[int] = []

    async def together() -> None:
        transport = httpx.ASGITransport(app=harness.client.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:

            async def ask() -> None:
                answered.append((await client.get(path, headers=headers)).status_code)

            with anyio.fail_after(60):  # only ends a broken test
                async with anyio.create_task_group() as group:
                    for _ in range(burst):
                        group.start_soon(ask)
                    # Each is answered, waits for a connection, or waits for its turn.
                    while (
                        len(answered)
                        + waiting_for_a_connection(database, API_ROLE)
                        + sum(gate.statistics().tasks_waiting for gate in gates)
                        < burst
                    ):
                        await anyio.sleep(0.01)
                    while held:
                        pool.putconn(held.pop())

    try:
        anyio.run(together)
    finally:
        while held:
            pool.putconn(held.pop())
    assert answered == [200] * burst


def test_a_slow_read_of_the_flags_takes_no_place_from_other_requests(make_harness: Any) -> None:
    """The values are read on a worker connection, which other work may hold. A request that waits for one keeps no
    place among the admitted requests meanwhile, so requests that need none of those connections go on (FLAG-05)."""
    harness: Harness = make_harness({"database_connect_timeout_seconds": 30})  # only ends a broken test
    harness.directory.set("user_a", [])
    headers = harness.login("user_a")
    assert harness.client.get("/api/v1/projects", headers=headers).status_code == 200  # the user is stored
    database = harness.container.kernel.database

    class ReadOnAWorkerConnection(Recording):
        def values(self, ctx: TenantContext, keys: Collection[str]) -> dict[str, bool]:
            with database.transaction(WORKER_ROLE, {}) as conn:
                conn.execute("SELECT 1")
            return super().values(ctx, keys)

    harness.container.kernel.flags.connect(ReadOnAWorkerConnection())
    pool = database._pool(WORKER_ROLE)
    held = [pool.getconn() for _ in range(pool.max_size)]
    flags: list[int] = []
    projects: list[int] = []
    pages = database.api_pool_size  # as many as are admitted at once

    async def together() -> None:
        transport = httpx.ASGITransport(app=harness.client.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:

            async def ask_the_flags() -> None:
                flags.append((await client.get("/api/v1/flags", headers=headers)).status_code)

            async def list_the_projects() -> None:
                projects.append((await client.get("/api/v1/projects", headers=headers)).status_code)

            with anyio.fail_after(60):  # only ends a broken test
                async with anyio.create_task_group() as group:
                    for _ in range(pages):
                        group.start_soon(ask_the_flags)
                    while waiting_for_a_connection(database) < pages:
                        await anyio.sleep(0.01)
                    group.start_soon(list_the_projects)
                    with anyio.move_on_after(10):  # only ends a broken test: the answer needs no worker connection
                        while not projects:
                            await anyio.sleep(0.01)
                    answered_meanwhile = list(projects)
                    while held:
                        pool.putconn(held.pop())
                    assert answered_meanwhile == [200], "a list waited for the flags of other requests"

    try:
        anyio.run(together)
    finally:
        while held:
            pool.putconn(held.pop())
    assert flags == [200] * pages
