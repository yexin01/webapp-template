"""Error monitoring with Sentry (spec §11, OBS-02, OBS-05 to OBS-07): the settings, the client's options and
scrubbers, the reporter behind the kernel's ``ErrorReporter`` port, the check of the /integrations page, and what
it adds to the kernel's telemetry: its report of a 5xx the API chose, its flush after a response, and the request's
tags on its transaction.

Without this file the container uses ``NoopErrorReporter``, and a 5xx the API chose is logged and reported nowhere
else. Telemetry never blocks or breaks request handling (OBS-06).
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Literal, Protocol

import sentry_sdk
import sentry_sdk.utils
from pydantic import AliasChoices, BaseModel, Field, SecretStr

from app.kernel.diagnostics import IntegrationInfo, IntegrationKey, IntegrationMode, Outcome, Verdict
from app.kernel.errors import DomainError
from app.kernel.infrastructure.config import REPO_ROOT, AppEnv, CoreSettings, Mode, mode_problems, secret
from app.kernel.infrastructure.observability import ErrorThrottle, server_error_reports, telemetry_flushes
from app.kernel.infrastructure.redaction import (
    MAX_TEXT_LENGTH,
    REDACTED,
    SENSITIVE_KEYS,
    TRUNCATED,
    redact,
    redact_text,
    strip_query,
    strip_url_queries,
)
from app.kernel.ports import ErrorReporter
from app.kernel.request_context import note_unsent_telemetry, request_id_var, request_telemetry_var
from app.kernel.tenancy import TenantContext

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


class SentrySettings(BaseModel):
    error_reporting_mode: Mode = Mode.DISABLED
    sentry_dsn: SecretStr | None = None
    sentry_traces_sample_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    # OBS-02. A deployed bundle has no git checkout, and sentry-sdk does not read Vercel's variables.
    sentry_release: str | None = Field(
        default=None, validation_alias=AliasChoices("SENTRY_RELEASE", "VERCEL_GIT_COMMIT_SHA")
    )


class SentryConfiguration(Protocol):
    """What the Sentry client is built from: ``SentrySettings`` and the core settings' environment (``Settings`` has
    both)."""

    @property
    def app_env(self) -> AppEnv: ...

    @property
    def error_reporting_mode(self) -> Mode: ...

    @property
    def sentry_dsn(self) -> SecretStr | None: ...

    @property
    def sentry_traces_sample_rate(self) -> float: ...

    @property
    def sentry_release(self) -> str | None: ...


def sentry_problems(s: SentrySettings, core: CoreSettings) -> list[str]:
    problems = mode_problems("ERROR_REPORTING_MODE", s.error_reporting_mode, core.app_env)
    if s.error_reporting_mode is Mode.MOCK:
        problems.append("ERROR_REPORTING_MODE must be disabled, sandbox, or live")
    if s.error_reporting_mode in (Mode.SANDBOX, Mode.LIVE) and s.sentry_dsn is None:
        problems.append("SENTRY_DSN is required when ERROR_REPORTING_MODE is enabled")
    if s.sentry_dsn is not None:
        try:
            sentry_sdk.utils.Dsn(secret(s.sentry_dsn))
        except sentry_sdk.utils.BadDsn:  # its message can quote the DSN
            problems.append("SENTRY_DSN must be a Sentry DSN (https://<key>@<host>/<id>)")
    return problems


# ---------------------------------------------------------------------------
# The client's options and scrubbers
# ---------------------------------------------------------------------------


# The most span text one transaction's scrubbing reads: 32 strings at the cap, about 10 ms of redaction.
MAX_SPAN_TEXT = 32 * MAX_TEXT_LENGTH
# Span IDs and timestamps: the SDK fills them, never with caller text, and they must stay whole.
_SPAN_IDENTITY = frozenset({"trace_id", "span_id", "parent_span_id", "start_timestamp", "timestamp"})
# Span and breadcrumb data holding only a query string or a fragment, or a user field (events drop the user).
_DROPPED_DATA = re.compile(r"(?:http|url)\.(?:query|fragment)|user\..+")
# Span and breadcrumb data holding a URL or a request target.
_URL_DATA = frozenset({"url", "http.url", "http.target", "url.full", "url.path"})
# A path segment shaped like a provider's ID: a short lower-case prefix, then 10 or more letters and digits
# (user_2abc... and org_... for Clerk). Any such segment goes, so an ID of a kind nobody listed does not get through.
# The outgoing provider calls carry their IDs in the path.
# pack:stripe:start
# Stripe's are cus_..., price_..., and cs_test_... for a Checkout Session.
# pack:stripe:end
_ID_SEGMENT = re.compile(r"(?<=/)[a-z]{2,6}_(?:(?:test|live)_)?[A-Za-z0-9]{10,}(?![A-Za-z0-9_])")
# The scheme and host of an absolute URL. A target such as `*<anything>` follows the host directly: then it has none.
_ORIGIN = re.compile(r"[a-z][a-z0-9+.-]*://[^/*@]*(?=/|$)", re.IGNORECASE)
# An ERROR log line becomes a Sentry event (the SDK's logging integration). A failure that repeats at one call site,
# with every request or outbox attempt, goes to Sentry at most once a minute per instance (OBS-07, ``before_send``).
LOG_EVENT_INTERVAL_SECONDS = 60.0
_LOG_EVENT_KEYS = 256
# Log fields that name internal things an operator searches by: Sentry searches tags, not ``extra``.
_TAGGED_FIELDS = ("job", "event_type", "handler", "error_code")
# What a copied value may look like: an internal name (``drain-outbox``, ``identity.user_deleted``).
_TAG_VALUE = re.compile(r"[A-Za-z0-9_.:-]{1,100}")
# The name of a request no route matched (OBS-02). The SDK names such a request after its URL (source "url"), whose
# path holds whatever the caller sent: a scanner's probe, a token in a link. Neither redaction nor the {id} rule can
# recognize all of it, so neither the name nor the request's URL keeps the path. The platform's request log has it.
UNMATCHED_TRANSACTION = "unmatched"
# The folders dependencies are installed in. A frame's file outside the frame root keeps the part from the first on.
_PACKAGE_FOLDERS = frozenset({"site-packages", "dist-packages", "node_modules"})
# The API's folder in the repository: the root of the API's Vercel service (vercel.json), which is a deployed
# bundle's root. A deployed frame's path starts with it, as a checkout's does, so one code mapping serves both.
API_FOLDER = "apps/api"
# The folders that hold home folders, as the first folder of an absolute path (Linux's and macOS's), and root's home.
_HOME_PARENTS = frozenset({"home", "Users"})
_ROOT_HOME = "root"


def _normalized(path: str) -> str:
    """``path`` without ``.`` or ``..`` segments and doubled separators. The SDK normalizes ``abs_path``; the code's
    own path, which ``filename`` falls back to, it takes as compiled (``/a/../b``, ``/a//b``)."""
    normal = os.path.normpath(path)
    # POSIX keeps a leading "//" (one "/" on Linux and macOS); Windows keeps "\\" in front of a network path.
    return normal[1:] if os.sep == "/" and normal.startswith("//") else normal


def _frame_root() -> str | None:
    """What stack frame paths are sent relative to (OBS-02), with a separator at its end: the repository in a checkout,
    else the deployed bundle's root (which holds ``index.py`` and ``app/``). None if that is the filesystem's root,
    which holds every home folder. Normalized, as the paths compared with it are."""
    root = Path(_normalized(str(REPO_ROOT if REPO_ROOT is not None else Path(__file__).absolute().parents[3])))
    return f"{root}{os.sep}" if root.name else None


def _frame_prefix() -> str:
    """What a frame path relative to the frame root starts with: nothing in a checkout, whose root is the repository;
    ``API_FOLDER`` in a deployed bundle, whose root is the API's folder. Both send ``apps/api/app/...``."""
    return "" if REPO_ROOT is not None else f"{API_FOLDER}/"


_FRAME_ROOT = _frame_root()
_FRAME_PREFIX = _frame_prefix()


def _home_folder() -> str | None:
    """The home folder of the account this process runs as, normalized and without a drive, with a separator at its
    end. None where there is none to find, or where it is the filesystem's root, which holds every file."""
    try:
        home = os.path.splitdrive(_normalized(str(Path.home())))[1]
    except (RuntimeError, KeyError, OSError):  # no HOME and no account entry: nothing to compare with
        return None
    return f"{home}{os.sep}" if home.strip(os.sep) else None


_HOME_FOLDER = _home_folder()


def _in_home_folder(path: str) -> bool:
    """Whether ``path``, absolute and normalized, lies in a home folder: the account's own (``_HOME_FOLDER``), one in
    ``/home`` or ``/Users``, or root's (``/root``)."""
    path = os.path.splitdrive(path)[1]
    if _HOME_FOLDER is not None and path.startswith(_HOME_FOLDER):
        return True
    parts = path.split(os.sep)
    return (len(parts) > 3 and parts[1] in _HOME_PARENTS) or (len(parts) > 2 and parts[1] == _ROOT_HOME)


def _names_home_folder(filename: str, module: object) -> bool:
    """Whether ``filename``, a relative path, names a home folder: read from the filesystem's root, it lies in one.
    The SDK makes such a path of the code's own path when that is in a home folder and is not ``abs_path`` (code
    compiled to a ``.pyc``, or under a relative path). The path relative to the module's package, which starts with
    the package's folder, names its package even when the package is called ``home``."""
    package, dot, _ = module.partition(".") if isinstance(module, str) else ("", "", "")
    if dot and filename.startswith(f"{package}{os.sep}"):
        return False
    return _in_home_folder(_normalized(os.sep + filename))


def _frame_path(path: str) -> str | None:
    """``path``, a stack frame's absolute file path, without a home folder (OBS-02): relative to the frame root, after
    ``_FRAME_PREFIX``, when the file is under it; from the file's first ``_PACKAGE_FOLDERS`` folder on when it is in
    one; else None. Normalized first, so that no ``..`` climbs back out of either."""
    path = _normalized(path)
    if _FRAME_ROOT is not None and path.startswith(_FRAME_ROOT):
        return _FRAME_PREFIX + path[len(_FRAME_ROOT) :].replace(os.sep, "/")
    parts = path.replace(os.sep, "/").split("/")
    for index, part in enumerate(parts[:-1]):
        if part in _PACKAGE_FOLDERS:
            return "/".join(parts[index:])
    return None


def _scrub_frame_paths(frame: dict[str, Any]) -> None:
    """Rewrites a stack frame's file paths in place so that neither names a home folder (OBS-02).

    ``abs_path`` becomes ``_frame_path``'s value, or goes. ``filename`` is the file relative to its module's package
    and stays, unless it is absolute, or is ``abs_path`` without its leading separators (compared normalized: the SDK
    takes the code's own path as compiled), or names a home folder (``_names_home_folder``): then it gets the same
    rewrite, or keeps the file's name. A second pass leaves a rewritten path as it is, unless the repository itself
    has a top-level ``home``, ``Users`` or ``root`` folder.
    """
    path = frame.get("abs_path")
    absolute = path if isinstance(path, str) and os.path.isabs(path) else None
    if absolute is not None:
        kept = _frame_path(absolute)
        if kept is None:
            del frame["abs_path"]
        else:
            frame["abs_path"] = kept
    filename = frame.get("filename")
    if isinstance(filename, str):
        full = filename if os.path.isabs(filename) else os.sep + filename
        if (
            full == filename
            or (absolute is not None and _normalized(full) == _normalized(absolute))
            or _names_home_folder(filename, frame.get("module"))
        ):
            frame["filename"] = _frame_path(full) or os.path.basename(full)


def _stack_frames(event: Any) -> Iterator[dict[str, Any]]:
    """Every frame of the event's stack traces: its exceptions', its threads' (a log line's stack), and its own."""
    stacks = [event.get("stacktrace")]
    for key in ("exception", "threads"):
        container = event.get(key)
        values = container.get("values") if isinstance(container, dict) else None
        stacks += [value.get("stacktrace") for value in values or [] if isinstance(value, dict)]
    for stack in stacks:
        frames = stack.get("frames") if isinstance(stack, dict) else None
        yield from (frame for frame in frames or [] if isinstance(frame, dict))


def _scrub_trace_text(value: str, max_length: int = MAX_TEXT_LENGTH) -> str:
    """``value`` redacted, with each path or URL in it cut to its origin and path, and each ID in a path replaced."""
    return _ID_SEGMENT.sub("{id}", strip_url_queries(redact_text(value, max_length=max_length)))


class _SpanText:
    """Scrubs the text of one transaction's spans, reading at most ``MAX_SPAN_TEXT`` characters in all.

    It runs where the transaction ends, on the event loop, and the SDK sends up
    to 1,000 spans with text of any length. Text repeated across spans (an
    operation, a query run in a loop) is scrubbed once; new text past the
    budget becomes ``TRUNCATED``.
    """

    def __init__(self) -> None:
        self._budget = MAX_SPAN_TEXT
        self._scrubbed: dict[str, str] = {}

    def __call__(self, value: str) -> str:
        key = value[: MAX_TEXT_LENGTH + 1]  # all of it that redact_text reads
        if key not in self._scrubbed:
            max_length = min(MAX_TEXT_LENGTH, self._budget)
            self._scrubbed[key] = _scrub_trace_text(value, max_length) if max_length > 0 else TRUNCATED
            self._budget -= min(len(value), max_length)
        return self._scrubbed[key]


def _scrub_data(data: Any, text: Callable[[str], str] = _scrub_trace_text) -> Any:
    """Span or breadcrumb data: no query strings, fragments, or user fields, and all text scrubbed."""
    if isinstance(data, dict):
        data = {
            key: strip_query(value) if key in _URL_DATA and isinstance(value, str) else value
            for key, value in data.items()
            if not (isinstance(key, str) and _DROPPED_DATA.fullmatch(key))
        }
    return redact(data, text=text)


def _scrub_span(span: dict[str, Any], text: Callable[[str], str] = _scrub_trace_text) -> None:
    """Scrubs, in place, a span of a transaction or the trace context (root span) of an event."""
    for key, value in span.items():
        if key not in _SPAN_IDENTITY:
            span[key] = _scrub_data(value, text) if key == "data" else redact(value, text=text)


def _matched_route(event: Any) -> str | None:
    """The template of the route that handled the request (the SDK names the transaction after it), if one did."""
    info, name = event.get("transaction_info"), event.get("transaction")
    if isinstance(info, dict) and info.get("source") == "route" and isinstance(name, str) and name.startswith("/"):
        return name
    return None


def _unmatched(event: Any) -> bool:
    """Whether the event belongs to a request no route matched (OBS-02): the SDK names a request after its URL
    (source "url") until a framework names the route that matched it, and at the end when none did."""
    info = event.get("transaction_info")
    return isinstance(info, dict) and info.get("source") == "url"


def _scrub_request(request: dict[str, Any], route: str | None, *, unmatched: bool = False) -> None:
    """Scrubs a request in place. ``route`` is the template of the route that matched, if any; ``unmatched`` says
    that none did (OBS-02)."""
    headers = request.get("headers")
    if isinstance(headers, dict):
        request["headers"] = {
            k: (REDACTED if k.lower() in SENSITIVE_KEYS else _scrub_trace_text(str(v))) for k, v in headers.items()
        }
    for key in ("cookies", "data", "env"):
        if key in request:
            request[key] = REDACTED
    # Like data_collection, never send a query string or fragment, which can hold tokens.
    for key in ("query_string", "fragment"):
        request.pop(key, None)
    if isinstance(request.get("url"), str):
        url = strip_query(request["url"])
        origin = _ORIGIN.match(url)
        if unmatched:
            # The origin only: the path is whatever the caller sent. Without an origin nothing is left to send.
            if origin is None:
                del request["url"]
                return
            url = origin[0]
        elif route is not None:
            # The path of a matched route is its template: the IDs the caller put in the path stay out.
            url = (origin[0] if origin else "") + route
        request["url"] = _scrub_trace_text(url)


def _request_tags() -> dict[str, str]:
    """The tags of the current request: its ID and, once it is authenticated, the internal user and organization IDs.

    Empty outside a request.
    """
    request_id = request_id_var.get()
    if not request_id:
        return {}
    # Lets an operator go from a user's X-Request-ID to the event (OBS-05).
    tags = {"request_id": request_id}
    telemetry = request_telemetry_var.get()
    if telemetry is not None:
        # Internal, pseudonymous IDs: which user and tenant an error affects (OBS-04). Never the ``user`` field.
        ids = {"user_id": telemetry.user_id, "org_id": telemetry.org_id}
        tags.update({name: str(value) for name, value in ids.items() if value is not None})
    return tags


def tag_transaction() -> None:
    """Puts the request's tags (``_request_tags``) on the request's own transaction, as error events get them.

    The request middleware calls it before it resets the request's context: Sentry's ASGI middleware is the
    outermost layer and ends the transaction after that, when ``_scrub_common`` no longer finds the IDs. Only the
    transaction is tagged, never a scope, which outlives the request. The tags are scrubbed with the rest of the
    transaction. Does nothing while Sentry is off or outside a transaction (there is no current span then), and
    never raises (OBS-06).
    """
    try:
        span = sentry_sdk.get_current_span()
        transaction = span.containing_transaction if span is not None else None
        if transaction is not None:
            for name, value in _request_tags().items():
                transaction.set_tag(name, value)
    except Exception:  # noqa: BLE001 - telemetry must never break requests
        logger.warning("transaction_tag_failed")


def _scrub_common(event: Any, *, keep_trace_data: bool) -> None:
    """Scrubs what error events and transactions share, and tags the request ID.

    A request no route matched is named ``UNMATCHED_TRANSACTION`` and keeps its URL's origin only (OBS-02). The
    trace context's ``data`` goes, like any other context's, unless ``keep_trace_data``: a transaction's is its root
    span's, scrubbed like a span's.
    """
    if tags := _request_tags():
        existing = event.get("tags")
        event["tags"] = {**(existing if isinstance(existing, dict) else {}), **tags}
    # The machine's name and the process's arguments, which the SDK adds to every event and transaction: a
    # developer's host name often names a person, and the arguments can hold paths in a home directory.
    event.pop("server_name", None)
    extra = event.get("extra")
    if isinstance(extra, dict):
        extra.pop("sys.argv", None)
    unmatched = _unmatched(event)
    if unmatched:
        # A name of the application's own, as Sentry's "custom" source says: no longer a URL to group by its path.
        event["transaction"] = UNMATCHED_TRANSACTION
        event["transaction_info"] = {"source": "custom"}
    elif isinstance(event.get("transaction"), str):
        event["transaction"] = _scrub_trace_text(event["transaction"])
    request = event.get("request")
    if isinstance(request, dict):
        _scrub_request(request, _matched_route(event), unmatched=unmatched)
    event.pop("user", None)
    contexts = event.get("contexts")
    trace = contexts.pop("trace", None) if isinstance(contexts, dict) else None
    for key in ("extra", "contexts", "tags"):
        if key in event:
            event[key] = redact(event[key], text=_scrub_trace_text)
    if isinstance(trace, dict):
        if "data" in trace and not keep_trace_data:
            trace["data"] = REDACTED
        # Its sampling context, which a caller can set, becomes the envelope's trace header.
        _scrub_span(trace)
        event["contexts"]["trace"] = trace


def _copy_tagged_fields(event: Any) -> None:
    """Copies the ``_TAGGED_FIELDS`` of the event's ``extra`` into its tags, keeping a tag already set.

    Only a value shaped like an internal name is copied: Sentry indexes tags for search.
    """
    extra = event.get("extra")
    if not isinstance(extra, dict):
        return
    fields = {
        name: value
        for name in _TAGGED_FIELDS
        if isinstance(value := extra.get(name), str) and _TAG_VALUE.fullmatch(value)
    }
    if fields:
        tags = event.get("tags")
        event["tags"] = {**fields, **(tags if isinstance(tags, dict) else {})}


def scrub_event(event: Any, _hint: Any) -> Any:
    """Removes secrets, bodies, and personal data; tags the request ID and the log line's ``_TAGGED_FIELDS``.

    Stack frames keep no local variables and no home folder in their file paths (``_scrub_frame_paths``). It is the
    scrubbing half of the hook that ``before_send`` builds for Sentry.
    """
    note_unsent_telemetry()  # the SDK sends in the background: the middleware flushes before the instance idles
    _copy_tagged_fields(event)
    _scrub_common(event, keep_trace_data=False)
    # A message names the address it failed on: an HTTP client's exception quotes the whole URL, so these are
    # scrubbed as a span's text is, with no query string and no provider's ID in a path.
    for exc in (event.get("exception") or {}).get("values", []) or []:
        if isinstance(exc.get("value"), str):
            exc["value"] = _scrub_trace_text(exc["value"])
    for frame in _stack_frames(event):
        frame.pop("vars", None)
        _scrub_frame_paths(frame)
    if isinstance(event.get("message"), str):
        event["message"] = _scrub_trace_text(event["message"])
    logentry = event.get("logentry")
    if isinstance(logentry, dict):
        # ``formatted`` is the log message with the call's arguments already filled in.
        for key in ("message", "formatted"):
            if isinstance(logentry.get(key), str):
                logentry[key] = _scrub_trace_text(logentry[key])
        logentry.pop("params", None)
    return event


def _log_event_key(record: logging.LogRecord) -> tuple[str, ...]:
    """Where an event made from a log line comes from: the logging call (logger, file and line) and, when the line
    reports an exception, the exception's type and the way it was raised: each line of its traceback, from the one
    that caught it to the one that raised it. Two bugs that fail in the same line of a library come to it through
    different lines of the application, so they stay apart. The message and its arguments do not count, so a line
    that quotes what it handled is still one call site."""
    error_type = raised_by = ""
    if record.exc_info and record.exc_info[0] is not None:
        error_type = f"{record.exc_info[0].__module__}.{record.exc_info[0].__qualname__}"
        lines = hashlib.blake2b(digest_size=16)  # a key of one size, however deep the traceback
        trace = record.exc_info[2]
        while trace is not None:
            lines.update(f"{trace.tb_frame.f_code.co_filename}:{trace.tb_lineno}\n".encode(errors="surrogatepass"))
            trace = trace.tb_next
        raised_by = lines.hexdigest()
    return (record.name, f"{record.pathname}:{record.lineno}", error_type, raised_by)


def before_send(log_events: ErrorThrottle) -> Callable[[Any, Any], Any]:
    """Sentry's ``before_send``: drops an event made from a log line when its key (``_log_event_key``) was sent
    within ``log_events``' interval (OBS-07), and scrubs every other event (``scrub_event``).

    Every line still reaches the logs. A dropped event is not marked unsent, so it costs its request no flush.
    A 5xx the API chose (``report_server_error``) and the Integrations test event come from no log line: they are
    only scrubbed. ``sentry_options`` gives each client a throttle of its own.
    """

    def drop_repeats_then_scrub(event: Any, hint: Any) -> Any:
        record = hint.get("log_record") if isinstance(hint, dict) else None
        if isinstance(record, logging.LogRecord) and not log_events.allow(_log_event_key(record)):
            return None
        return scrub_event(event, hint)

    return drop_repeats_then_scrub


def scrub_transaction(event: Any, _hint: Any) -> Any:
    """Sentry ``before_send_transaction``: scrubs a transaction like an error event, and each of its spans.

    Paths and URLs in the transaction name, span descriptions, and span data
    keep only their origin and path; query strings, fragments, and user
    fields are dropped, and all other text is redacted. The spans' text is
    read up to ``MAX_SPAN_TEXT`` characters in all.
    """
    _scrub_common(event, keep_trace_data=True)
    text = _SpanText()
    for span in event.get("spans") or []:
        if isinstance(span, dict):
            _scrub_span(span, text)
    return event


def scrub_breadcrumb(crumb: Any, _hint: Any) -> Any:
    """Sentry ``before_breadcrumb``: redacts the message and data; HTTP data keeps no query string or fragment."""
    if isinstance(crumb.get("message"), str):
        crumb["message"] = _scrub_trace_text(crumb["message"])
    if "data" in crumb:
        crumb["data"] = _scrub_data(crumb["data"])
    return crumb


def _never_sample(_sampling_context: Any) -> float:
    return 0.0


def sentry_options(settings: SentryConfiguration) -> dict[str, Any]:
    if settings.sentry_dsn is None:
        raise ValueError("SENTRY_DSN is required")
    return {
        "dsn": settings.sentry_dsn.get_secret_value(),
        "environment": settings.app_env.value,
        "release": settings.sentry_release,  # None: sentry-sdk derives one (SENTRY_RELEASE, git, CI)
        # Collect nothing personal or request-derived by default; the
        # before_send* scrubbers are a second line of defense.
        "data_collection": {
            "user_info": False,
            "cookies": {"mode": "off"},
            "http_headers": {"request": {"mode": "off"}},
            "http_bodies": [],
            "url_query_params": {"mode": "off"},
            "graphql": {"document": False, "variables": False},
            "gen_ai": {"inputs": False, "outputs": False},
            "database_query_data": False,
            "queues": False,
            "stack_frame_variables": False,
        },
        "traces_sample_rate": settings.sentry_traces_sample_rate,
        # At 0 the rate alone still traces each request whose caller sends a sampled trace; a sampler overrides
        # that. Tracing stays on, so each request still continues its caller's trace and its errors link to it.
        "traces_sampler": None if settings.sentry_traces_sample_rate else _never_sample,
        # Spans then travel only inside transactions, which before_send_transaction scrubs.
        "trace_lifecycle": "static",
        # No outgoing call to a provider (Clerk, or any other) carries sentry-trace or baggage: they hold the
        # release, environment, trace ID and route names, and no provider has a use for them.
        "trace_propagation_targets": [],
        "before_send": before_send(ErrorThrottle(LOG_EVENT_INTERVAL_SECONDS, _LOG_EVENT_KEYS)),
        "before_send_transaction": scrub_transaction,
        "before_breadcrumb": scrub_breadcrumb,
        "max_breadcrumbs": 50,
    }


def init_error_reporting(settings: SentryConfiguration) -> bool:
    """Starts the Sentry client while ``ERROR_REPORTING_MODE`` is sandbox or live with a DSN; says whether it did."""
    if settings.error_reporting_mode not in (Mode.SANDBOX, Mode.LIVE) or settings.sentry_dsn is None:
        return False
    sentry_sdk.init(**sentry_options(settings))
    return True


class IntegrationTestError(Exception):
    """Synthetic error sent by the integrations diagnostics page."""


class SentryErrorReporter:
    """Sends a synthetic error through the configured Sentry client and scrubbers."""

    def __init__(self, flush_timeout_seconds: float = 5.0) -> None:
        self._flush_timeout = flush_timeout_seconds

    def send_test_event(self) -> str | None:
        if not sentry_sdk.is_initialized():
            return None
        try:
            raise IntegrationTestError("Synthetic error from the integrations diagnostics page")
        except IntegrationTestError as exc:
            event_id = sentry_sdk.capture_exception(exc, tags={"integration_test": "true"})
        sentry_sdk.flush(timeout=self._flush_timeout)
        return event_id


def sentry_error_reporter(s: SentrySettings) -> SentryErrorReporter | None:
    """Sentry's reporter while ``ERROR_REPORTING_MODE`` is sandbox or live; else None."""
    if s.error_reporting_mode in (Mode.SANDBOX, Mode.LIVE):
        return SentryErrorReporter()
    return None


# ---------------------------------------------------------------------------
# What Sentry adds to the kernel's telemetry
# ---------------------------------------------------------------------------

_server_errors = ErrorThrottle(interval_seconds=60.0, max_keys=256)


def report_server_error_to_sentry(exc: DomainError, level: Literal["error", "warning"]) -> None:
    """Report a 5xx the API chose to Sentry, at most once a minute per cause on this instance (OBS-07).

    The kernel's ``report_server_error`` hands it here (``server_error_reports``): the error handler consumes a
    ``DomainError`` before Sentry's hooks look at it, and they report only an error with a ``status_code``. The
    event passes ``before_send`` like any other, and carries the request ID. This never waits for the network
    (OBS-06): the SDK sends in the background.
    """
    if not sentry_sdk.is_initialized():
        return
    cause = type(exc.__cause__).__name__ if exc.__cause__ is not None else ""
    # Public messages of these errors are constants, so a cause is told apart by its code and type.
    if not _server_errors.allow((exc.code, exc.public_message, cause)):
        return
    sentry_sdk.capture_exception(
        exc, level=level, tags={"error_code": exc.code}, fingerprint=["{{ default }}", exc.code, cause]
    )


def flush_sentry(timeout_seconds: float) -> None:
    """Send now what this process queued for Sentry, waiting at most ``timeout_seconds``; nothing while Sentry is off.

    The kernel's ``flush_telemetry`` calls it (``telemetry_flushes``), and logs its failure as the ``sentry`` service's.
    """
    if sentry_sdk.is_initialized():
        sentry_sdk.flush(timeout=timeout_seconds)


server_error_reports.append(report_server_error_to_sentry)
telemetry_flushes["sentry"] = flush_sentry


# ---------------------------------------------------------------------------
# The integration on /integrations
# ---------------------------------------------------------------------------


def describe_error_reporting(s: SentryConfiguration) -> IntegrationInfo:
    return IntegrationInfo(
        IntegrationKey.ERROR_REPORTING,
        "Sentry",
        IntegrationMode(s.error_reporting_mode.value),
        (
            f"Environment: {s.app_env.value}",
            f"Trace sample rate: {s.sentry_traces_sample_rate}",
            "User data, headers, bodies, and query strings are not collected",
        ),
    )


class ErrorReportingProbe:
    def __init__(self, info: IntegrationInfo, reporter: ErrorReporter) -> None:
        self._info = info
        self._reporter = reporter

    @property
    def info(self) -> IntegrationInfo:
        return self._info

    def check(self, ctx: TenantContext) -> Verdict:
        event_id = self._reporter.send_test_event()
        if event_id is None:
            return Verdict(Outcome.FAILED, "Sentry did not queue the test error.", "not_sent")
        return Verdict(
            Outcome.SENT,
            "Queued and flushed a synthetic IntegrationTestError. The SDK does not confirm delivery: "
            "find the event ID in Sentry and confirm that no personal data was captured.",
            reference=event_id,
        )
