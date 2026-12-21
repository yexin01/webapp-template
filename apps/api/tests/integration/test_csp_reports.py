"""The CSP report endpoint in the full app (SEC-02, SEC-09): public, outside tenancy, and every status the contract
declares for it, produced here through the harness, so the session's contract check sees each one.

What a report is reduced to and how the limits count is tested on a bare app in tests/unit/test_csp_reports.py.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable

import psycopg
import pytest
from psycopg import sql

from app.kernel.http import csp_reports
from tests.conftest import Harness

pytestmark = pytest.mark.db

URL = "/api/v1/csp-reports"
REPORT = [
    {
        "type": "csp-violation",
        "url": "https://app.example.com/settings?session_id=sess_test_123",
        "body": {
            "effectiveDirective": "require-trusted-types-for",
            "disposition": "report",
            "blockedURL": "trusted-types-sink",
            "documentURL": "https://app.example.com/settings?session_id=sess_test_123",
            "sample": "Element innerHTML|<b>person@example.com</b>",
        },
    }
]


def _send(h: Harness, body: bytes, media_type: str = csp_reports.REPORTS_JSON) -> int:
    return h.client.post(URL, content=body, headers={"Content-Type": media_type}).status_code


def test_every_declared_status_through_the_full_app(make_harness: Callable[..., Harness]) -> None:
    h = make_harness()
    body = json.dumps(REPORT).encode()
    legacy = json.dumps({"csp-report": {"effective-directive": "script-src-elem", "blocked-uri": "inline"}}).encode()
    assert _send(h, body) == 204
    assert _send(h, legacy, csp_reports.CSP_REPORT) == 204
    assert _send(h, b"not json") == 400
    assert _send(h, b"[" + b" " * csp_reports.MAX_BODY_BYTES + b"]") == 413
    assert _send(h, body, "application/json") == 415
    operation = h.client.app.openapi()["paths"][URL]["post"]  # type: ignore[attr-defined]
    assert sorted(operation["responses"]) == ["204", "400", "413", "415", "429"]
    assert sorted(operation["requestBody"]["content"]) == [csp_reports.CSP_REPORT, csp_reports.REPORTS_JSON]
    assert operation["security"] == []


def test_an_instance_past_its_budget_answers_429_with_a_retry_after(
    make_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(csp_reports, "REQUESTS_PER_MINUTE", 2)
    h = make_harness()
    body = json.dumps(REPORT).encode()
    assert [_send(h, body) for _ in range(3)] == [204, 204, 429]
    refused = h.client.post(URL, content=body, headers={"Content-Type": csp_reports.REPORTS_JSON})
    assert refused.headers["content-type"] == "application/problem+json"
    assert refused.json()["code"] == "RATE_LIMITED"
    assert 1 <= int(refused.headers["retry-after"]) <= csp_reports.WINDOW_SECONDS


def test_a_report_needs_no_session_writes_nothing_and_is_logged_without_identity_or_query(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    rows = _row_counts(harness.database_url)
    assert "rate_limit_counters" in rows
    response = harness.client.post(
        URL,
        content=json.dumps(REPORT).encode(),
        headers={"Content-Type": csp_reports.REPORTS_JSON, **harness.login("user_a")},
    )
    assert response.status_code == 204
    assert _row_counts(harness.database_url) == rows, "a report must never be written to the database"
    [line] = [r for r in caplog.records if r.getMessage() == "csp_report"]
    assert {k: v for k, v in vars(line).items() if k.startswith("csp_")} == {
        "csp_directive": "require-trusted-types-for",
        "csp_disposition": "report",
        "csp_blocked": "trusted-types-sink",
        "csp_document": "/settings",
    }
    assert not hasattr(line, "user_id")
    written = json.dumps({k: str(v) for k, v in vars(line).items()})
    for kept_out in ("sess_test_123", "person@example.com", "innerHTML", "user_a"):
        assert kept_out not in written


def _row_counts(url: str) -> dict[str, int]:
    """The rows of every table in schema app, read as the test database's administrator (no row security)."""
    with psycopg.connect(url, autocommit=True) as conn:
        tables = [name for (name,) in conn.execute("SELECT tablename::text FROM pg_tables WHERE schemaname = 'app'")]
        counts = {}
        for table in tables:
            row = conn.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier("app", table))).fetchone()
            counts[table] = row[0] if row else 0
        return counts
