"""Content Security Policy violation reports from browsers (SEC-02, SEC-09, OBS-07).

The web app's policies send their reports here: the enforced ``Content-Security-Policy`` and the report-only Trusted
Types policy name this endpoint with ``report-to`` (and the ``Reporting-Endpoints`` header) and with ``report-uri``,
the fallback of a browser without the Reporting API (apps/web/src/lib/csp.ts). The web app's origin forwards
``/api/v1`` here, so a browser posts its reports to the page's own origin. The endpoint reads no session, whatever
cookies a report comes with.

Anyone can post, so the endpoint is public, outside tenancy, and cheap: no database, no thread, a body of at most
``MAX_BODY_BYTES`` (413 past it: room for a browser's full batch), at most ``MAX_REPORTS_PER_REQUEST`` reports read
from it, and at most ``REQUESTS_PER_MINUTE`` requests a minute per instance (429 past them, before the body is read). A
report is reduced to what tells an operator which rule fired on which page, and logged as one ``csp_report`` line: the
directive, the disposition (``enforce``, or ``report`` for the report-only policy), the blocked resource as its origin
or a keyword (``inline``, ``eval``, ``trusted-types-sink``; a URL of another scheme as its scheme alone), and the page's
path without its query, each segment that is not a plain word replaced by ``{id}``. Nothing else of a report is kept:
no identity, no address, no user agent, no code sample, no query string. At most ``LOG_LINES_PER_MINUTE`` lines a minute
per instance, and the same report at most once a minute; what was left out is counted in one
``csp_reports_suppressed`` line, written with the first report of a later minute. Nothing is stored, and nothing is
forwarded.
"""

from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Request, Response
from starlette.requests import ClientDisconnect

from app.kernel.errors import DomainError, InvalidRequestError, RateLimitedError
from app.kernel.http.body_limit import PayloadTooLargeError
from app.kernel.http.schemas import errors
from app.kernel.infrastructure.observability import ErrorThrottle

logger = logging.getLogger(__name__)

PATH = "/csp-reports"
# The Reporting API's batch (``report-to``): a list of reports, each with a ``type`` and a ``body``.
REPORTS_JSON = "application/reports+json"
# ``report-uri``'s report: one object under the key ``csp-report``.
CSP_REPORT = "application/csp-report"
# A browser uploads up to 100 queued reports at once (Chromium's queue holds 100), each carrying the whole policy: about
# 1 to 1.5 KB with the web app's policy (a batch of 100 measured 105 KB in Chromium). Room for that with long URLs, and
# far below the platform's own limit (max_request_body_bytes).
MAX_BODY_BYTES = 256 * 1024
# Reports read from one request: a browser's batch holds no more. A body within the limit can hold thousands of tiny
# reports; this bounds the work one request makes, and the rest counts as left out.
MAX_REPORTS_PER_REQUEST = 100
WINDOW_SECONDS = 60
REQUESTS_PER_MINUTE = 120
LOG_LINES_PER_MINUTE = 60
# Distinct reports remembered for the once-a-minute rule.
MAX_REMEMBERED_REPORTS = 512
UNKNOWN = "unknown"

_DIRECTIVE = re.compile(r"[a-z][a-z0-9-]{0,63}")
# What a browser writes in place of a URL: an inline script or style, eval, a Trusted Types sink or policy.
_KEYWORDS = frozenset({"inline", "eval", "wasm-eval", "trusted-types-sink", "trusted-types-policy", "self"})
_WEB_SCHEMES = frozenset({"http", "https", "ws", "wss"})
_SCHEME = re.compile(r"[a-z][a-z0-9+.-]{0,31}")
_HOST = re.compile(r"[a-z0-9.-]{1,253}|\[[0-9a-f:.]{2,45}\]")
_MAX_PATH = 200
# A path segment kept as it is: a word of lower-case letters, hyphens between (``sign-in``, ``sso-callback``), of at
# most ``_MAX_SEGMENT`` characters. Any other segment may name someone (an ID, a number, a token, an encoded address, a
# long slug) and is logged as ``ID_SEGMENT``: stricter than the provider-ID rule of error reporting, since the API does
# not know the web app's routes.
_WORD = re.compile(r"[a-z]+(?:-[a-z]+)*")
_MAX_SEGMENT = 32
ID_SEGMENT = "{id}"


class UnsupportedMediaTypeError(DomainError):
    code = "UNSUPPORTED_MEDIA_TYPE"
    status = 415
    default_message = f"Send a CSP report as {REPORTS_JSON} or {CSP_REPORT}."


@dataclass(frozen=True, slots=True)
class Report:
    """One violation, as the log line says it: known words, an origin, a path."""

    directive: str
    disposition: str
    blocked: str
    document: str

    def fields(self) -> dict[str, str]:
        return {
            "csp_directive": self.directive,
            "csp_disposition": self.disposition,
            "csp_blocked": self.blocked,
            "csp_document": self.document,
        }


def directive_of(value: object) -> str:
    """The directive that was violated. An old browser's ``violated-directive`` carries the sources after the name."""
    if not isinstance(value, str):
        return UNKNOWN
    name = value.strip().split(" ", 1)[0].lower()
    return name if _DIRECTIVE.fullmatch(name) else UNKNOWN


def disposition_of(value: object) -> str:
    return value if value in ("enforce", "report") else UNKNOWN


def blocked_of(value: object) -> str:
    """The blocked resource: a keyword as it is, a web URL as its origin, any other URL as its scheme alone (a
    ``data:`` URL's content or an extension's ID says nothing an operator needs). Browsers send such a URL as its
    scheme already, without a colon (CSP3, "Strip URL for use in reports"): ``data``, ``blob``."""
    if not isinstance(value, str):
        return UNKNOWN
    text = value.strip()
    lowered = text.lower()
    if lowered in _KEYWORDS:
        return lowered
    scheme, colon, _ = lowered.partition(":")
    if not _SCHEME.fullmatch(scheme):
        return UNKNOWN
    if not colon:
        return scheme
    if scheme not in _WEB_SCHEMES:
        return scheme
    try:
        parts = urlsplit(text)
        host, port = parts.hostname, parts.port
    except ValueError:
        return UNKNOWN
    if not host:
        return UNKNOWN
    host = f"[{host}]" if ":" in host else host
    if not _HOST.fullmatch(host):
        return UNKNOWN
    return f"{scheme}://{host}" if port is None else f"{scheme}://{host}:{port}"


def document_of(value: object) -> str:
    """The page's path without its query or fragment, each segment that is not a plain word as ``ID_SEGMENT``, and at
    most ``_MAX_PATH`` characters of it, cut between segments."""
    if not isinstance(value, str):
        return UNKNOWN
    try:
        parts = urlsplit(value.strip())
    except ValueError:
        return UNKNOWN
    path = parts.path or "/"
    if parts.scheme.lower() not in ("http", "https") or not path.startswith("/"):
        return UNKNOWN
    kept = ""
    for segment in path[1:].split("/"):
        word = segment if not segment or (len(segment) <= _MAX_SEGMENT and _WORD.fullmatch(segment)) else ID_SEGMENT
        if len(kept) + 1 + len(word) > _MAX_PATH:
            break
        kept += "/" + word
    return kept


def violations(media_type: str, payload: Any) -> list[dict[str, Any]] | None:
    """The violation reports in a body, under the Reporting API's names; None when the body is no report.

    A batch may carry reports of other types (a deprecation, say): they are not violations, and are skipped."""
    if media_type == REPORTS_JSON:
        if not isinstance(payload, list) or not all(isinstance(item, dict) for item in payload):
            return None
        return [
            item["body"]
            for item in payload
            if item.get("type") == "csp-violation" and isinstance(item.get("body"), dict)
        ]
    report = payload.get("csp-report") if isinstance(payload, dict) else None
    if not isinstance(report, dict):
        return None
    return [
        {
            "effectiveDirective": report.get("effective-directive") or report.get("violated-directive"),
            "disposition": report.get("disposition"),
            "blockedURL": report.get("blocked-uri"),
            "documentURL": report.get("document-uri"),
        }
    ]


def reduce(body: dict[str, Any]) -> Report:
    return Report(
        directive=directive_of(body.get("effectiveDirective")),
        disposition=disposition_of(body.get("disposition")),
        blocked=blocked_of(body.get("blockedURL")),
        document=document_of(body.get("documentURL")),
    )


class RequestBudget:
    """At most ``limit`` requests per window of ``seconds``, counted in this instance's memory."""

    def __init__(self, limit: int, seconds: float, clock: Callable[[], float]) -> None:
        self._limit = limit
        self._seconds = seconds
        self._clock = clock
        self._start = clock()
        self._used = 0
        self._lock = threading.Lock()

    def take(self) -> float | None:
        """None when the request may go on, else the seconds until the window ends."""
        with self._lock:
            now = self._clock()
            if now - self._start >= self._seconds:
                self._start, self._used = now, 0
            if self._used >= self._limit:
                return self._seconds - (now - self._start)
            self._used += 1
            return None


class ReportLog:
    """Writes each report's ``csp_report`` line within the limits: ``lines`` per window, the same report once per
    window. What it leaves out it counts, and the first request of a later window writes the count first."""

    def __init__(self, lines: int, seconds: float, clock: Callable[[], float]) -> None:
        self._lines = lines
        self._seconds = seconds
        self._clock = clock
        self._repeats = ErrorThrottle(interval_seconds=seconds, max_keys=MAX_REMEMBERED_REPORTS, clock=clock)
        self._start = clock()
        self._written = 0
        self._left_out = 0
        self._lock = threading.Lock()

    def write(self, reports: Sequence[Report], *, left_out: int = 0) -> None:
        """Log the ``reports`` the limits allow; ``left_out`` counts reports of the request that were not read."""
        with self._lock:
            now = self._clock()
            suppressed = 0
            if now - self._start >= self._seconds:
                suppressed, self._left_out = self._left_out, 0
                self._start, self._written = now, 0
            self._left_out += left_out
            allowed = []
            for report in reports:
                if self._written < self._lines and self._repeats.allow(tuple(report.fields().values())):
                    self._written += 1
                    allowed.append(report)
                else:
                    self._left_out += 1
        if suppressed:
            logger.warning(
                "csp_reports_suppressed", extra={"csp_suppressed": suppressed, "csp_window_seconds": self._seconds}
            )
        for report in allowed:
            logger.info("csp_report", extra=report.fields())


async def read_body(request: Request) -> bytes:
    """The body, refused with 413 past ``MAX_BODY_BYTES`` before more of it is read, and with 400 when the client goes
    before it has sent all of it (a page closed mid-upload): no answer reaches it, and it is no server error."""
    declared = request.headers.get("content-length", "")
    if declared.isascii() and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise PayloadTooLargeError()
    body = bytearray()
    try:
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_BODY_BYTES:
                raise PayloadTooLargeError()
    except ClientDisconnect:
        raise InvalidRequestError("The request ended before its body did.") from None
    return bytes(body)


_DESCRIPTION = f"""\
Where browsers send the violation reports of the web app's Content Security Policy and of its report-only Trusted \
Types policy: as `{REPORTS_JSON}` (the Reporting API, `report-to`) or as `{CSP_REPORT}` (`report-uri`). Each report \
is logged as one line with its directive, its disposition, the blocked resource reduced to its origin or a keyword, \
and the page's path without its query, each segment that is not a plain word as `{ID_SEGMENT}`. Nothing is stored or \
forwarded. Public: it asks for no credentials. A body holds at most {MAX_BODY_BYTES:,} bytes, of which at most \
{MAX_REPORTS_PER_REQUEST} reports are read, and an instance reads at most {REQUESTS_PER_MINUTE} requests a minute."""

_REQUEST_BODY = {
    "required": True,
    "description": "One browser's reports. Reports of another type in a batch are skipped.",
    "content": {
        REPORTS_JSON: {
            "schema": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"type": {"type": "string"}, "body": {"type": "object"}},
                },
            }
        },
        CSP_REPORT: {
            "schema": {
                "type": "object",
                "required": ["csp-report"],
                "properties": {"csp-report": {"type": "object"}},
            }
        },
    },
}


def _responses() -> dict[int | str, dict[str, object]]:
    responses = errors(400, 413, 415, 429)
    responses[204] = {"description": "Received. Nothing is returned, whatever the reports held."}
    descriptions = {
        400: "The body is not JSON, is not a CSP report, or ended before it was complete.",
        413: f"The body is larger than {MAX_BODY_BYTES:,} bytes.",
        415: f"The body is neither {REPORTS_JSON} nor {CSP_REPORT}.",
        429: "This instance has read its reports for the minute.",
    }
    for status, description in descriptions.items():
        responses[status]["description"] = description
    return responses


def build_csp_report_router(*, clock: Callable[[], float] = time.monotonic) -> APIRouter:
    """The report endpoint, with a budget and a log limit of its own: one per app, so each starts afresh."""
    budget = RequestBudget(REQUESTS_PER_MINUTE, WINDOW_SECONDS, clock)
    log = ReportLog(LOG_LINES_PER_MINUTE, WINDOW_SECONDS, clock)
    router = APIRouter(tags=["security"])

    @router.post(
        PATH,
        status_code=204,
        response_class=Response,
        summary="Receive Content Security Policy violation reports",
        description=_DESCRIPTION,
        responses=_responses(),
        openapi_extra={"requestBody": _REQUEST_BODY},
    )
    async def receive_csp_reports(request: Request) -> Response:
        wait = budget.take()
        if wait is not None:
            raise RateLimitedError(math.ceil(wait), "Too many reports. Try again later.")
        media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if media_type not in (REPORTS_JSON, CSP_REPORT):
            raise UnsupportedMediaTypeError()
        body = await read_body(request)
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            payload = None
        found = None if payload is None else violations(media_type, payload)
        if found is None:
            raise InvalidRequestError("The body is not a CSP report.")
        read = found[:MAX_REPORTS_PER_REQUEST]
        log.write([reduce(item) for item in read], left_out=len(found) - len(read))
        return Response(status_code=204)

    return router
