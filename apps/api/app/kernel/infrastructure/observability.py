"""Structured logging, request correlation, the error reporter's hooks, and the analytics allowlist (spec §11).

Telemetry never blocks or breaks request handling (OBS-06): every exporter is
wrapped so its failures are logged and swallowed.
"""

from __future__ import annotations

import json
import logging
import re
import sys
import threading
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from app.kernel.errors import DomainError
from app.kernel.infrastructure.redaction import SENSITIVE_KEYS, redact, redact_text
from app.kernel.ports import Analytics
from app.kernel.request_context import request_id_var, request_telemetry_var

_STANDARD_RECORD_FIELDS = frozenset(vars(logging.LogRecord("", 0, "", 0, "", None, None)).keys()) | {
    "message",
    "asctime",
}

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------


class JsonFormatter(logging.Formatter):
    """One JSON object per line; message and extra fields are redacted."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": redact_text(record.getMessage()),
        }
        request_id = request_id_var.get()
        if request_id:
            payload["request_id"] = request_id
        telemetry = request_telemetry_var.get()
        if telemetry is not None:
            # Internal, pseudonymous IDs (OBS-04); a log line's own ``extra`` keys win below.
            if telemetry.user_id is not None:
                payload["user_id"] = str(telemetry.user_id)
            if telemetry.org_id is not None:
                payload["org_id"] = str(telemetry.org_id)
        extras = {k: v for k, v in vars(record).items() if k not in _STANDARD_RECORD_FIELDS}
        if "request_id" in extras:
            # An operator filters by the request's ID: a log call's own (a provider's, say) never replaces it.
            extras["extra_request_id"] = extras.pop("request_id")
        if extras:
            payload.update(redact(extras))
        if record.exc_info and record.exc_info[0] is not None:
            payload["exc_type"] = record.exc_info[0].__name__
        return json.dumps(payload, default=_printable)


def _printable(value: object) -> str:
    """What a log line prints for a value JSON has no type for (an exception, a set, bytes): its text, redacted
    like any other, because ``redact`` only walks strings, mappings and lists."""
    return redact_text(str(value))


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    # Third-party request logs can include URLs with identifiers; keep them quiet.
    for noisy in (
        "httpx",
        "httpcore",
        "stripe",  # pack:stripe
        "posthog",  # pack:posthog
        "urllib3",
    ):
        logging.getLogger(noisy).setLevel(logging.WARNING)


# ---------------------------------------------------------------------------
# Error reporting
# ---------------------------------------------------------------------------

# What hears of a 5xx the API chose, besides its log line (``report_server_error``): the error monitoring adapter
# adds its report when the app has one. Without one, the log line is all.
server_error_reports: list[Callable[[DomainError, Literal["error", "warning"]], None]] = []
# What a telemetry flush sends besides the analytics adapter's queue, by the service its failure is logged under
# (``flush_telemetry``): the error monitoring adapter adds its client's when the app has one.
telemetry_flushes: dict[str, Callable[[float], None]] = {}


class NoopErrorReporter:
    def send_test_event(self) -> str | None:
        return None


class ErrorThrottle:
    """Lets one report of each key through per interval, and remembers at most ``max_keys`` keys (OBS-07)."""

    def __init__(self, interval_seconds: float, max_keys: int, clock: Callable[[], float] = time.monotonic) -> None:
        self._interval = interval_seconds
        self._max_keys = max_keys
        self._clock = clock
        self._last: dict[tuple[str, ...], float] = {}  # in the order of the last report; guarded by _lock
        self._lock = threading.Lock()

    def __len__(self) -> int:
        return len(self._last)

    def allow(self, key: tuple[str, ...]) -> bool:
        now = self._clock()
        with self._lock:
            last = self._last.pop(key, None)
            if last is not None and now - last < self._interval:
                self._last[key] = last
                return False
            if len(self._last) >= self._max_keys:
                for stale in [k for k, t in self._last.items() if now - t >= self._interval]:
                    del self._last[stale]
            if len(self._last) >= self._max_keys:
                del self._last[next(iter(self._last))]
            self._last[key] = now
            return True


def report_server_error(exc: DomainError, *, level: Literal["error", "warning"]) -> None:
    """Hand a 5xx the API chose to each of ``server_error_reports``. Never raises (OBS-06).

    The error handler consumes a ``DomainError``, so an error monitor's own hooks never see it: this is how one
    hears of it. A report that fails is logged and goes no further.
    """
    for report in server_error_reports:
        try:
            report(exc, level)
        except Exception:  # noqa: BLE001 - telemetry must never break requests
            logger.warning("error_report_failed")


def flush_telemetry(analytics: Analytics, timeout_seconds: float) -> None:
    """Send now what this process queued for the telemetry providers: each of ``telemetry_flushes``, then the
    analytics adapter's queue. Never raises.

    For a serverless instance that can be frozen once its invocation ends: the clients
    send in the background, on a schedule. The request middleware calls this from a
    thread, after the response, and stops waiting after its budget.
    """
    for service, flush in telemetry_flushes.items():
        try:
            flush(timeout_seconds)
        except Exception:  # noqa: BLE001 - telemetry must never break requests
            logger.warning("telemetry_flush_failed", extra={"service": service})
    try:
        analytics.flush()
    except Exception:  # noqa: BLE001
        logger.warning("telemetry_flush_failed", extra={"service": "analytics"})


# ---------------------------------------------------------------------------
# Product analytics
# ---------------------------------------------------------------------------

# OBS-03: only these events, with only these properties, are ever sent: the template's own, which docs/data-inventory.md
# lists, and the ones a module registers at wiring time (``AnalyticsEvents``, ``Contribution.analytics_events``).
ANALYTICS_ALLOWLIST: Mapping[str, frozenset[str]] = {
    "project_created": frozenset({"context"}),
    "plan_changed": frozenset({"plan"}),  # pack:stripe
    "checkout_started": frozenset({"plan"}),  # pack:stripe
    "billing_portal_opened": frozenset(),  # pack:stripe
    "llm_check_run": frozenset({"ok", "provider"}),  # pack:llm
    "integration_test_sent": frozenset({"source"}),
}

# A property whose name, split on "_", holds one of these words is refused when its event is registered:
# user_email, ip_address, first_name, phone_number. A joined form (firstname, ipaddress) is listed too. This stops
# the obvious mistake of naming a property after personal data or a credential; the allowlist is what keeps a
# property off the wire. docs/architecture.md ("Adding an analytics event") says so to authors.
PERSONAL_DATA_WORDS = frozenset(
    {
        # who someone is, and how to reach them
        *("email", "phone", "mobile", "name", "firstname", "lastname", "fullname", "surname", "username", "nickname"),
        *("address", "street", "zip", "zipcode", "postcode", "postal", "ip", "ipaddress"),
        *("birth", "birthday", "birthdate", "dob", "ssn", "passport", "iban"),
        # credentials
        *("password", "passwd", "secret", "token", "cookie", "jwt", "apikey"),
        # what a user wrote
        *("prompt", "message", "messages", "body"),
    }
)

logger = logging.getLogger(__name__)

_ANALYTICS_NAME = re.compile(r"[a-z][a-z0-9_]{2,63}")
# A property's name may be shorter than an event's: the kernel's own ``ok`` is.
_ANALYTICS_PROPERTY = re.compile(r"[a-z][a-z0-9_]{0,63}")


class AnalyticsEvents:
    """The events the API may send, and the properties each may carry (OBS-03).

    It starts with ``ANALYTICS_ALLOWLIST``. A module adds its own events with
    ``Contribution.analytics_events``, which the composition root registers at startup, so adding
    an event never edits the kernel. Registration refuses what the allowlist exists to prevent: a
    name another event has, a property with a word of ``PERSONAL_DATA_WORDS`` in its name or one of
    ``SENSITIVE_KEYS`` as its name, a name outside lower-case snake case. A refusal stops the
    application from starting.
    """

    def __init__(self, base: Mapping[str, frozenset[str]] = ANALYTICS_ALLOWLIST) -> None:
        self._events: dict[str, frozenset[str]] = dict(base)

    def register(self, events: Mapping[str, frozenset[str]]) -> None:
        added: dict[str, frozenset[str]] = {}
        for name, properties in events.items():
            problems = [f"event {name!r} is already registered"] if name in self._events else []
            if not _ANALYTICS_NAME.fullmatch(name):
                problems.append(f"{name!r} is not lower-case snake case of 3 to 64 characters")
            problems += [
                f"{p!r} is not lower-case snake case of 1 to 64 characters"
                for p in properties
                if not _ANALYTICS_PROPERTY.fullmatch(p)
            ]
            problems += [
                f"property {p!r} is named like personal data or a secret"
                for p in properties
                if p in SENSITIVE_KEYS or PERSONAL_DATA_WORDS.intersection(p.lower().split("_"))
            ]
            if problems:
                raise ValueError(f"analytics event {name!r} cannot be registered: {'; '.join(problems)}")
            added[name] = frozenset(properties)
        self._events |= added

    def properties(self, event: str) -> frozenset[str] | None:
        """The properties ``event`` may carry; None if it is not allowed at all."""
        return self._events.get(event)


def _filter(
    event: str, properties: Mapping[str, str | int | bool], events: AnalyticsEvents | None = None
) -> dict[str, str | int | bool] | None:
    allowed = ANALYTICS_ALLOWLIST.get(event) if events is None else events.properties(event)
    if allowed is None:
        logger.warning("analytics_event_not_allowlisted", extra={"analytics_event": event})
        return None
    return {k: v for k, v in properties.items() if k in allowed}


class NoopAnalytics:
    """The analytics adapter of an app without an analytics provider: allowlisted events go nowhere."""

    def __init__(self, events: AnalyticsEvents | None = None) -> None:
        self._events = events or AnalyticsEvents()

    def capture(
        self,
        user_id: UUID,
        event: str,
        properties: Mapping[str, str | int | bool],
        *,
        event_id: UUID | None = None,
        occurred_at: datetime | None = None,
    ) -> None:
        _filter(event, properties, self._events)

    def flush(self) -> bool:
        return True

    def shutdown(self) -> None:
        return None
