"""Reading the console stays cheap on a large outbox: each state is one read of one index that stops at the cap.

The statements are the adapter's own, run as the worker role runs them, on an outbox that holds more of every state
than the cap.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any, cast

import psycopg
import pytest

from app.kernel.pagination import PageCursor
from app.modules.backoffice.adapters import PgBackofficeRepository
from app.modules.backoffice.domain import OUTBOX_COUNT_CAP
from tests.conftest import Harness, superuser_query

pytestmark = pytest.mark.db

# More of each state than one section counts, so a read that is not bounded shows in the rows it reads.
PER_STATE = 2 * OUTBOX_COUNT_CAP
INDEX_OF_STATE = {
    "pending": "outbox_status_age_idx",
    "processing": "outbox_leased_idx",
    "processed": "outbox_processed_idx",
    "dead": "outbox_status_age_idx",
}


class Recorder:
    """Stands in for the repository's connection, and keeps each statement with its parameters as they were given."""

    def __init__(self) -> None:
        self.statements: list[tuple[str, Any]] = []

    def cursor(self, **_: Any) -> Recorder:
        return self

    def __enter__(self) -> Recorder:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def execute(self, query: str, params: Any) -> None:
        self.statements.append((query, params))

    def fetchall(self) -> list[Any]:
        return []


def statement(send: Callable[[PgBackofficeRepository], object]) -> tuple[str, Any]:
    recorder = Recorder()
    send(PgBackofficeRepository(cast(psycopg.Connection, recorder)))
    [sent] = recorder.statements
    return sent


def plan(h: Harness, sent: tuple[str, Any]) -> dict[str, Any]:
    query, params = sent
    with psycopg.connect(h.database_url) as conn:
        conn.execute("SET LOCAL ROLE app_worker")
        explained = conn.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + query, params).fetchone()
    assert explained is not None
    return dict(explained[0][0]["Plan"])


def nodes(node: dict[str, Any]) -> list[dict[str, Any]]:
    return [node, *(n for child in node.get("Plans", []) for n in nodes(child))]


def scans(tree: dict[str, Any]) -> list[dict[str, Any]]:
    return [n for n in nodes(tree) if n.get("Relation Name") == "outbox"]


@pytest.fixture
def backlog(harness: Harness) -> Harness:
    """PER_STATE events of each state, interleaved on disk, with three types each."""
    superuser_query(
        harness.database_url,
        """
        INSERT INTO app.outbox (id, event_type, status, occurred_at, available_at, locked_until, processed_at)
        SELECT gen_random_uuid(), 'plan.event_' || (g %% 3), s.status, t.at, t.at,
               CASE WHEN s.status = 'processing' THEN t.at + interval '5 minutes' END,
               CASE WHEN s.status = 'processed' THEN t.at + interval '1 second' END
        FROM generate_series(1, %s) AS g
        CROSS JOIN unnest(ARRAY['pending', 'processing', 'processed', 'dead']) AS s(status)
        CROSS JOIN LATERAL (SELECT timestamptz '2026-01-01' + make_interval(secs => g) AS at) AS t
        """,
        (PER_STATE,),
    )
    superuser_query(harness.database_url, "ANALYZE app.outbox")
    return harness


def test_the_counts_read_each_state_by_its_own_index_and_stop_at_the_cap(backlog: Harness) -> None:
    tree = plan(backlog, statement(lambda repo: repo.outbox_groups(OUTBOX_COUNT_CAP)))
    read = scans(tree)
    assert len(read) == 4, read
    assert {n["Node Type"] for n in read} == {"Index Scan"}, [n["Node Type"] for n in read]
    assert sorted(n["Index Name"] for n in read) == sorted(INDEX_OF_STATE.values())
    assert [n["Actual Rows"] for n in read] == [OUTBOX_COUNT_CAP] * 4
    assert not [n for n in nodes(tree) if n["Node Type"] in ("Seq Scan", "Sort", "Bitmap Heap Scan")]


def test_each_count_is_of_the_events_the_index_holds_for_its_state(backlog: Harness) -> None:
    """The plan above, turned into the answer: each state's count is the cap, and the oldest pending is the oldest."""
    with psycopg.connect(backlog.database_url) as conn:
        conn.execute("SET LOCAL ROLE app_worker")
        groups = PgBackofficeRepository(conn).outbox_groups(OUTBOX_COUNT_CAP)
    totals: dict[str, int] = {}
    for group in groups:
        totals[group.status] = totals.get(group.status, 0) + group.events
    assert totals == dict.fromkeys(INDEX_OF_STATE, OUTBOX_COUNT_CAP)
    assert min(g.first_occurred_at for g in groups if g.status == "pending") == datetime.fromisoformat(
        "2026-01-01T00:00:01+00:00"
    )


@pytest.mark.parametrize("halfway", [False, True], ids=["first page", "a later page"])
def test_a_page_of_dead_events_reads_that_page_in_the_order_of_the_index(backlog: Harness, halfway: bool) -> None:
    after = None
    if halfway:
        [(event_id, occurred_at)] = superuser_query(
            backlog.database_url,
            "SELECT id, occurred_at FROM app.outbox WHERE status = 'dead' ORDER BY occurred_at DESC, id DESC "
            "OFFSET %s LIMIT 1",
            (PER_STATE // 2,),
        )
        after = PageCursor(occurred_at, event_id)
    tree = plan(backlog, statement(lambda repo: repo.dead_events(20, after)))
    [scan] = scans(tree)
    assert (scan["Node Type"], scan["Index Name"]) == ("Index Scan", "outbox_status_age_idx")
    assert scan["Actual Rows"] == 20
    assert scan["Shared Hit Blocks"] + scan["Shared Read Blocks"] < 40  # a few blocks, not the 20,000 dead events
    assert not [n for n in nodes(tree) if n["Node Type"] in ("Seq Scan", "Sort", "Bitmap Heap Scan")]
