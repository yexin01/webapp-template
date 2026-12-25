"""A statement that writes the rows it locks (``FOR UPDATE``, ``FOR SHARE``, with or without ``SKIP LOCKED``) takes
them from a materialized CTE (``tests/claim_plans.py``): as a sub-select of ``IN (...)`` its limit may bound
nothing."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "app"


def statements(source: str) -> Iterator[str]:
    """Every string of a module, an f-string as its fixed parts."""
    tree = ast.parse(source)
    parts = {id(part) for node in ast.walk(tree) if isinstance(node, ast.JoinedStr) for part in node.values}
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            yield " ".join(str(part.value) for part in node.values if isinstance(part, ast.Constant))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in parts:
            yield node.value


def writes_an_unmaterialized_claim(sql: str) -> bool:
    if not re.match(r"\s*(UPDATE|DELETE|WITH)\b", sql, re.IGNORECASE):
        return False
    locks = re.search(r"\bFOR\s+(NO\s+KEY\s+UPDATE|KEY\s+SHARE|UPDATE|SHARE)\b", sql, re.IGNORECASE)
    return bool(locks) and not re.search(r"\bAS\s+MATERIALIZED\b", sql, re.IGNORECASE)


def test_a_write_of_claimed_rows_takes_them_from_a_materialized_cte() -> None:
    wrong = [
        f"{path.relative_to(APP.parent)}: {' '.join(sql.split())[:60]}"
        for path in sorted(APP.rglob("*.py"))
        for sql in statements(path.read_text(encoding="utf-8"))
        if writes_an_unmaterialized_claim(sql)
    ]
    assert wrong == []


def test_the_check_knows_a_claim_from_a_read_and_from_prose() -> None:
    assert writes_an_unmaterialized_claim("DELETE FROM a WHERE id IN (SELECT id FROM a FOR UPDATE SKIP LOCKED)")
    assert writes_an_unmaterialized_claim("UPDATE a SET b = 1 WHERE id IN (SELECT id FROM a LIMIT 1 FOR UPDATE)")
    assert not writes_an_unmaterialized_claim("WITH c AS MATERIALIZED (SELECT id FROM a FOR UPDATE SKIP LOCKED) ...")
    assert not writes_an_unmaterialized_claim("SELECT id FROM a LIMIT 1 FOR UPDATE SKIP LOCKED")
    assert not writes_an_unmaterialized_claim("Events are leased with FOR UPDATE SKIP LOCKED, and updated.")
