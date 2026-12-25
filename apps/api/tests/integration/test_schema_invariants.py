"""Schema fitness: invariants that a new migration can break without any other test noticing.

Each check reads the catalog of the migrated test database and must find
nothing. Each also runs in a transaction that adds objects breaking it, and
is then rolled back: the check must report exactly those objects, so a check
that can no longer see anything fails instead of passing forever.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import psycopg
import pytest

pytestmark = pytest.mark.db


@dataclass(frozen=True)
class Check:
    query: str  # each row it returns is a violation
    breaking: str  # statements that add objects which break the invariant, and objects that keep it
    reported: list[tuple[Any, ...]]  # what the check must report about them


CHECKS = {
    # A row deleted from the parent makes PostgreSQL look for the rows that reference it: without an index led by the
    # key's columns, that is a scan of the child for every row deleted, under the delete's locks. Only parents a
    # runtime role may delete from count. No runtime role deletes users or organizations (DEC-004: the template has
    # no deletion feature), so the keys that reference them are outside the rule.
    "indexed foreign keys": Check(
        query="""
            SELECT con.conrelid::regclass::text, con.conname::text
            FROM pg_constraint con JOIN pg_namespace n ON n.oid = con.connamespace
            WHERE con.contype = 'f' AND n.nspname = 'app'
              AND (has_table_privilege('app_api', con.confrelid, 'DELETE')
                   OR has_table_privilege('app_worker', con.confrelid, 'DELETE'))
              AND NOT EXISTS (  -- an index whose leading columns are the key's, in any order; a partial one counts
                SELECT 1 FROM pg_index i
                WHERE i.indrelid = con.conrelid AND i.indisvalid
                  AND (i.indkey::int2[])[0:cardinality(con.conkey) - 1] @> con.conkey
                  AND (i.indkey::int2[])[0:cardinality(con.conkey) - 1] <@ con.conkey
              )
            ORDER BY 1, 2
        """,
        breaking="""
            CREATE TABLE app.check_parent (id bigint PRIMARY KEY, other bigint, UNIQUE (id, other));
            GRANT DELETE ON app.check_parent TO app_worker;
            CREATE TABLE app.check_child (
              id bigint PRIMARY KEY, a bigint, b bigint, c bigint, d bigint,
              unindexed bigint CONSTRAINT check_unindexed REFERENCES app.check_parent,
              partial bigint CONSTRAINT check_partial_index REFERENCES app.check_parent,
              CONSTRAINT check_any_order FOREIGN KEY (b, a) REFERENCES app.check_parent (id, other),
              CONSTRAINT check_led_by_another FOREIGN KEY (c, d) REFERENCES app.check_parent (id, other),
              of_user uuid CONSTRAINT check_of_user REFERENCES app.users
            );
            CREATE INDEX ON app.check_child (partial) WHERE partial IS NOT NULL;
            CREATE INDEX ON app.check_child (a, b);
            CREATE INDEX ON app.check_child (c);
            CREATE INDEX ON app.check_child (a, c, d);
        """,
        reported=[("app.check_child", "check_led_by_another"), ("app.check_child", "check_unindexed")],
    ),
    "keys and row-level security": Check(
        query="""
            SELECT c.oid::regclass::text, p.problem
            FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            CROSS JOIN LATERAL (VALUES
              ('no primary key', NOT EXISTS (SELECT 1 FROM pg_constraint k WHERE k.conrelid = c.oid AND k.contype = 'p')),
              ('row-level security off', NOT c.relrowsecurity),
              ('row-level security not forced', NOT c.relforcerowsecurity)
            ) AS p(problem, found)
            WHERE n.nspname = 'app' AND c.relkind IN ('r', 'p') AND p.found
            ORDER BY 1, 2
        """,
        breaking="""
            CREATE TABLE app.check_keyless (n int);
            ALTER TABLE app.check_keyless ENABLE ROW LEVEL SECURITY, FORCE ROW LEVEL SECURITY;
            CREATE TABLE app.check_partitioned (id bigint PRIMARY KEY) PARTITION BY RANGE (id);
            CREATE TABLE app.check_unforced (id bigint PRIMARY KEY);
            ALTER TABLE app.check_unforced ENABLE ROW LEVEL SECURITY;
            CREATE TABLE app.check_kept (id bigint PRIMARY KEY);
            ALTER TABLE app.check_kept ENABLE ROW LEVEL SECURITY, FORCE ROW LEVEL SECURITY;
        """,
        reported=[
            ("app.check_keyless", "no primary key"),
            ("app.check_partitioned", "row-level security not forced"),
            ("app.check_partitioned", "row-level security off"),
            ("app.check_unforced", "row-level security not forced"),
        ],
    ),
    # A view runs with its owner's rights unless it is security_invoker, and a materialized view or a foreign table
    # has no row-level security at all: granted to a runtime role, each would show every tenant's rows.
    "relations row-level security cannot filter": Check(
        query="""
            SELECT c.oid::regclass::text,
                   CASE c.relkind WHEN 'v' THEN 'view without security_invoker'
                                  WHEN 'm' THEN 'materialized view' ELSE 'foreign table' END
            FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'app' AND c.relkind IN ('v', 'm', 'f')
              AND NOT (c.relkind = 'v' AND EXISTS (  -- true, on, 1 and the other spellings of a boolean
                SELECT 1 FROM unnest(c.reloptions) AS o(setting)
                WHERE split_part(o.setting, '=', 1) = 'security_invoker' AND split_part(o.setting, '=', 2)::boolean
              ))
              AND EXISTS (
                SELECT 1 FROM unnest(ARRAY['app_api', 'app_worker', 'app_login']) AS r(name)
                WHERE has_table_privilege(r.name, c.oid, 'SELECT,INSERT,UPDATE,DELETE')
                   OR has_any_column_privilege(r.name, c.oid, 'SELECT,INSERT,UPDATE')
              )
            ORDER BY 1
        """,
        breaking="""
            CREATE VIEW app.check_owner_view AS SELECT id FROM app.projects;
            CREATE VIEW app.check_invoker_view WITH (security_invoker = on) AS SELECT id FROM app.projects;
            CREATE VIEW app.check_ungranted_view AS SELECT id FROM app.projects;
            CREATE VIEW app.check_column_view AS SELECT id, org_id FROM app.projects;
            CREATE MATERIALIZED VIEW app.check_copy AS SELECT id FROM app.projects;
            GRANT SELECT ON app.check_owner_view, app.check_invoker_view, app.check_copy TO app_api;
            GRANT SELECT (org_id) ON app.check_column_view TO app_worker;
        """,
        reported=[
            ("app.check_column_view", "view without security_invoker"),
            ("app.check_copy", "materialized view"),
            ("app.check_owner_view", "view without security_invoker"),
        ],
    ),
    # A SECURITY DEFINER function runs with its owner's rights: it must not look names up through the caller's
    # search_path, must not be open to every role on the server, and its owner must not bypass row-level security.
    # No runtime role may act as its owner either: the owner can replace what the function does, or drop it.
    "security definer functions": Check(
        query="""
            SELECT p.oid::regprocedure::text, x.problem
            FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace JOIN pg_roles o ON o.oid = p.proowner
            CROSS JOIN LATERAL (VALUES
              ('search_path not pinned',
               NOT EXISTS (SELECT 1 FROM unnest(p.proconfig) AS s(setting) WHERE s.setting LIKE 'search_path=%')),
              ('PUBLIC may execute it',
               EXISTS (SELECT 1 FROM aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) AS a
                       WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE')),
              ('its owner bypasses row-level security', o.rolsuper OR o.rolbypassrls),
              ('a runtime role can act as its owner',
               EXISTS (SELECT 1 FROM pg_roles r
                       WHERE r.rolname IN ('app_api', 'app_worker', 'app_login')
                         AND pg_has_role(r.oid, p.proowner, 'MEMBER')))
            ) AS x(problem, found)
            WHERE n.nspname = 'app' AND p.prosecdef AND x.found
            ORDER BY 1, 2
        """,
        # Owned by the test database's administrator: a superuser, or the BYPASSRLS postgres of Supabase's image. A
        # function nobody granted or revoked anything on has the default privileges, which let PUBLIC execute it. The
        # last is handed to the worker role, as the membership lock was until migration 20261212000100 gave it an
        # owner of its own (DB-06).
        breaking="""
            CREATE FUNCTION app.check_definer() RETURNS int LANGUAGE sql SECURITY DEFINER AS 'SELECT 1';
            GRANT EXECUTE ON FUNCTION app.check_definer() TO PUBLIC;
            CREATE FUNCTION app.check_default_privileges() RETURNS int LANGUAGE sql SECURITY DEFINER
              SET search_path = '' AS 'SELECT 1';
            CREATE FUNCTION app.check_invoker() RETURNS int LANGUAGE sql AS 'SELECT 1';
            CREATE FUNCTION app.check_runtime_owned() RETURNS int LANGUAGE sql SECURITY DEFINER
              SET search_path = '' AS 'SELECT 1';
            REVOKE ALL ON FUNCTION app.check_runtime_owned() FROM PUBLIC;
            GRANT CREATE ON SCHEMA app TO app_worker;
            ALTER FUNCTION app.check_runtime_owned() OWNER TO app_worker;
        """,
        reported=[
            ("app.check_default_privileges()", "PUBLIC may execute it"),
            ("app.check_default_privileges()", "its owner bypasses row-level security"),
            ("app.check_definer()", "PUBLIC may execute it"),
            ("app.check_definer()", "its owner bypasses row-level security"),
            ("app.check_definer()", "search_path not pinned"),
            ("app.check_runtime_owned()", "a runtime role can act as its owner"),
        ],
    ),
    # A timestamp without a time zone means whatever the session's time zone says; json keeps the text as it came,
    # and cannot be compared or indexed. Arrays of them, and domains over them, count.
    "column types": Check(
        query="""
            SELECT format('%s.%I', c.oid::regclass, a.attname), format_type(a.atttypid, a.atttypmod)
            FROM pg_attribute a
            JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_type t ON t.oid = a.atttypid
            LEFT JOIN pg_type e ON e.oid = t.typelem AND t.typcategory = 'A'
            WHERE n.nspname = 'app' AND c.relkind IN ('r', 'p') AND a.attnum > 0 AND NOT a.attisdropped
              AND coalesce(e.oid, nullif(t.typbasetype, 0), t.oid) IN ('timestamp'::regtype, 'json'::regtype)
            ORDER BY 1
        """,
        breaking="""
            CREATE DOMAIN app.check_local_time AS timestamp;
            CREATE TABLE app.check_types (
              id bigint PRIMARY KEY, naive timestamp(3), naive_list timestamp[], naive_domain app.check_local_time,
              payload json, kept_at timestamptz, kept_payload jsonb
            );
        """,
        reported=[
            ("app.check_types.naive", "timestamp(3) without time zone"),
            ("app.check_types.naive_domain", "app.check_local_time"),
            ("app.check_types.naive_list", "timestamp without time zone[]"),
            ("app.check_types.payload", "json"),
        ],
    ),
}


@contextmanager
def breaking(url: str, statements: str) -> Iterator[psycopg.Connection]:
    """A transaction, as the test database's administrator, that holds ``statements``; rolled back afterwards."""
    with psycopg.connect(url) as conn:
        try:
            conn.execute(statements)
            yield conn
        finally:
            conn.rollback()


@pytest.mark.parametrize("name", CHECKS)
def test_the_schema_keeps_the_invariant(db: str, name: str) -> None:
    with psycopg.connect(db) as conn:
        assert conn.execute(CHECKS[name].query).fetchall() == []


@pytest.mark.parametrize("name", CHECKS)
def test_the_check_reports_the_objects_that_break_it(db: str, name: str) -> None:
    check = CHECKS[name]
    with breaking(db, check.breaking) as conn:
        assert sorted(conn.execute(check.query).fetchall()) == check.reported  # sorted here: the collation varies
