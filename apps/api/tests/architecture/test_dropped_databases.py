"""The databases that tests and scripts make for themselves are dropped WITH (FORCE) (``_drop_database`` in conftest.py).

Ending each connection first is refused for an autovacuum worker when the administrator is no superuser, as on Supabase's
image: a run whose tests had all passed failed now and then while it cleaned up. WITH (FORCE) works there, for an
administrator that has pg_signal_backend."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
FOLDERS = [
    "apps/api/tests",
    "perf",
    "proofs",  # pack:template
]
DROPS = re.compile(r"\s*drop\s+database\b", re.IGNORECASE)
WITH_FORCE = re.compile(r"\bwith\s*\(\s*force\s*\)\s*;?\s*$", re.IGNORECASE)
# Not a statement that names a user, as a test's does that ends sessions of its own: a worker has none.
ENDS_CONNECTIONS = re.compile(r"(?is)^(?!.*\busename\b).*pg_terminate_backend\s*\(\s*pid\s*\).*\bdatname\b")
PID = "pid"  # put into the examples below, which would else be statements that this file's own check finds


def texts(source: str) -> Iterator[tuple[int, str]]:
    """The line and the text of each string of a Python source, an f-string's with {} in the place of each value."""
    tree = ast.parse(source)
    parts = {id(part) for node in ast.walk(tree) if isinstance(node, ast.JoinedStr) for part in node.values}
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            yield node.lineno, "".join(str(p.value) if isinstance(p, ast.Constant) else "{}" for p in node.values)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in parts:
            yield node.lineno, node.value


def dropped_otherwise(source: str) -> list[int]:
    """The lines of a source that drop a database without FORCE, or end the connections to one."""
    return [
        line
        for line, text in texts(source)
        if (DROPS.match(text) and not WITH_FORCE.search(text)) or ENDS_CONNECTIONS.search(text)
    ]


def test_every_database_a_test_or_a_script_makes_is_dropped_with_force() -> None:
    sources = {path: path.read_text() for folder in FOLDERS for path in sorted((ROOT / folder).rglob("*.py"))}
    drops = [path for path, source in sources.items() for _, text in texts(source) if DROPS.match(text)]
    assert len(drops) > 5, "nothing drops a database any more: does this test still find them?"
    wrong = {path.relative_to(ROOT).as_posix(): dropped_otherwise(source) for path, source in sources.items()}
    assert {path: lines for path, lines in wrong.items() if lines} == {}


@pytest.mark.parametrize(
    ("source", "found"),
    [
        ("run(f'DROP DATABASE IF EXISTS \"{name}\" WITH (FORCE)')", False),
        ("run(f'DROP DATABASE IF EXISTS \"{name}\"')", True),
        ("run(f'drop database \"{name}\"')", True),
        ("run(sql.SQL('DROP DATABASE {}').format(name))  # WITH (FORCE)", True),
        (f"run('SELECT pg_terminate_backend({PID}) FROM pg_stat_activity WHERE datname = %s')", True),
        (f"run('SELECT pg_terminate_backend({PID}) FROM pg_stat_activity WHERE usename = %s AND datname = %s')", False),
    ],
)
def test_the_check_reads_the_statements(source: str, found: bool) -> None:
    assert bool(dropped_otherwise(source)) is found
