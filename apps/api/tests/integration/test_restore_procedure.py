"""The restore procedure follows the migrations (docs/operations.md, "Restore a dump into a new server").

A dump holds no roles, and it is restored without owners: the procedure, which scripts/restore-drill.mjs rehearses,
creates every role the migrations create, and supabase/restore/post-restore.sql hands back every object a migration
gave to another role.
"""

from __future__ import annotations

import re
from typing import Any

import psycopg

from app.kernel.infrastructure import migrations

# Every relation and function of schema app, with its owner. Functions come with the signature ALTER FUNCTION takes.
OWNERS = """
SELECT 'function', p.oid::regprocedure::text, pg_get_userbyid(p.proowner)::text
FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'app'
UNION ALL
SELECT 'relation', c.relname::text, pg_get_userbyid(c.relowner)::text
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'app'
"""


def owners(conn: psycopg.Connection[Any]) -> set[tuple[str, str, str]]:
    return {(str(kind), str(name), str(owner)) for kind, name, owner in conn.execute(OWNERS).fetchall()}


def created_roles() -> set[str]:
    found: set[str] = set()
    for migration in migrations.discover():
        code = re.sub(r"--[^\n]*", "", migration.path.read_text(encoding="utf-8"))
        found.update(re.findall(r"\bCREATE ROLE (\w+)", code))
    return found


def test_the_restore_drill_and_the_runbook_know_every_role_the_migrations_create() -> None:
    drill = migrations.repository_file("scripts", "restore-drill.mjs").read_text(encoding="utf-8")
    runbook = migrations.repository_file("docs", "operations.md").read_text(encoding="utf-8")
    section = runbook.partition("### Restore a dump into a new server")[2].partition("\n### ")[0]
    roles = created_roles()

    assert roles, "no migration creates a role: this guard reads nothing"
    assert section, "the runbook's restore section moved: update this guard"
    assert sorted(role for role in roles if f"CREATE ROLE {role} " not in drill) == []
    assert sorted(role for role in roles if f"'{role}'" not in drill) == [], "the drill does not compare these roles"
    assert sorted(role for role in roles if f"`{role}`" not in section) == []


def test_post_restore_hands_back_every_owner_that_a_restore_without_owners_loses(db: str) -> None:
    script = migrations.repository_file("supabase", "restore", "post-restore.sql").read_text(encoding="utf-8")
    with psycopg.connect(db) as conn:
        try:
            migrated = owners(conn)
            [(restoring,)] = conn.execute("SELECT current_user::text").fetchall()
            handed_over = [name for kind, name, owner in migrated if kind == "function" and owner != restoring]
            assert handed_over, "no function has another owner: this test restores nothing"
            # What pg_restore --no-owner leaves: everything belongs to the role that restored.
            for name in handed_over:
                conn.execute(f"ALTER FUNCTION {name} OWNER TO CURRENT_USER")  # type: ignore[arg-type]

            conn.execute(script)  # type: ignore[arg-type]

            assert owners(conn) == migrated
        finally:
            conn.rollback()
