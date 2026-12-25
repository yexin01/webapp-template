"""The owner's connection URL, where the runtime login's URL goes, and which environments need the restricted
login role (DEC-008)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from app import bootstrap, cli
from app.kernel.infrastructure import migrations
from app.kernel.infrastructure.config import (
    AppEnv,
    ConfigError,
    DatabaseSettings,
    load_database_url,
    load_migration_database_url,
    require_development_environment,
    requires_restricted_login_role,
)
from tests.conftest import make_settings

REMOTE = "postgresql://postgres.abcdefgh:p%40ss@aws-0-eu-west-1.pooler.supabase.com:6543/postgres"


@pytest.fixture(autouse=True)
def _no_connection_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(DatabaseSettings.model_config, "env_file", None)  # never the developer's .env


# -- The owner's connection ---------------------------------------------------------


def test_the_owner_connection_is_the_migration_url_when_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://app_login:x@127.0.0.1:1/app")
    monkeypatch.setenv("MIGRATION_DATABASE_URL", "postgresql://owner:y@127.0.0.1:2/app")
    assert load_migration_database_url() == "postgresql://owner:y@127.0.0.1:2/app"


@pytest.mark.parametrize("value", [None, "", "   "])
def test_the_owner_connection_falls_back_to_database_url(monkeypatch: pytest.MonkeyPatch, value: str | None) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://owner:y@127.0.0.1:2/app")
    if value is None:
        monkeypatch.delenv("MIGRATION_DATABASE_URL", raising=False)
    else:
        monkeypatch.setenv("MIGRATION_DATABASE_URL", value)
    assert load_migration_database_url() == "postgresql://owner:y@127.0.0.1:2/app"


def test_an_invalid_migration_url_is_refused_without_echoing_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://owner:y@127.0.0.1:2/app")
    monkeypatch.setenv("MIGRATION_DATABASE_URL", "postgresql://owner:pass/word-secret@127.0.0.1:2/app")
    with pytest.raises(ConfigError, match="MIGRATION_DATABASE_URL is not a valid") as raised:
        load_migration_database_url()
    assert "word-secret" not in str(raised.value)


def test_nothing_set_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("MIGRATION_DATABASE_URL", raising=False)
    with pytest.raises(ConfigError, match="DATABASE_URL is required"):
        load_migration_database_url()


def test_the_running_api_never_reads_the_migration_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MIGRATION_DATABASE_URL", "postgresql://owner:y@127.0.0.1:2/app")
    settings = make_settings(database_url="postgresql://app_login:x@127.0.0.1:1/app")
    assert not hasattr(settings, "migration_database_url")


# -- Where the runtime URL goes -----------------------------------------------------


POOLER_RUNTIME_URL = "postgresql://app_login.abcdefgh:<password>@aws-0-eu-west-1.pooler.supabase.com:6543/postgres"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("postgresql://postgres:postgres@127.0.0.1:5432/app", "postgresql://app_login:<password>@127.0.0.1:5432/app"),
        # Supabase's pooler routes by "<role>.<project ref>", and the running API needs its transaction mode
        # (port 6543), whichever mode or port the owner connected with: the session mode (5432) pins a server
        # connection to every client and runs out of them under concurrency.
        (
            "postgresql://postgres.abcdefgh:p%40ss@aws-0-eu-west-1.pooler.supabase.com:5432/postgres",
            POOLER_RUNTIME_URL,
        ),
        (REMOTE, POOLER_RUNTIME_URL),
        (
            "postgresql://postgres.abcdefgh:p%40ss@aws-0-eu-west-1.pooler.supabase.com/postgres",
            POOLER_RUNTIME_URL,
        ),
        # Other servers keep the port they were given, or none.
        (
            "postgresql://postgres:x@db.abcdefgh.supabase.co:5432/postgres",
            "postgresql://app_login:<password>@db.abcdefgh.supabase.co:5432/postgres",
        ),
        (
            "postgresql://my.owner:x@db.example.com:6432/app",
            "postgresql://app_login:<password>@db.example.com:6432/app",
        ),
        # A dot in a plain server's role name says nothing about a project.
        ("postgresql://my.owner:x@db.example.com/app", "postgresql://app_login:<password>@db.example.com/app"),
        # An IPv6 address goes back between brackets, and a database name is encoded as a URL holds it.
        (
            "postgresql://owner:x@[2001:db8::7]:6432/app",
            "postgresql://app_login:<password>@[2001:db8::7]:6432/app",
        ),
        (
            "postgresql://owner:x@db.example.com/my%20db%3F",
            "postgresql://app_login:<password>@db.example.com/my%20db%3F",
        ),
        ("postgresql:///app?host=/var/run/postgresql", None),
        ("postgresql://u:p@a.example.com,b.example.com/app", None),
    ],
)
def test_the_runtime_url_template(url: str, expected: str | None) -> None:
    assert migrations.runtime_url_template(url) == expected


def test_the_template_never_carries_the_owners_password() -> None:
    template = migrations.runtime_url_template(REMOTE)
    assert template is not None
    assert "p%40ss" not in template
    assert "p@ss" not in template


@pytest.mark.parametrize(
    ("owner_url", "runtime_url", "names_the_pooler"),
    [
        (REMOTE.replace(":6543/", ":5432/"), POOLER_RUNTIME_URL, True),
        (
            "postgresql://owner:x@db.example.com:5432/app",
            "postgresql://app_login:<password>@db.example.com:5432/app",
            False,
        ),
    ],
    ids=["Supabase session pooler", "other server"],
)
def test_api_login_says_which_url_the_api_needs(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    owner_url: str,
    runtime_url: str,
    names_the_pooler: bool,
) -> None:
    """The owner runs it with the session pooler string; the line it prints must send the API to port 6543."""
    monkeypatch.setenv("MIGRATION_DATABASE_URL", owner_url)
    monkeypatch.setenv("API_DB_PASSWORD", "a-new-password-of-length")
    monkeypatch.setattr(migrations, "enable_api_login", lambda *args, **kwargs: None)  # there is no server here
    assert cli.main(["api-login", "--allow-remote"]) == 0
    hint = capsys.readouterr().err
    assert f"set DATABASE_URL to {runtime_url} " in hint
    assert ("Transaction pooler" in hint) is names_the_pooler
    assert "a-new-password" not in hint
    assert "p%40ss" not in hint


# -- Which environments need the restricted login ----------------------------------


@pytest.mark.parametrize(
    ("app_env", "restricted"),
    [(AppEnv.LOCAL, False), (AppEnv.TEST, False), (AppEnv.PREVIEW, True), (AppEnv.PRODUCTION, True)],
)
def test_preview_and_production_need_the_restricted_login(app_env: AppEnv, restricted: bool) -> None:
    assert requires_restricted_login_role(app_env) is restricted


@pytest.mark.parametrize(
    ("app_env", "enforced"),
    [(AppEnv.TEST, False), (AppEnv.LOCAL, False), (AppEnv.PREVIEW, True), (AppEnv.PRODUCTION, True)],
)
def test_the_composition_root_enforces_the_login_role_by_environment(app_env: AppEnv, enforced: bool) -> None:
    # Copied, not validated: preview and production need provider keys that have nothing to do with this.
    database: Any = bootstrap._database(make_settings().model_copy(update={"app_env": app_env}))
    try:
        assert database._enforce_login_role is enforced
    finally:
        database.close()


# -- What the maintenance commands read ------------------------------------------------


@pytest.mark.parametrize("blank", ["", "  "])
def test_an_empty_app_env_is_unset_for_maintenance_commands_too(blank: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """``APP_ENV=`` in .env or the shell means "not set", as it does for the running API."""
    monkeypatch.setenv("APP_ENV", blank)
    monkeypatch.setenv("DATABASE_URL", "postgresql://app:fake-pw@127.0.0.1:1/app")
    monkeypatch.setenv("MIGRATION_DATABASE_URL", blank)

    assert load_migration_database_url() == "postgresql://app:fake-pw@127.0.0.1:1/app"
    assert DatabaseSettings().app_env is None
    with pytest.raises(ConfigError, match="APP_ENV is not set"):
        require_development_environment("reset the database")


def test_an_empty_variable_hides_what_the_settings_file_says(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """What the shell says wins over .env, an empty value too. ``MIGRATION_DATABASE_URL= pnpm db:migrate`` goes to
    ``DATABASE_URL``, and ``pnpm test:supabase`` runs ``migrate`` and ``api-login`` so against its own container:
    were the empty value passed over, both would reach the database that the developer's .env names. An empty
    ``APP_ENV`` in the shell is no leave to reset a database either (ENV-05)."""
    env_file = tmp_path / ".env"
    env_file.write_text(
        "APP_ENV=local\n"
        "DATABASE_URL=postgresql://app_login:fake-pw@127.0.0.1:1/developer\n"
        "MIGRATION_DATABASE_URL=postgresql://owner:fake-pw@127.0.0.1:1/developer\n",
        encoding="utf-8",
    )
    monkeypatch.setitem(DatabaseSettings.model_config, "env_file", env_file)
    monkeypatch.setenv("DATABASE_URL", "postgresql://postgres:fake-pw@127.0.0.1:2/throwaway")
    monkeypatch.setenv("MIGRATION_DATABASE_URL", "")
    monkeypatch.setenv("APP_ENV", "")

    assert load_migration_database_url() == "postgresql://postgres:fake-pw@127.0.0.1:2/throwaway"
    with pytest.raises(ConfigError, match="APP_ENV is not set"):
        require_development_environment("reset the database")


def test_what_the_shell_leaves_out_is_read_from_the_settings_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "APP_ENV=local\nMIGRATION_DATABASE_URL=postgresql://owner:fake-pw@127.0.0.1:1/developer\nDATABASE_URL=\n",
        encoding="utf-8",
    )
    monkeypatch.setitem(DatabaseSettings.model_config, "env_file", env_file)
    for name in ("APP_ENV", "DATABASE_URL", "MIGRATION_DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)

    assert load_migration_database_url() == "postgresql://owner:fake-pw@127.0.0.1:1/developer"
    require_development_environment("reset the database")  # APP_ENV=local, from the file
    with pytest.raises(ConfigError, match="DATABASE_URL is required"):  # "KEY=" in the file is not set
        load_database_url()


@pytest.mark.parametrize("load", [load_database_url, load_migration_database_url])
def test_an_unknown_app_env_is_named_and_is_no_traceback(
    load: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("APP_ENV", "Production-4821")
    monkeypatch.setenv("DATABASE_URL", "postgresql://app:fake-pw@127.0.0.1:1/app")

    with pytest.raises(ConfigError) as excinfo:
        load()
    assert str(excinfo.value) == "Invalid configuration: APP_ENV must be one of local, test, preview, production"
    assert cli.main(["migrate"]) == 1
    output = capsys.readouterr()
    assert "Invalid configuration: APP_ENV must be" in output.err
    assert "4821" not in output.err + output.out


def test_a_settings_file_that_is_not_text_is_not_called_an_app_env_fault(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only a value APP_ENV cannot hold is an APP_ENV fault. A .env saved in another encoding keeps its own error,
    which names the byte: the sentence about APP_ENV would send its reader to a line that is right."""
    env_file = tmp_path / ".env"
    env_file.write_bytes(b"APP_ENV=local\nNOTE=caf\xe9\n")  # Latin-1, as an old editor saves it
    monkeypatch.setitem(DatabaseSettings.model_config, "env_file", env_file)
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://app:fake-pw@127.0.0.1:1/app")

    with pytest.raises(UnicodeDecodeError):
        load_database_url()
