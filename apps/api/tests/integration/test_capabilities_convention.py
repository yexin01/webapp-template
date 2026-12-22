"""The ``can`` flags a page reads cannot be forgotten (docs/architecture.md, "Adding a feature").

A module whose domain defines ``Capabilities`` gives the web one flag per action it may offer: one field per
permission its write routes (POST, PUT, PATCH, DELETE) declare, named by the permission's verb. A write route added
without its flag passes every other test, and the page offers an action it cannot tell the caller is refused. A
route belongs to the module its endpoint is defined in. A module may exempt a verb, with the reason; an exemption
nothing needs fails, so the table stays true.
"""

# No ``from __future__ import annotations``: FastAPI must evaluate the probe route's dependency annotations.

import dataclasses
import importlib
import pkgutil
from collections import defaultdict
from typing import Annotated, Any
from uuid import UUID

import pytest
from fastapi import APIRouter, Depends

import app.modules
from app.kernel.authorization import ADMIN_ONLY, Permission, authorize
from app.kernel.http.auth import requires
from app.kernel.tenancy import TenantContext
from tests.conftest import Harness
from tests.integration.test_platform import _api_routes, _declarations

pytestmark = pytest.mark.db

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
# (module, verb) -> why a permission one of the module's write routes declares has no Capabilities field.
EXEMPT: dict[tuple[str, str], str] = {}
# pack:files:start
EXEMPT[("files", "read")] = "the download route is a POST because it makes an address: reading is what it takes"
# pack:files:end
# pack:rag:start
EXEMPT[("rag", "read")] = (
    "search and answer are POSTs because a query is content, not an address: reading is what it takes"
)
# pack:rag:end


def write_verbs(application: Any) -> dict[str, dict[str, list[str]]]:
    """Module -> permission verb -> the write routes that declare it, by the module their endpoint is defined in."""
    found: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for method, path, route, _ in _api_routes(list(application.routes)):
        parts = route.endpoint.__module__.split(".")
        if method in SAFE_METHODS or parts[:2] != ["app", "modules"]:
            continue  # reads offer no action; the platform's own routes (webhooks, jobs) belong to no module
        for requirement in _declarations(route.dependant):
            if isinstance(requirement, Permission):
                found[parts[2]][requirement.name.split(":", 1)[1]].append(f"{method} {path}")
    return found


def capability_fields(module: str) -> set[str] | None:
    domain = importlib.import_module(f"app.modules.{module}.domain")
    capabilities = getattr(domain, "Capabilities", None)
    return None if capabilities is None else {field.name for field in dataclasses.fields(capabilities)}


def convention_problems(application: Any) -> tuple[list[str], list[str]]:
    """What breaks the convention, and the modules it binds."""
    verbs = write_verbs(application)
    problems, checked, exemptions_used = [], [], set()
    for info in pkgutil.iter_modules(app.modules.__path__):
        if (fields := capability_fields(info.name)) is None:
            continue  # the convention binds a module once its domain defines Capabilities
        checked.append(info.name)
        declared = verbs.get(info.name, {})
        for verb in sorted(set(declared) - fields):
            if (info.name, verb) in EXEMPT:
                exemptions_used.add((info.name, verb))
            else:
                problems.append(f"{info.name}: {verb!r} is declared by {declared[verb]} and has no Capabilities field")
        problems += [
            f"{info.name}: Capabilities.{field} is declared by no write route"
            for field in sorted(fields - set(declared))
        ]
    problems += [
        f"{module}: the exemption of {verb!r} is not needed" for module, verb in sorted(set(EXEMPT) - exemptions_used)
    ]
    return problems, checked


def test_every_module_with_capabilities_has_a_flag_per_write_permission(harness: Harness) -> None:
    problems, checked = convention_problems(harness.client.app)
    assert problems == []
    assert "projects" in checked


def test_a_write_route_without_its_flag_is_reported(harness: Harness) -> None:
    """A rename added to the projects module, authorized and counted like its other writes, with no flag."""
    rename = Permission("project:rename", personal=True, org_roles=ADMIN_ONLY)
    auth = harness.container.identity.auth
    router = APIRouter(dependencies=[Depends(auth.authenticate), harness.container.kernel.limit_writes(auth)])

    @router.patch("/projects/{project_id}", status_code=204, dependencies=[requires(rename)])
    def rename_project(project_id: UUID, ctx: Annotated[TenantContext, Depends(auth.personal)]) -> None:
        authorize(ctx, rename)

    rename_project.__module__ = "app.modules.projects.routes"  # as if the projects module defined it
    harness.client.app.include_router(router, prefix="/api/v1")  # type: ignore[attr-defined]
    problems, _ = convention_problems(harness.client.app)
    assert problems == [
        "projects: 'rename' is declared by ['PATCH /api/v1/projects/{project_id}'] and has no Capabilities field"
    ]


def test_an_exemption_nothing_needs_is_reported(harness: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(EXEMPT, ("projects", "archive"), "no page offers it")
    problems, _ = convention_problems(harness.client.app)
    assert problems == ["projects: the exemption of 'archive' is not needed"]
