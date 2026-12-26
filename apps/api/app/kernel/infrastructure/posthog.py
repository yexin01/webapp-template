"""Product analytics with PostHog (spec §11, OBS-03): the settings, the adapter behind the kernel's ``Analytics``
port, and the check of the /integrations page.

Without this file the container uses ``NoopAnalytics``: modules still capture their allowlisted events, and the
events go nowhere. Telemetry never blocks or breaks request handling (OBS-06): the adapter logs and swallows its
failures.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import datetime
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import AliasChoices, BaseModel, Field

from app.kernel.diagnostics import IntegrationInfo, IntegrationKey, IntegrationMode, Outcome, Verdict
from app.kernel.events import SLOW_PLACES
from app.kernel.infrastructure.config import CoreSettings, Mode, mode_problems
from app.kernel.infrastructure.observability import AnalyticsEvents, _filter
from app.kernel.ports import Analytics
from app.kernel.request_context import note_unsent_telemetry
from app.kernel.tenancy import TenantContext

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


class PostHogSettings(BaseModel):
    analytics_mode: Mode = Mode.DISABLED
    posthog_project_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("POSTHOG_PROJECT_API_KEY", "NEXT_PUBLIC_POSTHOG_KEY"),
    )
    posthog_host: str = Field(
        default="https://us.i.posthog.com",
        validation_alias=AliasChoices("POSTHOG_HOST", "NEXT_PUBLIC_POSTHOG_HOST"),
    )


def posthog_problems(s: PostHogSettings, core: CoreSettings) -> list[str]:
    problems = mode_problems("ANALYTICS_MODE", s.analytics_mode, core.app_env)
    if s.analytics_mode is Mode.MOCK:
        problems.append("ANALYTICS_MODE must be disabled, sandbox, or live")
    if s.analytics_mode in (Mode.SANDBOX, Mode.LIVE) and not s.posthog_project_api_key:
        problems.append("NEXT_PUBLIC_POSTHOG_KEY is required when ANALYTICS_MODE is enabled")
    if s.posthog_project_api_key:
        # The key is inlined into every browser bundle, so a secret one must never get this far.
        if re.match(r"ph[xsar]_", s.posthog_project_api_key):
            problems.append(
                "NEXT_PUBLIC_POSTHOG_KEY (or POSTHOG_PROJECT_API_KEY) holds a secret PostHog credential "
                "(personal, secret or OAuth key); use the project token (phc_...) from Project settings"
            )
        elif not re.fullmatch(r"phc_\S+", s.posthog_project_api_key):
            problems.append(
                "NEXT_PUBLIC_POSTHOG_KEY (or POSTHOG_PROJECT_API_KEY) must be a PostHog project token (phc_...)"
            )
    host = urlsplit(s.posthog_host)
    if host.scheme not in ("http", "https") or not host.hostname:
        problems.append("NEXT_PUBLIC_POSTHOG_HOST (or POSTHOG_HOST) must be an absolute http(s) URL")
    return problems


def posthog_analytics(s: PostHogSettings, events: AnalyticsEvents) -> PostHogAnalytics | None:
    """The PostHog adapter while ``ANALYTICS_MODE`` is sandbox or live with a project token; else None."""
    if s.analytics_mode in (Mode.SANDBOX, Mode.LIVE) and s.posthog_project_api_key:
        return PostHogAnalytics(api_key=s.posthog_project_api_key, host=s.posthog_host, events=events)
    return None


# ---------------------------------------------------------------------------
# The integration on /integrations
# ---------------------------------------------------------------------------


def describe_analytics(s: PostHogSettings) -> IntegrationInfo:
    """Never a key value: the host is PostHog's ingestion address (or the project's proxy)."""
    return IntegrationInfo(
        IntegrationKey.ANALYTICS,
        "PostHog",
        IntegrationMode(s.analytics_mode.value),
        (f"Host: {s.posthog_host}", "Only allowlisted events and properties are sent"),
    )


class AnalyticsProbe:
    def __init__(self, info: IntegrationInfo, analytics: Analytics) -> None:
        self._info = info
        self._analytics = analytics

    @property
    def info(self) -> IntegrationInfo:
        return self._info

    def check(self, ctx: TenantContext) -> Verdict:
        self._analytics.capture(ctx.user_id, "integration_test_sent", {"source": "api"})
        if not self._analytics.flush():
            # flush() returns False for either case; only the API logs tell them apart.
            return Verdict(
                Outcome.FAILED,
                "Could not confirm that PostHog accepted the test event: an export failed, "
                "or this API instance's analytics queue did not drain within the flush timeout.",
                "export_failed",
            )
        return Verdict(
            Outcome.PASSED,
            "PostHog accepted the event integration_test_sent. Confirm it under Activity in PostHog.",
        )


# ---------------------------------------------------------------------------
# The adapter
# ---------------------------------------------------------------------------

# Per process, after a response at most 9 dispatches of events that are not slow (DATABASE_WORKER_POOL_MAX_SIZE - 1,
# of at most 10) and SLOW_PLACES of slow ones, whose chains go on there, and a drain, send at once.
_SENDING_THREADS = 9 + SLOW_PLACES + 1


@dataclass(frozen=True, slots=True)
class _Pending:
    """What a caller captured since its last flush."""

    # Whether PostHog accepted every event sent with an event ID; None: none was sent.
    accepted: bool | None = None
    # Whether the client refused a capture without an event ID.
    refused: bool = False


_NOTHING_PENDING = _Pending()


class PostHogAnalytics:
    """PostHog client identified by internal user ID only.

    A capture without an event ID (the request path) is queued and exported in
    batches by a background thread, so it never waits (OBS-06). A capture with
    one (an outbox handler's) is sent on its own before ``capture`` returns,
    waiting at most ``confirm_timeout_seconds``, so ``flush`` can confirm it
    without waiting on what other requests queued. PostHog deduplicates an
    event by its uuid (the event ID) together with its event, distinct ID,
    and timestamp, so a redelivered outbox event counts once.

    While PostHog does not answer, those waits cannot pile up across handlers
    and the after-response dispatch slots they run in: once a send times out,
    the next ones are reported unconfirmed at once, without being sent, for
    ``cooldown_seconds`` (measured with ``clock``). Then one trial send goes
    through, and the cooldown ends once PostHog answers one in time. The outbox
    retries every event that was not confirmed.

    What ``flush`` confirms is kept per caller, in a context variable: each
    request, after-response dispatch, and job run has a context of its own, so
    what one captured never decides another's flush, even on a reused thread.
    """

    def __init__(
        self,
        *,
        api_key: str,
        host: str,
        flush_timeout_seconds: float = 5.0,
        confirm_timeout_seconds: float = 2.0,
        cooldown_seconds: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
        events: AnalyticsEvents | None = None,
    ) -> None:
        # Imported here, not at the top: only an app that sends analytics pays for the SDK at its start, as this is
        # built then (tests/unit/test_startup_imports.py).
        from posthog import Posthog

        self._events = events or AnalyticsEvents()
        self._flush_timeout = flush_timeout_seconds
        self._confirm_timeout = confirm_timeout_seconds
        self._cooldown = cooldown_seconds
        self._clock = clock
        self._failures = 0
        self._quiet_until: float | None = None  # guarded by _lock; None: sends go through
        self._lock = threading.Lock()
        self._pending: ContextVar[_Pending] = ContextVar(f"analytics_pending_{id(self)}", default=_NOTHING_PENDING)
        self._client = Posthog(
            api_key,
            host=host,
            disable_geoip=True,
            max_retries=1,
            timeout=3,
            max_queue_size=1_000,
            on_error=self._on_error,
        )
        # Longer than the confirm timeout, so a PostHog that does not answer always shows as a send that timed out.
        self._sender = Posthog(
            api_key, host=host, disable_geoip=True, sync_mode=True, timeout=2 * confirm_timeout_seconds
        )
        # The SDK's timeout bounds one connection attempt, not a send: it retries, and tries every address.
        self._sending = ThreadPoolExecutor(max_workers=_SENDING_THREADS, thread_name_prefix="analytics-send")

    def _on_error(self, error: Exception, _items: object) -> None:
        with self._lock:
            self._failures += 1
        logger.warning("analytics_export_failed", extra={"error_type": type(error).__name__})

    def capture(
        self,
        user_id: UUID,
        event: str,
        properties: Mapping[str, str | int | bool],
        *,
        event_id: UUID | None = None,
        occurred_at: datetime | None = None,
    ) -> None:
        filtered = _filter(event, properties, self._events)
        pending = self._pending.get()
        if event_id is not None:
            # An event dropped by the allowlist has nothing to confirm.
            accepted = filtered is None or self._send(user_id, event, filtered, event_id, occurred_at)
            self._pending.set(replace(pending, accepted=accepted and pending.accepted is not False))
        elif filtered is not None and not self._queue(user_id, event, filtered, occurred_at):
            self._pending.set(replace(pending, refused=True))

    def _queue(
        self, user_id: UUID, event: str, properties: dict[str, str | int | bool], occurred_at: datetime | None
    ) -> bool:
        """Queue the event for the background export. False if the client refused it."""
        note_unsent_telemetry()
        try:
            # A timestamp of None means the current time.
            return (
                self._client.capture(event, distinct_id=str(user_id), properties=properties, timestamp=occurred_at)
                is not None
            )
        except Exception:  # noqa: BLE001 - telemetry must never break requests
            logger.warning("analytics_capture_failed")
            return False

    def _send(
        self,
        user_id: UUID,
        event: str,
        properties: dict[str, str | int | bool],
        event_id: UUID,
        occurred_at: datetime | None,
    ) -> bool:
        """Send the event now, on its own. True once PostHog accepted it within the confirm timeout."""
        if not self._may_send():
            return False
        try:
            sending = self._sending.submit(
                self._sender.capture,
                event,
                distinct_id=str(user_id),
                properties=properties,
                uuid=str(event_id),
                timestamp=occurred_at,
            )
        except RuntimeError:  # shut down
            logger.warning("analytics_capture_failed")
            return False
        try:
            # The client returns None for an event it did not send or PostHog did not accept.
            accepted = sending.result(timeout=self._confirm_timeout) is not None
        except TimeoutError:
            sending.cancel()  # if it has not started, it never will
            with self._lock:
                self._quiet_until = self._clock() + self._cooldown
            logger.warning(
                "analytics_send_unconfirmed",
                extra={"confirm_timeout_seconds": self._confirm_timeout, "cooldown_seconds": self._cooldown},
            )
            return False
        except Exception:  # noqa: BLE001
            logger.warning("analytics_capture_failed")
            accepted = False
        with self._lock:
            self._quiet_until = None  # answered in time, accepted or not
        return accepted

    def _may_send(self) -> bool:
        """False during a cooldown. Once it is over, one trial send at a time goes through."""
        with self._lock:
            if self._quiet_until is None:
                return True
            now = self._clock()
            if now < self._quiet_until:
                return False
            self._quiet_until = now + self._cooldown  # the others keep failing fast while the trial waits
            return True

    def flush(self) -> bool:
        """Confirm what the caller captured since its last flush.

        After captures with an event ID (each sent, or given up, before
        ``capture`` returned): True only if PostHog accepted every one. It waits
        on nothing else, so an outbox handler's confirmation never depends on
        what other requests queued.

        Otherwise it exports the shared queue now: True only if PostHog accepted
        everything queued, within the flush timeout. The client's flush returns
        quietly when its timeout runs out with events still unsent, and a slow
        host reports failure (``on_error``) only after its retries, so a
        timed-out flush confirms nothing. Events other requests keep queueing
        can stop the queue from draining in time, which also returns False,
        while events queued once it drained do not count. It also returns False
        if the client refused one of the caller's captures (its queue was full
        or closed): that event is never exported.
        """
        pending = self._pending.get()
        self._pending.set(_NOTHING_PENDING)
        if pending.accepted is not None:
            return pending.accepted
        if pending.refused:
            return False
        with self._lock:
            before = self._failures
        deadline = time.monotonic() + self._flush_timeout
        try:
            self._client.flush(timeout_seconds=self._flush_timeout)
        except Exception:  # noqa: BLE001
            logger.warning("analytics_flush_failed")
            return False
        if self._client.queue.unfinished_tasks and time.monotonic() >= deadline:
            logger.warning("analytics_flush_unconfirmed", extra={"flush_timeout_seconds": self._flush_timeout})
            return False
        with self._lock:
            return self._failures == before

    def shutdown(self) -> None:
        # A send still in flight ends on its own; its handler has stopped waiting, or soon will.
        self._sending.shutdown(wait=False, cancel_futures=True)
        try:
            self._client.shutdown()
        except Exception:  # noqa: BLE001
            logger.warning("analytics_shutdown_failed")
