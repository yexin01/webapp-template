"""Core settings shared by every module (ENV-02 to ENV-05).

Each module declares its own settings next to its code
(``app/modules/<name>/settings.py``), and ``app.settings`` composes them into
one validated ``Settings`` class. Settings are read once at startup from the
process environment and, for local development, from the repository-root
``.env`` file. Validation failures name the offending variables but never
print their values.
"""

from __future__ import annotations

import ipaddress
import logging
import os
import re
from enum import StrEnum
from pathlib import Path
from urllib.parse import unquote, urlsplit

import psycopg
from psycopg.conninfo import conninfo_to_dict
from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.kernel.infrastructure.db import REQUEST_THREADS

# Where a key or a caller's words may be sent, for the settings that name a provider's address: a settings file may
# import this module and no other of the infrastructure's.
from app.kernel.infrastructure.provider_address import is_this_machine as is_this_machine
from app.kernel.infrastructure.provider_address import may_be_sent as may_be_sent
from app.kernel.infrastructure.provider_address import scheme_and_host as scheme_and_host

# Both pools together leave request threads for threads waiting for a connection and
# for bounded blocking work, such as a module's calls to its provider.
POOLS_MAX_TOTAL = REQUEST_THREADS - 10

# In a repository checkout this file is apps/api/app/kernel/infrastructure/config.py,
# five levels below the root, which holds pnpm-workspace.yaml. A deployed bundle
# holds only the API package (index.py and app/ at the function root), so it has
# no repository root and no .env file (DEC-001). Symlinks are kept, not resolved,
# so a symlinked checkout still finds its root.
_HERE = Path(__file__).absolute()
_CANDIDATE = _HERE.parents[5] if len(_HERE.parents) > 5 else None
REPO_ROOT: Path | None = (
    _CANDIDATE if _CANDIDATE is not None and (_CANDIDATE / "pnpm-workspace.yaml").is_file() else None
)
if REPO_ROOT is not None and not (REPO_ROOT / "supabase" / "migrations").is_dir():  # pragma: no cover - layout guard
    raise RuntimeError(f"repository root not found from {__file__}")
ENV_FILE: Path | None = REPO_ROOT / ".env" if REPO_ROOT is not None else None
# What the settings read beside the environment. SKIP_ROOT_ENV_FILE=1 leaves the file out, in the web app too
# (next.config.ts), for a run whose environment holds every setting: an empty one there is then unset, and does not
# come from the file.
DOTENV: Path | None = None if os.environ.get("SKIP_ROOT_ENV_FILE") == "1" else ENV_FILE


class AppEnv(StrEnum):
    LOCAL = "local"
    TEST = "test"
    PREVIEW = "preview"
    PRODUCTION = "production"


class VercelEnv(StrEnum):
    """The environment Vercel runs a deployment in (VERCEL_ENV), at build time and at runtime."""

    PRODUCTION = "production"
    PREVIEW = "preview"
    DEVELOPMENT = "development"


# The application environment a deployment gets when APP_ENV is unset.
_APP_ENV_FROM_PLATFORM = {
    VercelEnv.PRODUCTION: AppEnv.PRODUCTION,
    VercelEnv.PREVIEW: AppEnv.PREVIEW,
    VercelEnv.DEVELOPMENT: AppEnv.LOCAL,
}


class Mode(StrEnum):
    """Integration mode for one external provider."""

    DISABLED = "disabled"
    MOCK = "mock"
    SANDBOX = "sandbox"
    LIVE = "live"


class ConfigError(RuntimeError):
    """Raised for invalid configuration. Messages contain names only."""


def secret(value: SecretStr | None) -> str:
    return value.get_secret_value() if value is not None else ""


def key_problems(name: str, key: str) -> list[str]:
    """What is wrong with a secret that goes into a request's header or signature, ``name`` being its setting: a space,
    a line break or another character that is not printable ASCII is refused there, with the key in the error, or makes
    every signature wrong. The problem does not repeat the key."""
    if all("!" <= char <= "~" for char in key):
        return []
    return [f"{name} must be printable ASCII without spaces or line breaks"]


def database_url_invalid(name: str) -> str:
    """The text for a URL that fails in a way nothing more specific can be said about, without quoting any of it.

    Both likely causes, and no more: libpq's own reason quotes the URL, password included, so it is never shown.
    """
    return (
        f"{name} is not a valid PostgreSQL connection string. Percent-encode special characters in the password, "
        "and remove query parameters PostgreSQL's client does not know, such as ?pgbouncer=true or "
        "connection_limit (sslmode is accepted)"
    )


# libpq reads a string that starts with one of these as a URL, and any other string as key=value pairs.
_URL_PREFIXES = ("postgresql://", "postgres://")
# In a URL libpq keeps these as part of the value they are in. (Between the pairs of a key=value string they separate.)
_LINE_BREAK_OR_TAB = re.compile(r"[\r\n\t]")
# A "%" that two hex digits do not follow. libpq decodes percent-escapes in every part of a URL, and in nothing else.
_BAD_PERCENT_ESCAPE = re.compile(r"%(?![0-9A-Fa-f]{2})")
# libpq's scan for the user information: up to the first "@" or "/", and it is user information only if that is an "@".
_USER_INFORMATION = re.compile(r"postgres(?:ql)?://[^@/]*@")
# libpq's reason for a query parameter it refuses. Only an identifier is taken from it (see database_url_problem).
_REFUSED_PARAMETER = re.compile(r'invalid URI query parameter: "([A-Za-z_][A-Za-z0-9_]*)"\s*')
# The query parameters other clients and hosts put in a connection string that libpq does not know: Prisma's, the
# Supabase pooler's (supa) and JDBC's. Only these are ever named: any other key libpq refuses can be a piece of a
# password (see database_url_problem).
_FOREIGN_PARAMETERS = frozenset(
    {
        "pgbouncer",
        "connection_limit",
        "pool_timeout",
        "socket_timeout",
        "statement_cache_size",
        "schema",
        "sslaccept",
        "sslidentity",
        "supa",
        "currentSchema",
        "prepareThreshold",
    }
)
# A password given as a query parameter: an unencoded "&" in it starts what libpq reads as another parameter. It is
# looked for in the decoded URL, because libpq decodes percent-escapes in a parameter's key as in its value.
_PASSWORD_PARAMETER = re.compile(r"[?&](?:ssl)?password=")
_ENCODE_SPECIALS = "percent-encode special characters in the password (':' as %3A, '/' as %2F, '@' as %40)"


def _not_a_valid_url(name: str, fault: str) -> str:
    return f"{name} is not a valid PostgreSQL connection string: {fault}"


def database_url_problem(name: str, url: str) -> str | None:
    """None if libpq can parse ``url`` into what it looks like, else which part is wrong, without quoting a value.

    libpq's own reason quotes the URL, password included, so it is never shown. What is shown is the kind of fault
    and, for a query parameter that other clients use and libpq does not know (``_FOREIGN_PARAMETERS``), its name:
    nothing else of the URL. Some URLs parse and still put part of the password in the port, the host, or the
    database name, which connection errors quote too: an unencoded ``/`` in the password ends the host part early, so
    the rest of the password and the real host land in the database name, after an ``@`` that a database name never
    needs.

    What libpq refuses as a query parameter can be a piece of the password, so a parameter is named only when it is
    one of ``_FOREIGN_PARAMETERS``, the URL has user information and no ``@`` after it, and no password is given as a
    query parameter. An ``@`` after the user information means it ended early, as in
    ``postgresql://user:pw/x?piece=1@host/db``; a URL without user information can be one whose host was left out,
    as in ``postgresql://user:pw?piece=1``; and an unencoded ``&`` in ``?password=...`` starts another parameter,
    however the key is written (``?%70assword=...`` is the same key to libpq). The text is otherwise
    ``database_url_invalid``, which says nothing about the URL, like the one for a fault that none of these kinds
    describes.

    A well-formed percent-escape of a byte that is not UTF-8 (``%E9``) passes libpq, but the driver cannot decode
    what libpq returns, and the decoder's own message quotes the byte and where it is: that fault is named, and
    nothing of the decoder's message is shown.
    """
    if url.startswith(_URL_PREFIXES) and _LINE_BREAK_OR_TAB.search(url):
        return _not_a_valid_url(
            name,
            "it has a line break or a tab in it, which would become part of a value. Remove it (a value read from a "
            "file, or pasted from a wrapped line, often carries one)",
        )
    if url.startswith(_URL_PREFIXES) and _BAD_PERCENT_ESCAPE.search(url):
        return _not_a_valid_url(
            name,
            f"it has a '%' that is not followed by two hex digits. Encode a literal '%' as %25, and {_ENCODE_SPECIALS}",
        )
    try:
        params = conninfo_to_dict(url)
    except UnicodeDecodeError:
        return _not_a_valid_url(
            name,
            "a percent-escape in it decodes to bytes that are not UTF-8. Percent-encode each character of the "
            "password from its UTF-8 bytes",
        )
    except psycopg.Error as exc:
        refused = _REFUSED_PARAMETER.fullmatch(str(exc))
        user_information = _USER_INFORMATION.match(url)
        if (
            refused is not None
            and refused[1] in _FOREIGN_PARAMETERS
            and user_information is not None
            and "@" not in url[user_information.end() :]
            and not _PASSWORD_PARAMETER.search(unquote(url))
        ):
            return _not_a_valid_url(
                name,
                f'PostgreSQL\'s client does not know the query parameter "{refused[1]}". Remove it, and any other '
                "parameter that is not a PostgreSQL connection option (sslmode is accepted)",
            )
        return database_url_invalid(name)
    ports = str(params.get("port") or "").split(",")
    if not all(not p or (p.isascii() and p.isdigit()) for p in ports):
        return _not_a_valid_url(
            name,
            "the port is not a number. An unencoded ':', '/' or '@' in the password can split the URL before "
            f"the port, so {_ENCODE_SPECIALS}",
        )
    if any("@" in str(params.get(key) or "") for key in ("host", "dbname")):
        return _not_a_valid_url(
            name,
            "the host or the database name contains an '@'. An unencoded '@' or '/' in the password can end the user "
            f"information early, so {_ENCODE_SPECIALS}",
        )
    return None


def http_origin(value: str) -> str | None:
    """``value`` as a browser sends it in ``Origin`` (lowercase scheme and host, default port dropped).

    None unless ``value`` is a bare http(s) origin: no path, query, fragment, or credentials.
    """
    if not value or any(c.isspace() or c in "?#@" for c in value):
        return None
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        return None
    host = parts.hostname
    if parts.scheme not in ("http", "https") or not host or parts.path not in ("", "/"):
        return None
    if ":" in host:
        try:
            ipaddress.IPv6Address(host)
        except ValueError:
            return None
        host = f"[{host}]"
    elif not re.fullmatch(r"[a-z0-9_]([a-z0-9_.-]*[a-z0-9_])?", host):
        return None
    default_port = 443 if parts.scheme == "https" else 80
    return f"{parts.scheme}://{host}" + (f":{port}" if port not in (None, default_port) else "")


# pack:mcp:start
# The characters RFC 3986 §2 allows in a URI, a "%" only as the start of a percent-encoded octet, and neither "?"
# nor "#": no space, no control character, nothing beyond ASCII, and no quote or backslash, so a resource can
# stand in a quoted string of a WWW-Authenticate challenge as it is.
_RESOURCE_TEXT = re.compile(r"(?:[A-Za-z0-9\-._~:/\[\]@!$&'()*+,;=]|%[0-9A-Fa-f]{2})+")


def canonical_resource(url: str) -> str:
    """A resource URL in its canonical form (RFC 8707; MCP's "canonical server URI").

    Lower-case scheme and host, no default port, no trailing ``/``; the path keeps its case. The
    MCP settings derive the resource they advertise with it, and the access-token verifier
    compares each ``aud`` entry in this form: ``HTTPS://App.Example.com:443/api/v1/mcp/``
    matches, another host or path does not. The origin follows the rule ``APP_BASE_URL`` follows
    (``http_origin``), so the resource derived from it is already canonical.

    Anything else is refused rather than read generously (DEC-016, fail closed):

    - a character RFC 3986 does not allow in a URI, and a ``%`` that starts no percent-encoded
      octet: ``urlsplit`` drops some whitespace and control characters, so the resource with a
      newline after it, or a space before it, would otherwise equal the resource;
    - a query or a fragment: RFC 8707 §2 forbids the fragment and advises against the query;
    - user information, a host that is not a plain DNS name or IP literal, and a port out of range.

    Raises ``ValueError`` for anything but such a URL. The message says what a resource is and
    never repeats the URL, which may hold user information.
    """
    if not _RESOURCE_TEXT.fullmatch(url):
        raise ValueError(
            "a resource is an absolute http(s) URL in the characters RFC 3986 allows, with no query or fragment"
        )
    try:
        parts = urlsplit(url)  # raises ValueError for a bracketed host that is no IP address
    except ValueError:
        parts = None
    origin = http_origin(f"{parts.scheme}://{parts.netloc}") if parts and parts.netloc else None
    if parts is None or origin is None:
        raise ValueError("a resource names an http(s) origin: a host, an optional port, no user information")
    return origin + parts.path.rstrip("/")


# pack:mcp:end
def is_bare_hostname(value: str) -> bool:
    """A lowercase hostname with at least one dot: no scheme, port, path, or wildcard."""
    return re.fullmatch(r"(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", value) is not None


def _without_blank_values(data: object) -> object:
    """``KEY=`` in .env means "not set", never an empty value."""
    if isinstance(data, dict):
        for key in list(data):
            if isinstance(data[key], str) and not data[key].strip():
                del data[key]
    return data


def mode_problems(name: str, mode: Mode, app_env: AppEnv) -> list[str]:
    """The environment rules every integration mode follows."""
    production = app_env is AppEnv.PRODUCTION
    if mode is Mode.LIVE and not production:
        return [f"{name}=live is only allowed when APP_ENV=production"]
    if production and mode in (Mode.MOCK, Mode.SANDBOX):
        return [f"{name}={mode.value} is not allowed when APP_ENV=production"]
    return []


class CoreSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=DOTENV,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        hide_input_in_errors=True,
        # Empty means unset in the environment too, so an empty name never hides its alias (CLERK_PUBLISHABLE_KEY).
        env_ignore_empty=True,
    )

    app_env: AppEnv = AppEnv.LOCAL
    # What Vercel sets on a deployment (build and runtime). They bind app_env to the platform (ENV-01).
    vercel_env: VercelEnv | None = None
    vercel_url: str | None = None
    vercel_branch_url: str | None = None
    app_base_url: str = "http://localhost:3000"
    log_level: str = "INFO"
    max_request_body_bytes: int = Field(default=1_000_000, ge=1_024, le=4_000_000)
    # POST, PUT, PATCH and DELETE requests one signed-in user may send per minute to routes without a limit of
    # their own (SEC-09).
    writes_per_user_per_minute: int = Field(default=60, ge=1, le=600)

    # Database (DEC-008). Two pools: request work (app_api) and system work (app_worker).
    database_url: SecretStr | None = None
    # Well below the request threads (40, db.REQUEST_THREADS): admitted scoped
    # requests plus threads waiting for a connection must fit in them.
    database_pool_max_size: int = Field(default=5, ge=1, le=30)
    # System work (the outbox, jobs, webhooks) takes its connections from this pool. At least two, so that work
    # holding one connection never leaves other system work without; at most ten, a fixed cap well below the
    # request threads (tests/unit/test_config.py, test_the_worker_pool_is_capped_below_the_request_threads).
    # pack:stripe:start
    # Billing synchronization may hold all but one (BILL-10), and each of those slots holds a request thread across
    # Stripe calls.
    # pack:stripe:end
    database_worker_pool_max_size: int = Field(default=3, ge=2, le=10)
    database_connect_timeout_seconds: float = Field(default=5.0, gt=0, le=30)
    database_statement_timeout_ms: int = Field(default=10_000, ge=100, le=60_000)
    # The longest a transaction may wait for its next statement before the server ends the session (the caller gets
    # a 503, and nothing commits). It bounds each idle gap inside a transaction, not the whole transaction. A client
    # that stops mid-transaction (a frozen or killed function instance, a hung thread, a partition) then gives back
    # its row locks, its advisory locks, and its pooled connection. It is set per transaction, so a
    # transaction-mode pooler is not affected. 0 is off: nothing is set, and the server's own setting (a role's or a
    # database's) stays in force. Otherwise 1000 to 3600000 (see ``_idle_in_transaction_limit``).
    # pack:stripe:start
    # Billing synchronization holds a worker transaction across its Stripe reads (one, and one more for each stored
    # subscription the listing lacks), each up to about 32 s (three attempts of 10 s): a limit below about 70 s can
    # end a synchronization while Stripe is slow. It rolls back, and the webhook or the job retries it.
    # pack:stripe:end
    database_idle_in_transaction_timeout_ms: int = 0

    # Jobs and the outbox (ADR-0003). Without CRON_SECRET the job endpoint is off.
    cron_secret: SecretStr | None = None
    # The least time between the starts of two runs of one job through the job endpoint (SEC-09); 0 turns it off.
    job_min_spacing_seconds: int = Field(default=60, ge=0, le=3_600)
    outbox_max_attempts: int = Field(default=10, ge=1, le=100)
    # Longer than any function may run (Vercel: 300 s by default, up to 800 s),
    # so a lease expires only once its worker is gone.
    outbox_lease_seconds: int = Field(default=900, ge=60, le=86_400)
    outbox_retention_days: int = Field(default=7, ge=1, le=365)

    @model_validator(mode="before")
    @classmethod
    def _empty_means_unset(cls, data: object) -> object:
        return _without_blank_values(data)

    @model_validator(mode="before")
    @classmethod
    def _app_env_from_platform(cls, data: object) -> object:
        # An unset APP_ENV on a Vercel deployment is the deployment's own environment, not `local`.
        if isinstance(data, dict) and not str(data.get("app_env") or "").strip():
            try:
                platform = VercelEnv(str(data.get("vercel_env") or "").strip())
            except ValueError:
                return data  # unset, or invalid: the field reports it
            data["app_env"] = _APP_ENV_FROM_PLATFORM[platform].value
        return data

    @field_validator("app_base_url")
    @classmethod
    def _origin_form(cls, value: str) -> str:
        return http_origin(value) or value

    @field_validator("database_idle_in_transaction_timeout_ms")
    @classmethod
    def _idle_in_transaction_limit(cls, value: int) -> int:
        # Off, or from a second to an hour. A shorter limit would end a transaction between two statements whenever
        # the network or a worker stalls briefly. The message names the variable (by its field) and holds no value.
        if value != 0 and not 1_000 <= value <= 3_600_000:
            raise ValueError("must be 0 (off) or 1000 to 3600000")
        return value


def platform_problems(app_env: AppEnv, vercel_env: VercelEnv | None, *, bundle: bool) -> list[str]:
    """ENV-01: the application environment may not contradict the platform's. Names and enum labels only.

    ``preview`` stays valid on a Vercel production deployment: a project's first deployment is a
    production one, and so is a staging project.
    """
    if app_env is AppEnv.PRODUCTION and vercel_env in (VercelEnv.PREVIEW, VercelEnv.DEVELOPMENT):
        return [f"APP_ENV=production is not allowed when VERCEL_ENV={vercel_env.value}"]
    if app_env in (AppEnv.LOCAL, AppEnv.TEST) and vercel_env in (VercelEnv.PRODUCTION, VercelEnv.PREVIEW):
        allowed = "preview or production" if vercel_env is VercelEnv.PRODUCTION else "preview"
        return [f"APP_ENV={app_env.value} is not allowed when VERCEL_ENV={vercel_env.value} (set {allowed})"]
    if bundle and app_env is AppEnv.LOCAL and vercel_env is None:
        return ["APP_ENV=local is not allowed in a deployed bundle (set preview or production)"]
    return []


def explicit_mode_problems(s: BaseSettings) -> list[str]:
    """ENV-03: a deployment names each integration mode; only local development and tests fall back to defaults."""
    app_env = getattr(s, "app_env", None)
    if app_env not in (AppEnv.PREVIEW, AppEnv.PRODUCTION):
        return []
    return [
        f"{name.upper()} is required when APP_ENV={app_env.value}"
        for name, field in type(s).model_fields.items()
        if field.annotation is Mode and name not in s.model_fields_set
    ]


def core_problems(s: CoreSettings) -> list[str]:
    problems: list[str] = []
    production = s.app_env is AppEnv.PRODUCTION
    if ENV_FILE is None and "app_env" not in s.model_fields_set:
        # A deployed bundle has no .env. Falling back to `local` there would
        # allow mock integrations and open diagnostics to every signed-in user.
        problems.append("APP_ENV is required outside a repository checkout (set preview or production)")
    problems += platform_problems(s.app_env, s.vercel_env, bundle=ENV_FILE is None)
    problems += explicit_mode_problems(s)
    if s.log_level.upper() not in logging.getLevelNamesMapping():  # as configure_logging passes it
        problems.append("LOG_LEVEL must be one of DEBUG, INFO, WARNING, ERROR, CRITICAL")
    if s.database_url is None:
        problems.append("DATABASE_URL is required")
    elif problem := database_url_problem("DATABASE_URL", secret(s.database_url)):
        problems.append(problem)
    if s.database_pool_max_size + s.database_worker_pool_max_size > POOLS_MAX_TOTAL:
        problems.append(f"DATABASE_POOL_MAX_SIZE + DATABASE_WORKER_POOL_MAX_SIZE must be at most {POOLS_MAX_TOTAL}")
    if s.app_env in (AppEnv.PREVIEW, AppEnv.PRODUCTION) and "app_base_url" not in s.model_fields_set:
        problems.append(f"APP_BASE_URL is required when APP_ENV={s.app_env.value}")
    elif http_origin(s.app_base_url) is None:
        problems.append("APP_BASE_URL must be an http(s) origin (scheme, host, optional port; no path or credentials)")
    elif production and not s.app_base_url.startswith("https://"):
        problems.append("APP_BASE_URL must use https in production")
    if s.cron_secret is not None:
        cron = secret(s.cron_secret)
        if cron != cron.strip():
            # HTTP trims the value of the Authorization header Vercel Cron sends, so a stored secret with a pasted
            # newline or space would never match, and every cron call would answer 401 with no error at startup.
            problems.append("CRON_SECRET must not start or end with whitespace")
        if len(cron.strip()) < 32:
            problems.append("CRON_SECRET must be at least 32 characters")
    return problems


class DatabaseSettings(BaseSettings):
    """Only what database maintenance commands need."""

    # No ``env_ignore_empty`` here, unlike the API's settings: an empty variable in the environment hides the line in
    # .env and then means "not set" (``_empty_means_unset``). ``MIGRATION_DATABASE_URL= pnpm db:migrate`` so goes to
    # DATABASE_URL, as ``pnpm test:supabase`` relies on for its own container; passed over, the empty value would
    # send the command to the database that .env names.
    model_config = SettingsConfigDict(
        env_file=DOTENV, env_file_encoding="utf-8", extra="ignore", hide_input_in_errors=True
    )

    database_url: SecretStr | None = None
    # The schema owner's connection, for migrations and local seed and reset. The running API never reads it.
    migration_database_url: SecretStr | None = None
    # No default: destructive commands need APP_ENV set explicitly (ENV-05).
    app_env: AppEnv | None = None

    @model_validator(mode="before")
    @classmethod
    def _empty_means_unset(cls, data: object) -> object:
        return _without_blank_values(data)


def _database_settings() -> DatabaseSettings:
    try:
        return DatabaseSettings()
    except ValidationError as exc:
        # The only field a value can fail: the URLs are checked for what they are by their loaders. Nothing wider is
        # caught: a .env that is not UTF-8 raises a ValueError too, and that is no fault of APP_ENV.
        names = ", ".join(environment.value for environment in AppEnv)
        raise ConfigError(f"Invalid configuration: APP_ENV must be one of {names}") from exc


def require_development_environment(operation: str) -> None:
    """ENV-05: development and test commands run only when APP_ENV is explicitly local or test.

    An unset APP_ENV does not count as local here: a shell that holds a remote
    DATABASE_URL, but no APP_ENV, must not pass.
    """
    app_env = _database_settings().app_env
    if app_env is None:
        raise ConfigError(
            f"Refusing to {operation}: APP_ENV is not set. Set APP_ENV=local (or test) in .env or the environment."
        )
    if app_env not in (AppEnv.LOCAL, AppEnv.TEST):
        raise ConfigError(f"Refusing to {operation}: APP_ENV={app_env.value}; this command needs local or test.")


def requires_restricted_login_role(app_env: AppEnv) -> bool:
    """Preview and production refuse a login role that could skip row-level security (DEC-008)."""
    return app_env in (AppEnv.PREVIEW, AppEnv.PRODUCTION)


def load_database_url() -> str:
    url = _database_settings().database_url
    if url is None or not url.get_secret_value().strip():
        raise ConfigError("Invalid configuration: DATABASE_URL is required")
    if problem := database_url_problem("DATABASE_URL", url.get_secret_value()):
        raise ConfigError(f"Invalid configuration: {problem}")
    return url.get_secret_value()


def load_migration_database_url() -> str:
    """The connection for migrate, seed, reset, and api-login: MIGRATION_DATABASE_URL, else DATABASE_URL."""
    url = _database_settings().migration_database_url
    if url is None or not url.get_secret_value().strip():
        return load_database_url()
    if problem := database_url_problem("MIGRATION_DATABASE_URL", url.get_secret_value()):
        raise ConfigError(f"Invalid configuration: {problem}")
    return url.get_secret_value()
