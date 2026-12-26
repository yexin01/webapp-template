"""The operator's command, ``python -m app.cli api-keys revoke --user <user>`` (KEY-06, ADM-01, ENV-05): every key of
one user, in every context, ends at once, and each end is in the audit log. It works while keys are off, and refuses a
database that is not local without ``--allow-remote``. Evidence: local (PostgreSQL).
"""

import json
from collections.abc import Callable

import pytest

from app import bootstrap, cli
from app.kernel.infrastructure.config import DatabaseSettings
from tests.conftest import Harness, make_settings, superuser_query
from tests.integration.test_api_keys import (
    ACME_PROJECTS,
    IN_ACME,
    ON,
    PERSONAL,
    PROJECTS,
    get,
    make_key,
    refusal,
    unknown_token_refusal,
    world,
)

pytestmark = pytest.mark.db

REMOTE = "postgresql://owner:hunter2@db.example.com:5432/postgres"
Make = Callable[..., Harness]


@pytest.fixture
def harness(make_harness: Make, monkeypatch: pytest.MonkeyPatch) -> Harness:
    """Keys made through the API, and the command's environment: the same database, with keys off."""
    harness = make_harness(ON)
    monkeypatch.setitem(DatabaseSettings.model_config, "env_file", None)  # never a .env on this machine
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("DATABASE_URL", harness.database_url)
    monkeypatch.setattr(
        bootstrap, "bootstrap", lambda: bootstrap.build_container(make_settings(database_url=harness.database_url))
    )
    return harness


def command(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    status = cli.main(["api-keys", *argv])
    out, err = capsys.readouterr()
    return status, out, err


def ended(harness: Harness) -> list[tuple[str, str | None, str | None, str]]:
    """The audit entries of revocations: the target, the organization, the actor and the outcome."""
    return superuser_query(
        harness.database_url,
        "SELECT target_id, org_id::text, actor_user_id::text, outcome FROM app.audit_log "
        "WHERE action = 'api_key:revoke' ORDER BY target_id",
    )


@pytest.mark.parametrize("by", ["clerk", "id"])
def test_every_key_of_the_user_ends_and_no_one_elses(
    harness: Harness, capsys: pytest.CaptureFixture[str], by: str
) -> None:
    alice, bob = world(harness)
    personal, team = make_key(harness, bob), make_key(harness, bob, IN_ACME)
    others = make_key(harness, alice, IN_ACME)
    [(user_id,)] = superuser_query(
        harness.database_url, "SELECT id::text FROM app.users WHERE clerk_user_id = 'user_bob'"
    )
    [(acme,)] = superuser_query(
        harness.database_url, "SELECT id::text FROM app.organizations WHERE clerk_org_id = 'org_acme'"
    )

    status, out, err = command(capsys, "revoke", "--user", "user_bob" if by == "clerk" else user_id)

    assert (status, err) == (0, "")
    printed = json.loads(out)
    assert printed["user"] == user_id
    assert sorted(printed["revoked"]) == sorted([personal["id"], team["id"]])
    assert refusal(get(harness, PROJECTS, personal["key"])) == unknown_token_refusal(harness)
    assert get(harness, ACME_PROJECTS, team["key"]).status_code == 401
    assert get(harness, ACME_PROJECTS, others["key"]).status_code == 200
    # The command is the actor: no user is named.
    assert ended(harness) == sorted([(personal["id"], None, None, "succeeded"), (team["id"], acme, None, "succeeded")])
    status, out, _ = command(capsys, "revoke", "--user", user_id)
    assert (status, json.loads(out)["revoked"]) == (0, [])
    assert len(ended(harness)) == 2


@pytest.mark.parametrize("user", ["user_nobody", "00000000-0000-4000-8000-0000000000ff", "bob@example.com", "org_acme"])
def test_a_user_it_does_not_know_changes_nothing(
    harness: Harness, capsys: pytest.CaptureFixture[str], user: str
) -> None:
    _, bob = world(harness)
    token = make_key(harness, bob)["key"]
    before = superuser_query(harness.database_url, "SELECT count(*) FROM app.users")

    status, out, err = command(capsys, "revoke", "--user", user)

    assert (status, out) == (2, "")
    assert "No user" in err
    assert superuser_query(harness.database_url, "SELECT count(*) FROM app.users") == before
    assert get(harness, PROJECTS, token).status_code == 200
    assert ended(harness) == []


def test_a_database_that_is_not_local_is_refused_without_allow_remote(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setitem(DatabaseSettings.model_config, "env_file", None)
    monkeypatch.setenv("DATABASE_URL", REMOTE)
    monkeypatch.setattr(bootstrap, "bootstrap", lambda: pytest.fail("the command went on to connect"))

    status, out, err = command(capsys, "revoke", "--user", "user_bob")

    assert (status, out) == (1, "")
    assert "--allow-remote" in err
    assert "hunter2" not in err


def test_a_key_already_revoked_is_not_ended_again(harness: Harness, capsys: pytest.CaptureFixture[str]) -> None:
    _, bob = world(harness)
    gone, kept = make_key(harness, bob), make_key(harness, bob)
    assert harness.client.delete(f"{PERSONAL}/{gone['id']}", headers=bob).status_code == 204

    status, out, _ = command(capsys, "revoke", "--user", "user_bob")

    assert status == 0
    assert json.loads(out)["revoked"] == [kept["id"]]
    assert [entry[0] for entry in ended(harness)] == sorted([gone["id"], kept["id"]])  # one entry for each
