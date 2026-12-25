"""How a module says how its rows are written to a file and read back (CSV-01): ``app/kernel/row_formats.py``."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import pytest

from app.kernel.authorization import ALL_ROLES, Permission
from app.kernel.pagination import PageCursor
from app.kernel.row_formats import MAX_COLUMNS, Column, Row, RowFormat, RowFormats
from app.kernel.tenancy import TenantContext

# Permissions of a module of this test's own: the contract knows no module.
THING_READ = Permission("things:read", personal=True, org_roles=ALL_ROLES)
THING_CREATE = Permission("things:create", personal=True, org_roles=ALL_ROLES)


def nothing(ctx: TenantContext, limit: int, after: PageCursor | None) -> Sequence[Row]:
    return []


def accept(values: Mapping[str, Any]) -> None:
    return None


def save(ctx: TenantContext, values: Mapping[str, Any]) -> None:
    return None


def made(**changes: Any) -> RowFormat:
    given: dict[str, Any] = {
        "kind": "things",
        "label": "Things",
        "columns": (Column("name", "string", required=True), Column("created_at", "datetime", exported_only=True)),
        "read_permission": THING_READ,
        "page": nothing,
        "create_permission": THING_CREATE,
        "check": accept,
        "create": save,
        **changes,
    }
    return RowFormat(**given)


def test_a_format_names_its_kind_columns_and_use_cases() -> None:
    declared = made()

    assert (declared.kind, declared.label) == ("things", "Things")
    assert [column.name for column in declared.columns] == ["name", "created_at"]
    # An exported-only column is in the file, and no import reads it.
    assert [column.name for column in declared.importable_columns] == ["name"]
    assert declared.importable
    assert (declared.page, declared.check, declared.create) == (nothing, accept, save)


def test_a_format_without_a_create_is_for_export_only() -> None:
    declared = made(create=None, check=None, create_permission=None)

    assert not declared.importable
    assert declared.importable_columns == ()


@pytest.mark.parametrize(
    "kind", ["", "Things", "my things", "9things", "_things", "thing-s", "t" * 41, "things\n", 7, None], ids=repr
)
def test_a_kind_is_a_lower_case_word(kind: object) -> None:
    with pytest.raises(ValueError, match="lower-case word"):
        made(kind=kind)


@pytest.mark.parametrize("label", ["", " Things", "Things\nand more", "x" * 41, "Th\u200bings", None], ids=repr)
def test_a_label_is_one_short_line(label: object) -> None:
    with pytest.raises(ValueError, match="label"):
        made(label=label)


@pytest.mark.parametrize("name", ["", "Name", "a name", "1st", "n" * 65, "na\nme", None], ids=repr)
def test_a_column_name_is_a_lower_case_word(name: Any) -> None:
    with pytest.raises(ValueError, match="column name"):
        Column(name, "string")


def test_a_column_has_one_of_the_six_types() -> None:
    for known in ("string", "integer", "number", "boolean", "date", "datetime"):
        assert Column("a", known).type == known
    with pytest.raises(ValueError, match="type"):
        Column("a", "money")  # type: ignore[arg-type]


def test_an_exported_only_column_is_not_required_in_a_file() -> None:
    with pytest.raises(ValueError, match="exported only"):
        Column("id", "string", required=True, exported_only=True)


@pytest.mark.parametrize(
    "columns",
    [
        (),
        (Column("name", "string"), Column("name", "integer")),
        tuple(Column(f"c{i}", "string") for i in range(MAX_COLUMNS + 1)),
    ],
    ids=["none", "twice", "too many"],
)
def test_the_columns_are_1_to_50_each_named_once(columns: tuple[Column, ...]) -> None:
    with pytest.raises(ValueError, match="column"):
        made(columns=columns)


def test_fifty_columns_are_accepted() -> None:
    columns = tuple(Column(f"c{i}", "string") for i in range(MAX_COLUMNS))

    assert made(columns=columns).columns == columns


@pytest.mark.parametrize(
    "changes",
    [
        {"create": None},
        {"create_permission": None},
        {"check": None},
        {"create": None, "create_permission": None},
    ],
    ids=["no create", "no create permission", "no check", "a check but no create"],
)
def test_an_import_takes_a_permission_a_check_and_a_create_together(changes: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="together"):
        made(**changes)


def test_an_importable_format_takes_at_least_one_column_from_a_file() -> None:
    with pytest.raises(ValueError, match="column"):
        made(columns=(Column("id", "string", exported_only=True),))


@pytest.mark.parametrize(
    ("changes", "about"),
    [
        ({"read_permission": "things:read"}, "Permission"),
        ({"create_permission": "things:create"}, "Permission"),
        ({"page": None}, "function"),
        ({"create": "save"}, "function"),
    ],
    ids=repr,
)
def test_what_is_no_permission_or_function_is_refused(changes: dict[str, Any], about: str) -> None:
    with pytest.raises(ValueError, match=about):
        made(**changes)


def test_the_registry_keeps_the_formats_in_the_order_declared_and_finds_one_by_its_kind() -> None:
    formats = RowFormats()
    things, others = made(), made(kind="others")

    formats.register([things])
    formats.register([others])

    assert formats.all() == [things, others]
    assert formats.get("others") is others
    assert formats.get("absent") is None


def test_a_kind_declared_twice_is_refused() -> None:
    formats = RowFormats()
    formats.register([made()])

    with pytest.raises(ValueError, match="'things' is declared twice"):
        formats.register([made(label="Other things")])
