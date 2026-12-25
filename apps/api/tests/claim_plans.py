"""The query plan that breaks a claim written as ``... WHERE id IN (SELECT ... LIMIT n FOR UPDATE [SKIP LOCKED])``.

PostgreSQL may then run the sub-select once for each row of the outer table. Each run skips what the statement itself
has already locked and takes the next row, so the limit bounds nothing. The planner chooses that plan for a table
whose statistics show it as empty, as a new database or one just pruned does; a test forces it, so that it does not
depend on the statistics. A claim is written as ``WITH ... AS MATERIALIZED``, which is run once."""

from __future__ import annotations

import psycopg

_OFF = ("enable_hashagg", "enable_hashjoin", "enable_mergejoin", "enable_material", "enable_memoize", "enable_sort")


def only_nested_loops(conn: psycopg.Connection) -> None:
    """For the connection's transaction: no join but a nested loop, and nothing that keeps a sub-select's answer."""
    for setting in _OFF:
        conn.execute(f"SET LOCAL {setting} = off")  # type: ignore[arg-type]
