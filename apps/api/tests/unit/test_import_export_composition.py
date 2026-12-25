"""Startup and the row formats the modules declare (CSV-01, TEN-02): a kind declared twice and a permission no module
registers each stop it, with what was opened closed."""

from __future__ import annotations

from typing import Any

import pytest

from app import bootstrap
from app.bootstrap import build_container
from app.kernel.authorization import ALL_ROLES, Permission
from app.kernel.row_formats import Column, Row, RowFormat
from app.modules.projects.domain import PROJECT_DELETE, PROJECT_READ
from tests.conftest import make_settings


def nothing(*_: object) -> tuple[Row, ...]:
    return ()


def format_of(kind: str, read: Permission = PROJECT_READ, create: Permission | None = None) -> RowFormat:
    imports = {} if create is None else {"create_permission": create, "check": nothing, "create": nothing}
    columns = (Column("name", "string"),)
    return RowFormat(kind=kind, label="Things", columns=columns, read_permission=read, page=nothing, **imports)


def also_declare(monkeypatch: pytest.MonkeyPatch, builder: str, declared: RowFormat) -> list[str]:
    """``bootstrap.<builder>`` returns a module that declares one more format. The list names the builder once its
    module is closed."""
    build = getattr(bootstrap, builder)
    closed: list[str] = []

    def build_and_declare(*args: Any, **kwargs: Any) -> Any:
        module = build(*args, **kwargs)
        module.contribution.row_formats.append(declared)
        module.contribution.closers.append(lambda: closed.append(builder))
        return module

    monkeypatch.setattr(bootstrap, builder, build_and_declare)
    return closed


def test_a_kind_declared_twice_stops_startup_and_closes_what_was_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    """A request names a kind, so two modules cannot share one."""
    closed = also_declare(monkeypatch, "build_identity", format_of("projects"))

    with pytest.raises(ValueError, match="row format 'projects' is declared twice"):
        build_container(make_settings())
    assert closed == ["build_identity"]


@pytest.mark.parametrize(
    ("read", "create"),
    [
        (Permission("things:read", personal=True, org_roles=ALL_ROLES), None),
        (PROJECT_READ, Permission("things:create", personal=True, org_roles=ALL_ROLES)),
        # A registered name with other grants is not registered: only an admin deletes a project.
        (PROJECT_READ, Permission(PROJECT_DELETE.name, personal=True, org_roles=ALL_ROLES)),
    ],
    ids=["read", "create", "other-grants"],
)
def test_a_format_whose_permission_no_module_registers_stops_startup(
    monkeypatch: pytest.MonkeyPatch, read: Permission, create: Permission | None
) -> None:
    """TEN-02: the permissions that list and create the rows are ones a module's ``domain.py`` defines, with their
    grants."""
    closed = also_declare(monkeypatch, "build_projects", format_of("things", read, create))

    refused = (create or read).name
    with pytest.raises(ValueError, match=f"row format 'things' declares {refused}"):
        build_container(make_settings())
    assert closed == ["build_projects"]
