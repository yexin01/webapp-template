"""CSP violation reports (SEC-02, SEC-09, OBS-07): what a report is reduced to, and the limits on reading and logging.

The endpoint asks for no session, so anyone can send a report: it keeps a directive, a disposition, an origin or
keyword, and a path, and nothing else (no identity, no address, no query string, no code sample); it reads
a bounded number of small bodies a minute, and writes a bounded number of lines. These tests run on a bare app; the
contract's statuses are produced through the full app in tests/integration/test_csp_reports.py.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import anyio
import pytest
from fastapi.testclient import TestClient

from app.kernel.http import csp_reports
from app.kernel.http.app import build_fastapi
from app.kernel.http.csp_reports import (
    CSP_REPORT,
    REPORTS_JSON,
    UNKNOWN,
    Report,
    blocked_of,
    build_csp_report_router,
    directive_of,
    document_of,
    reduce,
    violations,
)
from tests.conftest import make_settings

URL = "/api/v1/csp-reports"
LOGGER = "app.kernel.http.csp_reports"


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _client(clock: Clock | None = None) -> TestClient:
    router = build_csp_report_router(clock=clock or Clock())
    app = build_fastapi(settings=make_settings(), title="t", routers=[router], worker_threads=4)
    return TestClient(app, raise_server_exceptions=False)


def _violation(**body: Any) -> dict[str, Any]:
    """One report of the Reporting API, as Chromium sends it, with ``body`` over a script blocked on /pricing."""
    return {
        "age": 12,
        "type": "csp-violation",
        "url": "https://app.example.com/pricing?coupon=SECRET",
        "user_agent": "Mozilla/5.0 (Macintosh) Chrome/131.0",
        "body": {
            "blockedURL": "https://cdn.evil.example/x.js?token=abc",
            "columnNumber": 1,
            "disposition": "enforce",
            "documentURL": "https://app.example.com/pricing?coupon=SECRET#top",
            "effectiveDirective": "script-src-elem",
            "lineNumber": 3,
            "originalPolicy": "default-src 'self'; script-src 'self'",
            "referrer": "https://referrer.example/from?q=1",
            "sample": "alert('person@example.com')",
            "sourceFile": "https://app.example.com/_next/static/chunks/main.js",
            "statusCode": 200,
            **body,
        },
    }


def _legacy(**report: Any) -> dict[str, Any]:
    """``report-uri``'s report, as Firefox and Safari send it."""
    return {
        "csp-report": {
            "blocked-uri": "inline",
            "disposition": "enforce",
            "document-uri": "https://app.example.com/sign-in?redirect_url=%2Fsettings",
            "effective-directive": "script-src-elem",
            "original-policy": "default-src 'self'",
            "referrer": "",
            "script-sample": "console.log('x')",
            "status-code": 200,
            "violated-directive": "script-src-elem",
            **report,
        }
    }


def _post(client: TestClient, payload: object, media_type: str = REPORTS_JSON) -> Any:
    return client.post(URL, content=json.dumps(payload).encode(), headers={"Content-Type": media_type})


def _lines(caplog: pytest.LogCaptureFixture, message: str = "csp_report") -> list[dict[str, Any]]:
    keys = ("csp_directive", "csp_disposition", "csp_blocked", "csp_document", "csp_suppressed", "csp_window_seconds")
    return [
        {key: getattr(record, key) for key in keys if hasattr(record, key)}
        for record in caplog.records
        if record.name == LOGGER and record.getMessage() == message
    ]


# ---------------------------------------------------------------------------
# What a report is reduced to
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("script-src-elem", "script-src-elem"),
        ("require-trusted-types-for", "require-trusted-types-for"),
        ("Script-Src", "script-src"),
        # An old browser's violated-directive carries the directive's sources too.
        ("script-src 'self' https://cdn.example", "script-src"),
        ("", UNKNOWN),
        ("script_src", UNKNOWN),
        ("a" * 65, UNKNOWN),
        ("<script>", UNKNOWN),
        (None, UNKNOWN),
        (42, UNKNOWN),
    ],
)
def test_the_directive_is_a_directive_name_or_unknown(value: object, expected: str) -> None:
    assert directive_of(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://cdn.evil.example/x.js?token=abc#f", "https://cdn.evil.example"),
        ("https://user:password@cdn.example:8443/a", "https://cdn.example:8443"),
        ("HTTP://CDN.Example/a", "http://cdn.example"),
        ("wss://socket.example/live", "wss://socket.example"),
        ("https://[::1]:3000/x", "https://[::1]:3000"),
        ("inline", "inline"),
        ("eval", "eval"),
        ("wasm-eval", "wasm-eval"),
        ("trusted-types-sink", "trusted-types-sink"),
        ("trusted-types-policy", "trusted-types-policy"),
        # Another scheme: the scheme alone, never a data URL's content or an extension's ID.
        ("data:text/html;base64,PHNjcmlwdD4=", "data"),
        ("blob:https://app.example.com/7f0e", "blob"),
        ("chrome-extension://abcdefghijklmnopabcdefghijklmnop/inject.js", "chrome-extension"),
        # What browsers send for such a URL: its scheme already, with no colon (CSP3, "Strip URL for use in reports").
        ("data", "data"),
        ("blob", "blob"),
        ("about", "about"),
        ("filesystem", "filesystem"),
        ("chrome-extension", "chrome-extension"),
        ("Data", "data"),
        ("https://exa mple.com/", UNKNOWN),
        ("https://", UNKNOWN),
        ("https://cdn.example:99999/", UNKNOWN),
        ("https://bücher.example/", UNKNOWN),
        ("not a url", UNKNOWN),
        ("", UNKNOWN),
        (None, UNKNOWN),
        (["https://a.example"], UNKNOWN),
    ],
)
def test_the_blocked_resource_is_an_origin_a_keyword_or_a_scheme(value: object, expected: str) -> None:
    assert blocked_of(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://app.example.com/pricing?coupon=SECRET#top", "/pricing"),
        ("https://app.example.com", "/"),
        ("https://app.example.com/settings/", "/settings/"),
        ("https://app.example.com/sign-in/sso-callback", "/sign-in/sso-callback"),
        ("https://app.example.com/sign-up/verify-email-address", "/sign-up/verify-email-address"),
        # A segment that is not a plain word may name someone: an ID, a number, a token, an address.
        ("http://localhost:3000/orgs/org_123/projects", "/orgs/{id}/projects"),
        (
            "https://app.example.com/orgs/org_2NNEPBqUM3ZY7S1e9WqFBMhGKsm/projects/proj_9f8e7d6c5b4a?x=1",
            "/orgs/{id}/projects/{id}",
        ),
        ("https://app.example.com/projects/0b1f4c0e-aaaa-bbbb-cccc-0123456789ab", "/projects/{id}"),
        ("https://app.example.com/invoices/12345/print", "/invoices/{id}/print"),
        ("https://app.example.com/reset/9f8e7d6c5b4a39281706f5e4d3c2b1a0", "/reset/{id}"),
        ("https://app.example.com/invite/eyJhbGciOiJSUzI1NiJ9.e30.abcdefghijklmnop", "/invite/{id}"),
        ("https://app.example.com/u/person@example.com", "/u/{id}"),
        ("https://app.example.com/u/%70erson%40example.com", "/u/{id}"),
        ("https://app.example.com/settings/sess_test_a1B2c3D4e5F6g7H8i9J0", "/settings/{id}"),
        ("https://app.example.com/a%20b", "/{id}"),
        ("https://app.example.com/Settings", "/{id}"),
        ("https://app.example.com/<script>", "/{id}"),
        ("https://app.example.com/" + "x" * 32, "/" + "x" * 32),
        ("https://app.example.com/" + "x" * 33, "/{id}"),
        ("https://app.example.com/how-to-share-a-workspace-with-a-teammate", "/{id}"),
        # At most 200 characters, cut between segments.
        ("https://app.example.com" + "/section" * 40, "/section" * 25),
        ("https://app.example.com" + "/sections" * 30, "/sections" * 22),
        ("https:no-slash", UNKNOWN),
        ("about:blank", UNKNOWN),
        ("/relative/path", UNKNOWN),
        ("", UNKNOWN),
        (None, UNKNOWN),
    ],
)
def test_the_document_is_the_path_without_query_fragment_or_identifiers(value: object, expected: str) -> None:
    assert document_of(value) == expected


def test_a_report_keeps_four_fields_and_nothing_else() -> None:
    report = reduce(_violation()["body"])
    assert report == Report("script-src-elem", "enforce", "https://cdn.evil.example", "/pricing")
    written = json.dumps(report.fields())
    for kept_out in ("SECRET", "token", "coupon", "person@example.com", "referrer", "Mozilla", "main.js", "#top"):
        assert kept_out not in written


def test_a_disposition_other_than_enforce_or_report_is_unknown() -> None:
    assert reduce({"disposition": "report"}).disposition == "report"
    assert reduce({"disposition": "block"}).disposition == UNKNOWN
    assert reduce({}).disposition == UNKNOWN


def _only(media_type: str, payload: object) -> dict[str, Any]:
    found = violations(media_type, payload)
    assert found is not None
    [report] = found
    return report


def test_both_report_formats_give_the_same_fields() -> None:
    modern = _only(REPORTS_JSON, [_violation(blockedURL="inline", documentURL="https://a.example/sign-in?x=1")])
    legacy = _only(CSP_REPORT, _legacy())
    assert reduce(modern) == reduce(legacy) == Report("script-src-elem", "enforce", "inline", "/sign-in")


def test_a_legacy_report_without_effective_directive_uses_the_violated_one() -> None:
    legacy = _only(CSP_REPORT, _legacy(**{"effective-directive": None, "violated-directive": "img-src 'self'"}))
    assert reduce(legacy).directive == "img-src"


@pytest.mark.parametrize(
    ("media_type", "payload"),
    [
        (REPORTS_JSON, {"type": "csp-violation"}),
        (REPORTS_JSON, [_violation(), "a string"]),
        (REPORTS_JSON, "text"),
        (CSP_REPORT, []),
        (CSP_REPORT, {"report": {}}),
        (CSP_REPORT, {"csp-report": "text"}),
    ],
)
def test_a_body_of_another_shape_is_no_report(media_type: str, payload: object) -> None:
    assert violations(media_type, payload) is None


def test_reports_of_other_types_in_a_batch_are_skipped() -> None:
    deprecation = {"type": "deprecation", "body": {"id": "x"}, "url": "https://a.example/"}
    no_body = {"type": "csp-violation", "body": "text"}
    assert violations(REPORTS_JSON, [deprecation, no_body, _violation()]) == [_violation()["body"]]
    assert violations(REPORTS_JSON, []) == []


# ---------------------------------------------------------------------------
# The endpoint, on a bare app
# ---------------------------------------------------------------------------


def test_a_report_is_logged_as_one_line_and_answered_with_204(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER)
    client = _client()
    response = _post(client, [_violation()])
    assert response.status_code == 204
    assert response.content == b""
    assert _lines(caplog) == [
        {
            "csp_directive": "script-src-elem",
            "csp_disposition": "enforce",
            "csp_blocked": "https://cdn.evil.example",
            "csp_document": "/pricing",
        }
    ]
    response = _post(
        client,
        _legacy(
            **{
                "disposition": "report",
                "effective-directive": "require-trusted-types-for",
                "blocked-uri": "trusted-types-sink",
            }
        ),
        CSP_REPORT,
    )
    assert response.status_code == 204
    assert _lines(caplog)[-1] == {
        "csp_directive": "require-trusted-types-for",
        "csp_disposition": "report",
        "csp_blocked": "trusted-types-sink",
        "csp_document": "/sign-in",
    }


def test_the_media_type_may_carry_parameters_and_any_case() -> None:
    response = _client().post(
        URL,
        content=json.dumps([_violation()]).encode(),
        headers={"Content-Type": "Application/Reports+JSON; charset=utf-8"},
    )
    assert response.status_code == 204


@pytest.mark.parametrize(
    "content_type", [b"application/json", b"text/plain", b"", b"application/\xe9json; charset=\xe9"]
)
def test_another_media_type_is_refused_with_415_before_the_body_is_read(content_type: bytes) -> None:
    headers = {"Content-Type": content_type} if content_type else {}
    response = _client().post(URL, content=json.dumps([_violation()]).encode(), headers=headers)
    assert response.status_code == 415
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["code"] == "UNSUPPORTED_MEDIA_TYPE"


@pytest.mark.parametrize(
    "body",
    [b"\xff\xfe", b"not json", b'{"truncated": ', b"[" * 50_000, b'{"type": "csp-violation"}', b"1" * 5000],
    ids=["not UTF-8", "not JSON", "truncated", "nested too deep", "an object, not a list", "a huge number"],
)
def test_a_body_that_is_no_report_is_refused_with_400(body: bytes) -> None:
    response = _client().post(URL, content=body, headers={"Content-Type": REPORTS_JSON})
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_REQUEST"


def test_a_body_past_the_limit_is_refused_with_413_by_its_declared_length_or_while_it_is_read() -> None:
    client = _client()
    too_long = b"[" + b" " * csp_reports.MAX_BODY_BYTES + b"]"
    declared = client.post(URL, content=too_long, headers={"Content-Type": REPORTS_JSON})
    assert declared.status_code == 413
    assert declared.json()["code"] == "PAYLOAD_TOO_LARGE"

    def chunks() -> Any:
        yield b"["
        for _ in range(csp_reports.MAX_BODY_BYTES // 1024 + 1):
            yield b" " * 1024
        yield b"]"

    streamed = client.post(URL, content=chunks(), headers={"Content-Type": REPORTS_JSON})
    assert "content-length" not in {k.lower() for k in streamed.request.headers}
    assert streamed.status_code == 413
    fits = b"[" + b" " * (csp_reports.MAX_BODY_BYTES - 2) + b"]"
    assert client.post(URL, content=fits, headers={"Content-Type": REPORTS_JSON}).status_code == 204


def test_an_instance_reads_a_bounded_number_of_requests_a_minute(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(csp_reports, "REQUESTS_PER_MINUTE", 3)
    clock = Clock()
    client = _client(clock)
    # Every request counts, a refused one too: the budget is spent before the body is read.
    assert [_post(client, [], media_type).status_code for media_type in (REPORTS_JSON, "text/plain", REPORTS_JSON)] == [
        204,
        415,
        204,
    ]
    clock.now += 20
    refused = _post(client, [_violation()])
    assert refused.status_code == 429
    assert refused.json()["code"] == "RATE_LIMITED"
    assert refused.headers["retry-after"] == "40"
    clock.now += 40
    assert _post(client, [_violation()]).status_code == 204


def test_the_same_report_is_logged_once_a_minute(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER)
    clock = Clock()
    client = _client(clock)
    for _ in range(5):
        _post(client, [_violation(), _violation()])
    assert len(_lines(caplog)) == 1
    clock.now += 61
    _post(client, [_violation()])
    assert len(_lines(caplog)) == 2
    # What was left out is counted, once the minute is over.
    assert _lines(caplog, "csp_reports_suppressed") == [{"csp_suppressed": 9, "csp_window_seconds": 60}]


def test_a_noisy_page_cannot_flood_the_logs(caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(csp_reports, "LOG_LINES_PER_MINUTE", 5)
    caplog.set_level(logging.INFO, logger=LOGGER)
    clock = Clock()
    client = _client(clock)
    batch = [
        {
            "type": "csp-violation",
            "body": {"effectiveDirective": "script-src", "blockedURL": f"https://cdn{n}.example/"},
        }
        for n in range(csp_reports.MAX_REPORTS_PER_REQUEST + 20)
    ]
    assert _post(client, batch).status_code == 204
    assert len(_lines(caplog)) == 5
    assert _lines(caplog, "csp_reports_suppressed") == []
    clock.now += 60
    _post(client, [])
    # 100 read and 95 of them left out, and 20 never read.
    assert _lines(caplog, "csp_reports_suppressed") == [{"csp_suppressed": 115, "csp_window_seconds": 60}]
    _post(client, [_violation(blockedURL="https://other.example/y.js")])
    assert len(_lines(caplog)) == 6
    assert len(_lines(caplog, "csp_reports_suppressed")) == 1


# The policy the web app sends in production with every optional origin configured (a custom Clerk domain and the
# telemetry providers'; apps/web/src/lib/csp.ts): each report of the Reporting API carries it whole, as its
# originalPolicy.
APP_POLICY = (
    "default-src 'self'; script-src 'self' 'unsafe-inline' https://clerk.app.example.com "
    "https://challenges.cloudflare.com https://*.protect.clerk.com; script-src-attr 'none'; connect-src 'self' "
    "https://clerk.app.example.com https://*.protect.clerk.com:*"
    " https://eu.i.posthog.com https://eu-assets.i.posthog.com"  # pack:posthog
    " https://o123456.ingest.de.sentry.io"  # pack:sentry
    "; img-src 'self' data: https://img.clerk.com; "
    "style-src 'self' 'unsafe-inline'; font-src 'self' data:; frame-src https://challenges.cloudflare.com "
    "https://*.protect.clerk.com; worker-src 'self' blob:; form-action 'self'; base-uri 'self'; object-src 'none'; "
    "frame-ancestors 'none'; upgrade-insecure-requests; report-uri /api/v1/csp-reports; report-to csp-endpoint"
)


def _chromium_report(n: int) -> dict[str, Any]:
    """A report as Chromium uploads it for the app's own policy: 1,400 bytes, half of them the policy."""
    return {
        "age": 31204,
        "body": {
            "blockedURL": f"https://tracker{n}.example.net/pixel.gif?campaign=spring&visitor=8f3a2b1c",
            "columnNumber": 24817,
            "disposition": "enforce",
            "documentURL": "https://app.example.com/dashboard?tab=projects",
            "effectiveDirective": "img-src",
            "lineNumber": 1,
            "originalPolicy": APP_POLICY,
            "referrer": "https://app.example.com/settings",
            "sample": "",
            "sourceFile": "https://app.example.com/_next/static/chunks/app/dashboard/page-3f9a1c2b7d4e5f60.js",
            "statusCode": 200,
        },
        "type": "csp-violation",
        "url": "https://app.example.com/dashboard?tab=projects",
        "user_agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/156.0.0.0 Safari/537.36"
        ),
    }


def test_a_browsers_full_batch_is_read(caplog: pytest.LogCaptureFixture) -> None:
    """Chromium keeps up to 100 reports and uploads them together a minute later: a page with many violations sends
    one body of 100 reports, each with the whole policy. Refused, the browser would retry it unchanged and the operator
    would see nothing of the worst regressions."""
    caplog.set_level(logging.INFO, logger=LOGGER)
    clock = Clock()
    client = _client(clock)
    body = json.dumps([_chromium_report(n) for n in range(100)]).encode()
    # Larger than such an upload measured in Chromium (105,211 bytes for 100 reports of the app's policy).
    assert 105_211 < len(body) <= csp_reports.MAX_BODY_BYTES
    assert client.post(URL, content=body, headers={"Content-Type": REPORTS_JSON}).status_code == 204
    assert len(_lines(caplog)) == csp_reports.LOG_LINES_PER_MINUTE
    assert _lines(caplog)[0] == {
        "csp_directive": "img-src",
        "csp_disposition": "enforce",
        "csp_blocked": "https://tracker0.example.net",
        "csp_document": "/dashboard",
    }
    clock.now += 60
    _post(client, [])
    assert _lines(caplog, "csp_reports_suppressed") == [
        {"csp_suppressed": 100 - csp_reports.LOG_LINES_PER_MINUTE, "csp_window_seconds": 60}
    ]


def test_a_request_reduces_a_bounded_number_of_reports(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A body within the limit can hold thousands of tiny reports: one request reads at most
    ``MAX_REPORTS_PER_REQUEST`` of them (a browser's batch holds no more), and counts the rest as left out."""
    monkeypatch.setattr(csp_reports, "LOG_LINES_PER_MINUTE", 1000)
    caplog.set_level(logging.INFO, logger=LOGGER)
    clock = Clock()
    client = _client(clock)
    batch = [
        {"type": "csp-violation", "body": {"effectiveDirective": "img-src", "blockedURL": f"https://cdn{n}.example/"}}
        for n in range(csp_reports.MAX_REPORTS_PER_REQUEST + 20)
    ]
    assert _post(client, batch).status_code == 204
    assert len(_lines(caplog)) == csp_reports.MAX_REPORTS_PER_REQUEST
    clock.now += 60
    _post(client, [])
    assert _lines(caplog, "csp_reports_suppressed") == [{"csp_suppressed": 20, "csp_window_seconds": 60}]


def test_blocked_resources_of_other_schemes_are_told_apart(caplog: pytest.LogCaptureFixture) -> None:
    """A browser names a blocked data: or blob: resource by its scheme alone: each gets a line of its own."""
    caplog.set_level(logging.INFO, logger=LOGGER)
    client = _client()
    for scheme in ("data", "blob"):
        report = _legacy(**{"blocked-uri": scheme, "effective-directive": "img-src"})
        assert _post(client, report, CSP_REPORT).status_code == 204
    assert [line["csp_blocked"] for line in _lines(caplog)] == ["data", "blob"]


def test_a_client_that_leaves_mid_body_is_answered_400_and_no_error_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    """Browsers drop an upload when its page goes away: a request whose body ends early is no server error (FastAPI
    answers 400 for its own bodies too), and so no ERROR line, which error reporting would send on."""
    caplog.set_level(logging.INFO)
    app = build_fastapi(
        settings=make_settings(), title="t", routers=[build_csp_report_router(clock=Clock())], worker_threads=4
    )
    messages = [{"type": "http.request", "body": b"[", "more_body": True}]
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return messages.pop(0) if messages else {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": URL,
        "raw_path": URL.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"content-type", REPORTS_JSON.encode()), (b"host", b"testserver")],
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 80),
    }
    anyio.run(app, scope, receive, send)
    assert [m["status"] for m in sent if m["type"] == "http.response.start"] == [400]
    assert [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR] == []


def test_a_line_names_no_identity_address_or_query(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER)
    client = _client()
    _post(client, [_violation()])
    [record] = [r for r in caplog.records if r.name == LOGGER]
    written = json.dumps({k: v for k, v in vars(record).items() if k.startswith("csp_")})
    for kept_out in (
        "SECRET",
        "token=abc",
        "coupon",
        "person@example.com",
        "Mozilla",
        "testclient",
        "referrer.example",
    ):
        assert kept_out not in written
    assert not [k for k in vars(record) if k in ("user_id", "org_id", "client", "ip", "user_agent")]


def test_the_endpoint_answers_without_a_database_or_a_session() -> None:
    """make_settings points DATABASE_URL at a closed port: a report that reached the database would fail."""
    assert _post(_client(), [_violation()]).status_code == 204
