"""Configuration validation and key/mode safety (ENV-02 to ENV-05)."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest

from app.kernel.infrastructure.config import ConfigError, database_url_problem
from app.kernel.infrastructure.db import REQUEST_THREADS
from app.modules.identity.settings import clerk_issuer_from_publishable_key
from app.settings import MIN_WAITER_PLACES
from tests.conftest import make_settings
from tests.unit.test_thread_budget import reserved

SECRET_MARKER = "sk_" + "live_SHOULDNEVERAPPEAR123"  # built at runtime to avoid tripping secret scanners


def pk(host: str, live: bool = False) -> str:
    return ("pk_live_" if live else "pk_test_") + base64.b64encode(f"{host}$".encode()).decode()


LOCAL_CLERK = {
    "app_env": "local",
    "clerk_publishable_key": pk("example-app.clerk.accounts.dev"),
    "clerk_secret_key": "sk_test_only_abcdefghijklmnop",
    "clerk_authorized_parties": "http://localhost:3000",
}


def test_issuer_derivation() -> None:
    assert clerk_issuer_from_publishable_key(pk("example-app.clerk.accounts.dev")) == (
        "https://example-app.clerk.accounts.dev"
    )
    assert clerk_issuer_from_publishable_key("pk_test_%%%") is None
    assert clerk_issuer_from_publishable_key("not-a-key") is None


def test_test_env_defaults_are_valid() -> None:
    settings = make_settings()
    assert settings.app_env.value == "test"


def test_local_env_requires_clerk() -> None:
    with pytest.raises(ConfigError, match="CLERK_SECRET_KEY is required"):
        make_settings(app_env="local")


def test_live_mode_rejected_outside_production() -> None:
    with pytest.raises(ConfigError, match="BILLING_MODE=live is only allowed"):
        make_settings(billing_mode="live")


def test_live_stripe_key_in_sandbox_mode_rejected_without_echoing_value() -> None:
    with pytest.raises(ConfigError) as excinfo:
        make_settings(billing_mode="sandbox", stripe_secret_key=SECRET_MARKER)
    message = str(excinfo.value)
    assert "STRIPE_SECRET_KEY does not match BILLING_MODE=sandbox" in message
    assert SECRET_MARKER not in message


def test_live_clerk_key_rejected_outside_production() -> None:
    with pytest.raises(ConfigError, match="live key"):
        make_settings(**{**LOCAL_CLERK, "clerk_secret_key": "sk_" + "live_abcdefghijklmnop"})


def test_production_rejects_mock_and_sandbox_modes() -> None:
    with pytest.raises(ConfigError) as excinfo:
        make_settings(app_env="production", app_base_url="https://app.example.com")
    message = str(excinfo.value)
    assert "BILLING_MODE=mock is not allowed" in message
    assert "LLM_MODE=mock is not allowed" in message  # pack:llm


def test_sandbox_billing_requires_prices_and_webhook_secret() -> None:
    with pytest.raises(ConfigError) as excinfo:
        make_settings(
            billing_mode="sandbox",
            stripe_secret_key="sk_test_only_abcdefghijklmnop",
            stripe_webhook_secret="",
            stripe_price_pro_monthly="",
        )
    message = str(excinfo.value)
    assert "STRIPE_WEBHOOK_SECRET" in message
    assert "STRIPE_PRICE_PRO_MONTHLY" in message


def test_authorized_parties_parsed_from_comma_list() -> None:
    settings = make_settings(**{**LOCAL_CLERK, "clerk_authorized_parties": "http://localhost:3000/, https://a.example"})
    assert settings.clerk_authorized_parties == ["http://localhost:3000", "https://a.example"]


def test_type_errors_do_not_echo_input() -> None:
    with pytest.raises(ConfigError) as excinfo:
        make_settings(database_pool_max_size=SECRET_MARKER)
    assert SECRET_MARKER not in str(excinfo.value)
    assert "DATABASE_POOL_MAX_SIZE" in str(excinfo.value)


def test_the_request_pool_stays_well_below_the_request_threads() -> None:
    """Admitted scoped requests (one per request connection) plus threads waiting for a connection
    must fit in the request threads, or connection holders could find no thread to finish on. The
    threads that bounded external work may hold count too: with the default bounds and a worker pool
    of 2, the largest request pool leaves the minimum of 8 for connection waiters."""
    largest = REQUEST_THREADS - MIN_WAITER_PLACES - reserved(2)
    settings = make_settings(database_pool_max_size=largest, database_worker_pool_max_size=2)
    assert settings.database_pool_max_size == largest
    for size in (largest + 1, 28, 31):
        with pytest.raises(ConfigError) as excinfo:
            make_settings(database_pool_max_size=size, database_worker_pool_max_size=2)
        assert "DATABASE_POOL_MAX_SIZE" in str(excinfo.value)


def test_the_worker_pool_is_capped_below_the_request_threads() -> None:
    """Billing synchronization holds a request thread in each of its DATABASE_WORKER_POOL_MAX_SIZE - 1
    slots, across Stripe calls, so the worker pool cannot be large enough to take every thread."""
    assert make_settings(database_worker_pool_max_size=10).database_worker_pool_max_size == 10
    with pytest.raises(ConfigError) as excinfo:
        make_settings(database_worker_pool_max_size=11)
    assert "DATABASE_WORKER_POOL_MAX_SIZE" in str(excinfo.value)


def test_both_pools_together_leave_request_threads_for_everything_else() -> None:
    """Billing synchronization holds a request thread in all but one worker connection, so a larger
    worker pool leaves room for a smaller request pool: with a worker pool of 10, the largest leaves 8."""
    defaults = make_settings()
    assert defaults.database_pool_max_size + defaults.database_worker_pool_max_size <= 30
    largest = REQUEST_THREADS - MIN_WAITER_PLACES - reserved(10)
    settings = make_settings(database_pool_max_size=largest, database_worker_pool_max_size=10)
    assert settings.database_pool_max_size == largest
    with pytest.raises(ConfigError, match="DATABASE_POOL_MAX_SIZE, DATABASE_WORKER_POOL_MAX_SIZE"):
        make_settings(database_pool_max_size=largest + 1, database_worker_pool_max_size=10)
    with pytest.raises(ConfigError) as excinfo:
        make_settings(database_pool_max_size=21, database_worker_pool_max_size=10)
    message = str(excinfo.value)
    assert "DATABASE_POOL_MAX_SIZE + DATABASE_WORKER_POOL_MAX_SIZE must be at most 30" in message
    with pytest.raises(ConfigError, match="DATABASE_POOL_MAX_SIZE \\+ DATABASE_WORKER_POOL_MAX_SIZE"):
        make_settings(database_pool_max_size=30)  # with the default worker pool of 3


def test_the_idle_in_transaction_limit_is_off_by_default() -> None:
    """Off sets nothing, so the server's own setting (a role's, a database's) stays in force."""
    assert make_settings().database_idle_in_transaction_timeout_ms == 0


@pytest.mark.parametrize("value", [0, 1_000, 120_000, 3_600_000])
def test_the_idle_in_transaction_limit_is_off_or_from_a_second_to_an_hour(value: int) -> None:
    settings = make_settings(database_idle_in_transaction_timeout_ms=value)
    assert settings.database_idle_in_transaction_timeout_ms == value


@pytest.mark.parametrize("value", [1, 999, -1, 3_600_001, 987_654_321])
def test_an_idle_in_transaction_limit_outside_those_bounds_is_refused_by_name(value: int) -> None:
    """The whole message is pinned: it names the variable and the bounds, and holds no value."""
    with pytest.raises(ConfigError) as excinfo:
        make_settings(database_idle_in_transaction_timeout_ms=value)
    assert str(excinfo.value) == (
        "Invalid configuration: DATABASE_IDLE_IN_TRANSACTION_TIMEOUT_MS: must be 0 (off) or 1000 to 3600000"
    )


def test_a_non_numeric_idle_in_transaction_limit_is_refused_by_name_without_its_value() -> None:
    with pytest.raises(ConfigError) as excinfo:
        make_settings(database_idle_in_transaction_timeout_ms=SECRET_MARKER)
    assert "DATABASE_IDLE_IN_TRANSACTION_TIMEOUT_MS" in str(excinfo.value)
    assert SECRET_MARKER not in str(excinfo.value)


def test_the_idle_in_transaction_limit_is_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_IDLE_IN_TRANSACTION_TIMEOUT_MS", "90000")
    assert make_settings().database_idle_in_transaction_timeout_ms == 90_000
    monkeypatch.setenv("DATABASE_IDLE_IN_TRANSACTION_TIMEOUT_MS", "500")
    with pytest.raises(ConfigError, match="DATABASE_IDLE_IN_TRANSACTION_TIMEOUT_MS: must be 0 \\(off\\) or 1000 to"):
        make_settings()


# What a message says when it cannot tell which part of the URL is wrong: both likely causes, and no more.
URL_CONSTRAINTS = (
    "Percent-encode special characters in the password",
    "remove query parameters",
    "sslmode is accepted",
)
PERCENT_ESCAPE = ("it has a '%' that is not followed by two hex digits", "Encode a literal '%' as %25")
NOT_A_NUMBER = ("the port is not a number",)
NOT_UTF8 = ("a percent-escape in it decodes to bytes that are not UTF-8",)
AT_SIGN = ("the host or the database name contains an '@'",)


def unknown_parameter(key: str) -> tuple[str, ...]:
    return (f'PostgreSQL\'s client does not know the query parameter "{key}"',)


# Fake values only. Everything a message must keep out (the user, password, host, database name, and port, and the
# pieces a password splits into) contains "leak" or is "4821". The one thing a message may name is the key of a query
# parameter that other clients use and libpq does not know (FOREIGN_PARAMETERS), and those keys never contain "leak".
URL_FAULTS = [
    # A "%" that starts no escape, in the password and elsewhere: libpq's reason quotes the part it is in.
    pytest.param(
        "postgresql://LEAKU:pa%ssw0rdLEAKA@leakhost.invalid/leakdb", PERCENT_ESCAPE, id="percent-escape-in-the-password"
    ),
    pytest.param("postgresql://LEAKU:LEAKB%@leakhost.invalid/leakdb", PERCENT_ESCAPE, id="percent-at-the-end"),
    pytest.param("postgresql://LEAKU:LEAKC%2@leakhost.invalid/leakdb", PERCENT_ESCAPE, id="one-hex-digit"),
    pytest.param(
        "postgres://LEAKU:LEAKD@leakhost.invalid/leakdb?application_name=LEAKE%zz",
        PERCENT_ESCAPE,
        id="percent-escape-in-a-query-value",
    ),
    # A well-formed escape of a byte that is not UTF-8 (Latin-1's e-acute): libpq takes it, the driver cannot decode
    # it, and the decoder's own message quotes the byte and where it is in the password.
    pytest.param("postgresql://LEAKU:LEAK%E9SS@leakhost.invalid/leakdb", NOT_UTF8, id="escape-that-is-not-utf-8"),
    # A port that is not a number: a "/" or an "@" and ":" in the password cut the URL short, or the port is mistyped.
    pytest.param(
        "postgresql://LEAKU:LEAKD/LEAKE@leakhost.invalid:5432/leakdb", NOT_A_NUMBER, id="slash-in-the-password"
    ),
    pytest.param(
        "postgresql://LEAKU:LEAKF@LEAKG:LEAKH@leakhost.invalid:5432/leakdb",
        NOT_A_NUMBER,
        id="at-and-colon-in-the-password",
    ),
    pytest.param("postgresql://LEAKU:LEAKI@leakhost.invalid:LEAKPORT/leakdb", NOT_A_NUMBER, id="mistyped-port"),
    pytest.param(
        "postgresql://LEAKU:LEAKJ@leakhost.invalid/leakdb?port=LEAKPORT", NOT_A_NUMBER, id="port-in-the-query"
    ),
    pytest.param("host=leakhost.invalid port=LEAKPORT dbname=leakdb user=LEAKU", NOT_A_NUMBER, id="key-value-string"),
    # An "@" in the host or the database name: an unencoded "@" or "/" in the password ended the user information early.
    pytest.param("postgresql://LEAKU:LEAKF@LEAKG@leakhost.invalid/leakdb", AT_SIGN, id="at-sign-in-the-host"),
    pytest.param(
        "postgresql://LEAKU:4821/LEAKH@leakhost.invalid/leakdb", AT_SIGN, id="digits-then-slash-in-the-password"
    ),
    pytest.param("postgresql://LEAKU:/LEAKI@leakhost.invalid:5432/leakdb", AT_SIGN, id="slash-first-in-the-password"),
    pytest.param("postgresql://LEAKU:LEAKJ@leakhost.invalid/leakdb@LEAKK", AT_SIGN, id="at-sign-in-the-database-name"),
    # A query parameter libpq does not know: Supabase's connection dialog and Vercel's integration hand out these
    # suffixes. The key is named, and nothing else of the URL.
    pytest.param(
        "postgresql://LEAKU:LEAKL@leakhost.invalid:6543/leakdb?pgbouncer=true",
        unknown_parameter("pgbouncer"),
        id="pgbouncer",
    ),
    pytest.param(
        "postgresql://LEAKU:LEAKL@leakhost.invalid:6543/leakdb?pgbouncer=true&connection_limit=1",
        unknown_parameter("pgbouncer"),
        id="the-first-of-two-unknown-parameters",
    ),
    pytest.param(
        "postgresql://LEAKU:LEAKL@leakhost.invalid:6543/leakdb?supa=base-pooler.leakhost.invalid",
        unknown_parameter("supa"),
        id="supa",
    ),
    pytest.param(
        "postgresql://LEAKU:LEAKL@leakhost.invalid:6543/leakdb?sslmode=require&connection_limit=1",
        unknown_parameter("connection_limit"),
        id="after-a-known-parameter",
    ),
    pytest.param(
        "postgresql://LEAKU:LEAKN?leakp=1@leakhost.invalid:6543/leakdb?pgbouncer=true",
        unknown_parameter("pgbouncer"),
        id="query-characters-in-the-password-are-not-the-query",
    ),
    # No specific part can be named: spaces, a scheme typo, a NUL escape, an unclosed bracket, a key=value string
    # with an option libpq does not know, and a piece of the password where libpq finds a query parameter (the
    # password's "/" ended the user information, so "leakp" is a piece of the password, not a parameter).
    pytest.param("postgresql://LEAKU:LEAKB SECRET@leakhost.invalid/leakdb", URL_CONSTRAINTS, id="spaces"),
    pytest.param("postgresql//LEAKU:LEAKC@leakhost.invalid/leakdb", URL_CONSTRAINTS, id="scheme-typo"),
    pytest.param("postgresql://LEAKU:LEAKD%00@leakhost.invalid/leakdb", URL_CONSTRAINTS, id="nul-escape"),
    pytest.param("postgresql://LEAKU:LEAKE@[::1/leakdb", URL_CONSTRAINTS, id="unclosed-bracket"),
    pytest.param("host=leakhost.invalid user=LEAKU fake_option=LEAKF", URL_CONSTRAINTS, id="unknown-key-value-option"),
    pytest.param(
        "postgresql://LEAKU:LEAKN/LEAKO?leakp=1@leakhost.invalid:5432/leakdb",
        URL_CONSTRAINTS,
        id="password-as-parameter",
    ),
    pytest.param(
        "postgresql://LEAKU:4821/LEAKO?leakp=1@leakhost.invalid:5432/leakdb",
        URL_CONSTRAINTS,
        id="password-as-parameter-after-a-number",
    ),
    pytest.param(
        "postgresql://LEAKU:/LEAKO?leakp=1@leakhost.invalid:5432/leakdb",
        URL_CONSTRAINTS,
        id="password-as-parameter-after-nothing",
    ),
    # A parameter is named only if it is an identifier.
    pytest.param(
        "postgresql://LEAKU:LEAKG@leakhost.invalid/leakdb?leak-option=1", URL_CONSTRAINTS, id="parameter-with-a-hyphen"
    ),
    pytest.param(
        "postgresql://LEAKU:LEAKG@leakhost.invalid/leakdb?4leak=1",
        URL_CONSTRAINTS,
        id="parameter-that-starts-with-a-digit",
    ),
    # ... only if other clients use it: any other key libpq refuses can be a piece of a password ...
    pytest.param(
        "postgresql://LEAKU:LEAKL@leakhost.invalid:6543/leakdb?sslmode=require&leak_option=LEAKM",
        URL_CONSTRAINTS,
        id="parameter-no-other-client-uses",
    ),
    # ... never after a password given as a parameter, where an unencoded "&" starts what libpq reads as a key ...
    pytest.param(
        "postgresql://LEAKU@leakhost.invalid/leakdb?password=LEAKP&leakss=1",
        URL_CONSTRAINTS,
        id="ampersand-in-password",
    ),
    pytest.param(
        "postgresql://LEAKU@leakhost.invalid/leakdb?sslmode=require&password=LEAKAB&leakcdef=1",
        URL_CONSTRAINTS,
        id="ampersand-in-a-later-password",
    ),
    pytest.param(
        "postgresql://LEAKU@leakhost.invalid/leakdb?sslpassword=LEAKP&leakss=1",
        URL_CONSTRAINTS,
        id="ampersand-in-sslpassword",
    ),
    pytest.param(
        "postgresql://LEAKU@leakhost.invalid/leakdb?password=LEAKP&pgbouncer=true",
        URL_CONSTRAINTS,
        id="listed-parameter-after-a-password",
    ),
    # ... however its key is written: libpq decodes percent-escapes in a key as in a value ...
    pytest.param(
        "postgresql://LEAKU@leakhost.invalid/leakdb?%70assword=LEAKAB&schema=LEAKCD",
        URL_CONSTRAINTS,
        id="listed-parameter-after-a-password-with-an-encoded-key",
    ),
    pytest.param(
        "postgresql://LEAKU@leakhost.invalid/leakdb?ssl%70assword=LEAKP&pgbouncer=true",
        URL_CONSTRAINTS,
        id="listed-parameter-after-an-sslpassword-with-an-encoded-key",
    ),
    # ... nor after an "@" that follows the user information, which then ended early: the "@" is the password's, and
    # removing the parameter would not mend the URL ...
    pytest.param(
        "postgresql://LEAKU:LEAKPA@LEAKSS@leakhost.invalid/leakdb?pgbouncer=true",
        URL_CONSTRAINTS,
        id="listed-parameter-after-an-at-sign-in-the-password",
    ),
    # ... and never in a URL without user information, which can be one whose host was left out, so that the
    # password reads as the port and what follows its "?" as parameters.
    pytest.param("postgresql://LEAKU:LEAKSECRET?leakx=1", URL_CONSTRAINTS, id="password-as-port"),
    pytest.param("postgresql://LEAKU:LEAKSECRET?pgbouncer=true", URL_CONSTRAINTS, id="listed-parameter-without-a-user"),
]

# The query parameters other clients put in a connection string (Prisma's, the Supabase pooler's, JDBC's): the only
# keys a message names. Each one must be a key libpq refuses, or naming it would be dead code.
FOREIGN_PARAMETERS = [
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
]


def test_the_parameters_a_message_may_name_are_these_and_no_others() -> None:
    from app.kernel.infrastructure.config import _FOREIGN_PARAMETERS

    assert set(FOREIGN_PARAMETERS) == _FOREIGN_PARAMETERS


@pytest.mark.parametrize("key", FOREIGN_PARAMETERS)
def test_each_parameter_other_clients_use_is_named(key: str) -> None:
    assert database_url_problem("DATABASE_URL", f"postgresql://app:fake-pw@localhost:6543/app?{key}=1") == (
        "DATABASE_URL is not a valid PostgreSQL connection string: PostgreSQL's client does not know the query "
        f'parameter "{key}". Remove it, and any other parameter that is not a PostgreSQL connection option '
        "(sslmode is accepted)"
    )


def assert_names_the_fault_and_no_value(message: str, phrases: tuple[str, ...]) -> None:
    for phrase in phrases:
        assert phrase in message
    assert "leak" not in message.lower()
    assert "4821" not in message


@pytest.mark.parametrize(("url", "phrases"), URL_FAULTS)
def test_a_malformed_database_url_is_refused_at_startup_naming_the_part_and_no_value(
    url: str, phrases: tuple[str, ...]
) -> None:
    """ENV-03: the format is validated at startup, so libpq never logs a parse error quoting the password."""
    with pytest.raises(ConfigError) as excinfo:
        make_settings(database_url=url)
    message = str(excinfo.value)
    assert "DATABASE_URL is not a valid PostgreSQL connection string" in message
    assert_names_the_fault_and_no_value(message, phrases)


@pytest.mark.parametrize(
    ("url", "message"),
    [
        (
            "postgresql://app:fake-p%ss@localhost:5432/app",
            "DATABASE_URL is not a valid PostgreSQL connection string: it has a '%' that is not followed by two hex "
            "digits. Encode a literal '%' as %25, and percent-encode special characters in the password "
            "(':' as %3A, '/' as %2F, '@' as %40)",
        ),
        (
            "postgresql://app:fake-p/ss@localhost:5432/app",
            "DATABASE_URL is not a valid PostgreSQL connection string: the port is not a number. An unencoded "
            "':', '/' or '@' in the password can split the URL before the port, so percent-encode special "
            "characters in the password (':' as %3A, '/' as %2F, '@' as %40)",
        ),
        (
            "postgresql://app:fake-p@ss@localhost:5432/app",
            "DATABASE_URL is not a valid PostgreSQL connection string: the host or the database name contains an "
            "'@'. An unencoded '@' or '/' in the password can end the user information early, so percent-encode "
            "special characters in the password (':' as %3A, '/' as %2F, '@' as %40)",
        ),
        (
            "postgresql://app:fake-pw@localhost:5432/app?pgbouncer=true",
            "DATABASE_URL is not a valid PostgreSQL connection string: PostgreSQL's client does not know the query "
            'parameter "pgbouncer". Remove it, and any other parameter that is not a PostgreSQL connection '
            "option (sslmode is accepted)",
        ),
        (
            "postgresql://app:fake-p%E9ss@localhost:5432/app",
            "DATABASE_URL is not a valid PostgreSQL connection string: a percent-escape in it decodes to bytes that "
            "are not UTF-8. Percent-encode each character of the password from its UTF-8 bytes",
        ),
        (
            "postgresql://app:fake pw@localhost:5432/app",
            "DATABASE_URL is not a valid PostgreSQL connection string. Percent-encode special characters in the "
            "password, and remove query parameters PostgreSQL's client does not know, such as ?pgbouncer=true or "
            "connection_limit (sslmode is accepted)",
        ),
    ],
    ids=["percent-escape", "port", "at-sign", "query-parameter", "not-utf-8", "unclassified"],
)
def test_each_fault_of_a_database_url_has_its_own_message(url: str, message: str) -> None:
    assert database_url_problem("DATABASE_URL", url) == message


def test_the_name_of_the_variable_leads_the_message() -> None:
    problem = database_url_problem("MIGRATION_DATABASE_URL", "postgresql://app:fake-p/ss@localhost:5432/app")
    assert problem is not None
    assert problem.startswith("MIGRATION_DATABASE_URL is not a valid PostgreSQL connection string: the port")


@pytest.mark.parametrize(("url", "phrases"), URL_FAULTS)
def test_maintenance_commands_refuse_a_malformed_database_url_naming_the_part_and_no_value(
    url: str, phrases: tuple[str, ...], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from app import cli
    from app.kernel.infrastructure.config import DatabaseSettings

    monkeypatch.setitem(DatabaseSettings.model_config, "env_file", None)  # never the developer's .env
    monkeypatch.setenv("DATABASE_URL", url)
    assert cli.main(["migrate", "--allow-remote"]) == 1
    output = capsys.readouterr()
    assert "DATABASE_URL is not a valid PostgreSQL connection string" in output.err
    assert_names_the_fault_and_no_value(output.err, phrases)
    assert_names_the_fault_and_no_value(output.out, ())


def test_a_malformed_migration_database_url_is_named_as_such(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from app import cli
    from app.kernel.infrastructure.config import DatabaseSettings

    monkeypatch.setitem(DatabaseSettings.model_config, "env_file", None)
    monkeypatch.setenv("DATABASE_URL", "postgresql://app:fake-pw@localhost:5432/app")  # well formed
    monkeypatch.setenv("MIGRATION_DATABASE_URL", "postgresql://LEAKU:LEAKD/LEAKE@leakhost.invalid:5432/leakdb")
    assert cli.main(["migrate", "--allow-remote"]) == 1
    output = capsys.readouterr()
    assert "MIGRATION_DATABASE_URL is not a valid PostgreSQL connection string: the port is not a number" in output.err
    assert_names_the_fault_and_no_value(output.err, ())
    assert_names_the_fault_and_no_value(output.out, ())


@pytest.mark.parametrize("suffix", ["?pgbouncer=true", "?pgbouncer=true&connection_limit=1", "?supa=base-pooler.x"])
def test_a_driver_only_query_parameter_is_refused_with_a_message_that_names_the_query(suffix: str) -> None:
    """The suffixes Supabase's connection dialog and Vercel's integration hand out: the message must not blame the password."""
    key = suffix.removeprefix("?").partition("=")[0]
    with pytest.raises(ConfigError) as excinfo:
        make_settings(database_url=f"postgresql://u:pw@db.example.com:6543/postgres{suffix}")
    message = str(excinfo.value)
    assert f'does not know the query parameter "{key}". Remove it' in message
    assert "password" not in message


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://postgres:postgres@127.0.0.1:5432/app",
        "postgres://u:pa%25ss%20word@db.example.com:6543/postgres?sslmode=require",
        "postgresql://user%40server:p%2Fw@db.example.com/app",  # an encoded "@" in the user, "/" in the password
        "postgresql://u:p@host-a:5432,host-b:5433/app",
        "postgresql://u:p@host-a,host-b/app",
        "postgresql://u:p@[::1]/app",
        "postgresql:///app?host=/var/run/postgresql",
        "host=localhost port=5432 dbname=app user=u",
        "postgresql://u:100%25@db.example.com/app",  # an encoded "%"
        "postgresql://u:pa?ss=1@db.example.com:6543/app?sslmode=require",  # "?" and "=" in the password are no query
        "postgresql://u:p:q@db.example.com/app",  # a ":" in the password
        "postgres://u:p@db.example.com/app?application_name=a%40b&connect_timeout=5",
        "postgres://u:p@db.example.com/app?application_name=a@b",  # an "@" in a query value is legal
        "postgresql://u:p@db.example.com/app?ssl=true",  # libpq's spelling of sslmode=require for JDBC URLs
        "postgresql://u:p@db.example.com/app?requiressl=1",
        "host=localhost user=u password=100% dbname=app",  # "%" starts no escape outside a URL
    ],
)
def test_well_formed_database_urls_are_accepted(url: str) -> None:
    assert database_url_problem("DATABASE_URL", url) is None
    assert make_settings(database_url=url).database_url is not None


@pytest.mark.parametrize("level", ["verbose", "10", "trace"])
def test_an_unknown_log_level_is_refused_by_name(level: str) -> None:
    """Otherwise logging would raise its own ValueError at import of index.py, without naming LOG_LEVEL."""
    with pytest.raises(ConfigError) as excinfo:
        make_settings(log_level=level)
    message = str(excinfo.value)
    assert "LOG_LEVEL must be one of DEBUG, INFO, WARNING, ERROR, CRITICAL" in message
    assert level not in message.lower().replace("log_level", "")


@pytest.mark.parametrize("level", ["DEBUG", "info", "Warning", "warn", "error", "CRITICAL"])
def test_standard_log_levels_are_accepted_in_any_case(level: str) -> None:
    import logging

    assert make_settings(log_level=level).log_level == level
    assert level.upper() in logging.getLevelNamesMapping()  # what configure_logging passes to logging


def test_empty_values_mean_unset() -> None:
    settings = make_settings(
        clerk_jwt_key="",
        clerk_webhook_signing_secret="  ",
        llm_api_key="",  # pack:llm
        sentry_dsn="",
    )
    assert settings.clerk_jwt_key is None
    assert settings.clerk_webhook_signing_secret is None
    assert settings.llm_api_key is None  # pack:llm
    assert settings.sentry_dsn is None


@pytest.mark.parametrize(
    ("field", "name", "alias", "value"),
    [
        ("sentry_release", "SENTRY_RELEASE", "VERCEL_GIT_COMMIT_SHA", "0123abcd"),
        ("posthog_project_api_key", "POSTHOG_PROJECT_API_KEY", "NEXT_PUBLIC_POSTHOG_KEY", "phc_test_only"),
        ("posthog_host", "POSTHOG_HOST", "NEXT_PUBLIC_POSTHOG_HOST", "https://eu.i.posthog.com"),
        ("clerk_publishable_key", "CLERK_PUBLISHABLE_KEY", "NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY", "pk_test_"),
    ],
)
def test_an_empty_variable_never_hides_its_alias(
    monkeypatch: pytest.MonkeyPatch, field: str, name: str, alias: str, value: str
) -> None:
    """Empty means unset in the process environment too: a setting read from either of two names
    takes the second when the first is present but empty."""
    monkeypatch.setenv(name, "")
    monkeypatch.setenv(alias, value)
    assert getattr(make_settings(), field) == value


def test_env_example_ships_a_pair_that_means_clerk_is_not_configured(tmp_path: Path) -> None:
    """A fresh copy of .env.example is valid, so the app starts without accounts, and says Clerk is not configured."""
    from app.kernel.infrastructure.config import REPO_ROOT
    from app.modules.identity.module import clerk_not_configured, describe
    from app.settings import load_settings

    settings = load_settings(_env_file=REPO_ROOT / ".env.example")
    assert clerk_not_configured(settings)
    assert describe(settings).mode.value == "mock"


def test_the_older_env_example_placeholders_fail_clearly(tmp_path: Path) -> None:
    """The earlier pair (pk_test_replace_me) is malformed: a copy made from an older .env.example fails with names."""
    from app.kernel.infrastructure.config import REPO_ROOT
    from app.settings import load_settings

    older = tmp_path / "env"
    older.write_text(
        "NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY=pk_test_replace_me\nCLERK_SECRET_KEY=sk_test_replace_me\n"
        + "\n".join(
            line
            for line in (REPO_ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
            if not line.startswith(("NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY=", "CLERK_SECRET_KEY="))
        ),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError) as excinfo:
        load_settings(_env_file=older)
    message = str(excinfo.value)
    assert "NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY is still the .env.example placeholder" in message
    assert "CLERK_SECRET_KEY is malformed or still the .env.example placeholder" in message


def test_the_web_apps_verdict_on_the_clerk_keys_is_the_apis() -> None:
    """The same .env gets the same Clerk verdicts from both apps (env.server.test.ts has the mirror cases)."""
    for secret_key in ("sk_test_replace_me", "hello", "sk_test_", "sk_live_x y"):
        with pytest.raises(ConfigError) as excinfo:
            make_settings(**{**LOCAL_CLERK, "clerk_secret_key": secret_key})
        assert "CLERK_SECRET_KEY is malformed or still the .env.example placeholder" in str(excinfo.value)
        assert secret_key not in str(excinfo.value)
    for publishable in ("not-a-key", "pk_test_%%%"):
        with pytest.raises(ConfigError, match="NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY is malformed"):
            make_settings(**{**LOCAL_CLERK, "clerk_publishable_key": publishable})
    assert make_settings(**{**LOCAL_CLERK, "clerk_secret_key": "sk_test_abc123"}).clerk_secret_key is not None


def test_automated_tests_need_no_clerk_secret_key() -> None:
    assert make_settings(clerk_secret_key="hello").clerk_secret_key is not None


def test_the_cron_secret_must_be_at_least_32_characters() -> None:
    """The jobs route has no failed-attempt limit, so the secret's length is the control against guessing it."""
    with pytest.raises(ConfigError) as excinfo:
        make_settings(cron_secret="x" * 31)
    assert "CRON_SECRET must be at least 32 characters" in str(excinfo.value)
    assert "x" * 31 not in str(excinfo.value)
    assert make_settings(cron_secret="x" * 32).cron_secret is not None


@pytest.mark.parametrize("pasted", ["{}\n", " {}", "{}\t", "\n{}"])
def test_a_cron_secret_with_surrounding_whitespace_is_refused_at_startup(pasted: str) -> None:
    """HTTP trims the Authorization header Vercel Cron sends, so a stored secret that has a pasted newline or space
    never matches it: every cron call would answer 401, and nothing would say why."""
    value = pasted.format("x" * 40)
    with pytest.raises(ConfigError) as excinfo:
        make_settings(cron_secret=value)
    assert "CRON_SECRET must not start or end with whitespace" in str(excinfo.value)
    assert "must be at least 32 characters" not in str(excinfo.value)  # judged without the whitespace
    assert "x" * 40 not in str(excinfo.value)


def test_the_migrate_command_refuses_a_remote_database_unless_told(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """ENV-05: a shell that holds a production connection string must not migrate it by accident; the flag is the only
    difference between the refusal and the run."""
    from app import cli
    from app.kernel.infrastructure import migrations
    from app.kernel.infrastructure.config import DatabaseSettings

    url = "postgresql://owner:hunter2@db.example.com:5432/postgres"
    applied: list[str] = []
    monkeypatch.setitem(DatabaseSettings.model_config, "env_file", None)  # never the developer's .env
    monkeypatch.setenv("MIGRATION_DATABASE_URL", url)
    monkeypatch.setattr(migrations, "migrate", lambda target, *args, **kwargs: applied.append(target) or [])
    assert cli.main(["migrate"]) == 1
    output = capsys.readouterr()
    assert "not local" in output.err
    assert "hunter2" not in output.out + output.err
    assert applied == []
    assert cli.main(["migrate", "--allow-remote"]) == 0
    assert applied == [url]


@pytest.mark.parametrize(
    "dsn", ["not-a-dsn", "https://o1.ingest.sentry.io/2", "ftp://key@host/1", "https://key@host/abc"]
)
def test_a_malformed_sentry_dsn_is_refused_by_name_at_startup(dsn: str) -> None:
    """Otherwise sentry_sdk.init raises BadDsn from bootstrap, naming no variable (ENV-03)."""
    for mode in ("disabled", "sandbox"):
        with pytest.raises(ConfigError) as excinfo:
            make_settings(error_reporting_mode=mode, sentry_dsn=dsn)
        message = str(excinfo.value)
        assert "SENTRY_DSN must be a Sentry DSN" in message
        assert dsn not in message
        assert "Unsupported scheme" not in message
        assert "Missing public key" not in message


@pytest.mark.parametrize("host", ["not a url", "eu.i.posthog.com", "ftp://eu.i.posthog.com", "https://"])
def test_a_malformed_posthog_host_is_refused_by_name(host: str) -> None:
    with pytest.raises(ConfigError) as excinfo:
        make_settings(posthog_host=host)
    assert "NEXT_PUBLIC_POSTHOG_HOST (or POSTHOG_HOST) must be an absolute http(s) URL" in str(excinfo.value)
    assert make_settings(posthog_host="https://eu.i.posthog.com").posthog_host == "https://eu.i.posthog.com"


@pytest.mark.parametrize("prefix", ["phx", "phs", "pha", "phr"])
@pytest.mark.parametrize("mode", ["disabled", "sandbox"])
def test_a_secret_posthog_credential_never_reaches_the_browser_bundle(prefix: str, mode: str) -> None:
    """NEXT_PUBLIC_POSTHOG_KEY is inlined into every browser bundle, whatever ANALYTICS_MODE says."""
    key = f"{prefix}_{SECRET_MARKER}"
    with pytest.raises(ConfigError) as excinfo:
        make_settings(analytics_mode=mode, posthog_project_api_key=key)
    message = str(excinfo.value)
    assert "holds a secret PostHog credential" in message
    assert key not in message
    assert SECRET_MARKER not in message


@pytest.mark.parametrize("key", ["pk_live_x", "sk_test_x", "phc", "phc_ x", "token"])
def test_a_posthog_key_must_be_a_project_token(key: str) -> None:
    with pytest.raises(ConfigError, match="must be a PostHog project token"):
        make_settings(posthog_project_api_key=key)
    assert make_settings(posthog_project_api_key="phc_x").posthog_project_api_key == "phc_x"


def test_live_clerk_keys_rejected_in_tests_too() -> None:
    """ENV-02/ENV-04: the test environment relaxes what is required, never key/environment consistency."""
    with pytest.raises(ConfigError, match="live key"):
        make_settings(clerk_secret_key="sk_" + "live_abcdefghijklmnop")


def test_clerk_jwt_key_must_be_an_rsa_public_key() -> None:
    with pytest.raises(ConfigError, match="CLERK_JWT_KEY must be a PEM-encoded RSA public key") as excinfo:
        make_settings(clerk_jwt_key="not-a-pem-" + SECRET_MARKER)
    assert SECRET_MARKER not in str(excinfo.value)


def test_clerk_jwt_key_accepts_escaped_newlines() -> None:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    pem = (
        rsa.generate_private_key(public_exponent=65537, key_size=2048)
        .public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )
    for value in (pem, pem.strip().replace("\n", "\\n")):
        assert make_settings(clerk_jwt_key=value).clerk_jwt_key is not None
