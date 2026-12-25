"""Startup and the sources the modules declare (FIND-01): a kind declared twice, a page that is no path of this
application and a permission no module registers each stop it, with what was opened closed. A built application
asks the kinds in the order its modules were composed, and its routes take a place after the token is verified."""

from __future__ import annotations

from typing import Any

import anyio
import pytest

from app import bootstrap
from app.bootstrap import build_container
from app.kernel.authorization import ALL_ROLES, Permission
from app.kernel.http.auth import Requires
from app.kernel.search_sources import Found, SearchSource
from app.kernel.tenancy import TenantContext
from app.kernel.wiring import Contribution
from app.modules.app_search.domain import SEARCH_RUN  # pack:assistant
from app.modules.app_search.routes import Admission
from app.modules.projects.domain import PROJECT_READ
from app.modules.projects.service import ProjectService
from tests.conftest import make_settings
from tests.unit.test_app_search_admission import peak_inside


def nothing(ctx: TenantContext, query: str, limit: int) -> list[Found]:
    return []


def source(kind: str, permission: Permission = PROJECT_READ) -> SearchSource:
    return SearchSource(kind=kind, label=kind.capitalize(), permission=permission, search=nothing, path="/dashboard")


def also_declare(monkeypatch: pytest.MonkeyPatch, builder: str, declared: SearchSource) -> list[str]:
    """``bootstrap.<builder>`` returns a module that declares one more source. The list names the builder once its
    module is closed."""
    build = getattr(bootstrap, builder)
    closed: list[str] = []

    def build_and_declare(*args: Any, **kwargs: Any) -> Any:
        module = build(*args, **kwargs)
        module.contribution.search_sources.append(declared)
        module.contribution.closers.append(lambda: closed.append(builder))
        return module

    monkeypatch.setattr(bootstrap, builder, build_and_declare)
    return closed


def test_a_kind_declared_twice_stops_startup_and_closes_what_was_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    """FIND-01: a request names a kind, and an answer has one group for it, so two modules cannot share one."""
    closed = also_declare(monkeypatch, "build_identity", source("projects"))

    with pytest.raises(ValueError, match="search kind 'projects' is declared twice"):
        build_container(make_settings())
    assert closed == ["build_identity"]


def test_a_source_whose_permission_no_module_registers_stops_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    """TEN-02: the permission that reads the rows is one a module's ``domain.py`` defines, with its grants."""
    made_up = Permission("things:read", personal=True, org_roles=ALL_ROLES)
    closed = also_declare(monkeypatch, "build_projects", source("things", made_up))

    with pytest.raises(ValueError, match="search source 'things' declares things:read"):
        build_container(make_settings())
    assert closed == ["build_projects"]


def test_a_source_whose_page_is_no_path_of_this_application_stops_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    """FIND-01, SEC-14: the page of a hit is checked where the source is declared, before any request."""

    def elsewhere(self: ProjectService) -> SearchSource:
        return SearchSource("projects", "Projects", PROJECT_READ, self.search_titles, "https://example.com/projects")

    monkeypatch.setattr(ProjectService, "search_source", elsewhere)

    with pytest.raises(ValueError, match="the path of 'projects' is not a path of this application"):
        build_container(make_settings())


def test_a_built_application_asks_the_kinds_in_the_order_its_modules_were_composed() -> None:
    """FIND-01: the order of the groups in every answer. A module made by ``pnpm new:module`` adds its kind where
    it is composed; the kinds named here keep their order around it."""
    shipped = [
        "files",  # pack:files
        "projects",
        "documents",  # pack:rag
        "conversations",  # pack:assistant
    ]
    container = build_container(make_settings())
    try:
        kinds = [declared.kind for declared in container.app_search.sources.all()]
        assert [kind for kind in kinds if kind in shipped] == shipped
        assert len(set(kinds)) == len(kinds)
    finally:
        container.close()


def test_a_source_of_a_module_built_after_the_search_is_asked_too(monkeypatch: pytest.MonkeyPatch) -> None:
    """The sources are read once every module is built, the ones built from the finished container among them."""
    late = Contribution(search_sources=[source("latecomers")])
    real = bootstrap.Container.contributions
    monkeypatch.setattr(bootstrap.Container, "contributions", lambda self: [*real(self), late])

    container = build_container(make_settings())
    try:
        assert container.app_search.sources.all()[-1].kind == "latecomers"
    finally:
        container.close()


# pack:assistant:start
def test_the_search_is_one_of_the_tools_the_modules_offer() -> None:
    """FIND-06, AST-04: it needs the search's own permission, and what it returns is text somebody else wrote."""
    container = build_container(make_settings())
    try:
        [tool] = [tool for tool in container.model_tools() if tool.name == "search_app"]
        assert tool.requirement is SEARCH_RUN
        assert tool.untrusted is True
    finally:
        container.close()


# pack:assistant:end
def test_both_routes_take_a_place_after_the_token_is_verified_and_before_the_search_is_counted() -> None:
    """FIND-03: a caller without a valid token never waits for a place, and a burst of searches waits at the gate,
    which holds no thread, not on threads that wait for the counter's connection. As many searches run at once as
    request transactions (``DATABASE_POOL_MAX_SIZE``), each waiting as long for its place."""
    container = build_container(make_settings(database_pool_max_size=2, database_connect_timeout_seconds=4))
    try:
        authenticate = container.identity.auth.authenticate
        [router] = container.app_search.contribution.routers
        seen: list[str] = []
        gates: list[Admission] = []
        for route in router.routes:
            calls = [dependency.call for dependency in route.dependant.dependencies]  # type: ignore[attr-defined]
            [place] = [i for i, call in enumerate(calls) if isinstance(getattr(call, "__self__", None), Admission)]
            [declared] = [i for i, call in enumerate(calls) if isinstance(call, Requires)]
            # The count is the service's first step once the permission holds: inside the handler, after them all.
            assert calls.index(authenticate) < place < declared, route.path  # type: ignore[attr-defined]
            gates.append(calls[place].__self__)
            seen.append(route.path)  # type: ignore[attr-defined]
        assert seen == ["/search", "/orgs/{org_id}/search"]
        assert gates[0] is gates[1]  # one gate for both routes
        assert anyio.run(peak_inside, gates[0], 5) == 2
        assert gates[0]._wait_seconds == 4
    finally:
        container.close()
