"""``api-keys revoke``: how an operator takes every key from one user at once (docs/features/api-keys.md, "Stop a
user's keys at once"), for a user the identity provider has banned or whose account was taken over. Each run is as an
operator's, in a process of its own; the keys are then tried against the running application.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import Harness, superuser_query
from tests.integration.test_api_keys import IN_ACME, PERSONAL, READ, make, status, world

pytestmark = pytest.mark.db

API_DIR = Path(__file__).resolve().parents[2]

CURRENT = "/api/v1/api-keys/current"
AUDITED = (
    "SELECT a.actor_user_id, a.org_id, a.action, a.target_type, a.target_id, a.outcome, a.request_id "
    "FROM app.audit_log a WHERE a.action = 'api_key:revoke_all' ORDER BY a.id"
)
REMOTE = "postgresql://app:unused@db.example.invalid:5432/postgres"


def run(url: str, *arguments: str) -> subprocess.CompletedProcess[str]:
    """``python -m app.cli`` in a process of its own, configured by the environment given here alone."""
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1", "APP_ENV": "test", "DATABASE_URL": url}
    return subprocess.run(  # noqa: S603 - this interpreter, the CLI module, and the arguments a test passes
        [sys.executable, "-m", "app.cli", *arguments],
        cwd=API_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def answer(done: subprocess.CompletedProcess[str]) -> Any:
    """The command's answer: the last line of its output. The lines before it are its log."""
    return json.loads(done.stdout.splitlines()[-1])


def logged(done: subprocess.CompletedProcess[str], message: str) -> list[dict[str, Any]]:
    lines = [json.loads(line) for line in done.stdout.splitlines()[:-1] if line.startswith("{")]
    return [line for line in lines if line.get("msg") == message]


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_every_key_of_the_user_is_refused_from_the_next_request(harness: Harness) -> None:
    alice, bob = world(harness)
    mine = [bearer(make(harness, alice, READ, name=name)[0]) for name in ("ci", "nightly")]
    mine.append(bearer(make(harness, alice, READ, path=IN_ACME, name="acme")[0]))
    theirs = bearer(make(harness, bob, READ, path=IN_ACME, name="bob's")[0])
    assert [status(harness, "GET", CURRENT, key) for key in [*mine, theirs]] == [200] * 4
    [(user_id,)] = superuser_query(harness.database_url, "SELECT id FROM app.users WHERE clerk_user_id = 'user_alice'")

    done = run(harness.database_url, "api-keys", "revoke", "--user", "user_alice")

    assert done.returncode == 0, done.stderr
    assert answer(done) == {"revoked": 3}
    assert [status(harness, "GET", CURRENT, key) for key in [*mine, theirs]] == [401, 401, 401, 200]
    for secret in ("nightly", *(key["Authorization"].split()[1] for key in mine)):
        assert secret not in done.stdout + done.stderr
    [line] = logged(done, "api_keys_revoked_by_operator")
    assert (line["user_id"], line["revoked"]) == (str(user_id), 3)
    # One entry, with no actor: nobody of the application is signed in on the command line.
    assert superuser_query(harness.database_url, AUDITED) == [
        (None, None, "api_key:revoke_all", "user", str(user_id), "succeeded", None)
    ]


def test_a_user_without_keys_has_none_revoked(harness: Harness) -> None:
    alice, _ = world(harness)
    assert status(harness, "GET", PERSONAL, alice) == 200

    done = run(harness.database_url, "api-keys", "revoke", "--user", "user_alice")

    assert (done.returncode, answer(done)) == (0, {"revoked": 0}), done.stderr
    [line] = logged(done, "api_keys_revoked_by_operator")
    assert line["revoked"] == 0
    assert superuser_query(harness.database_url, AUDITED) == []  # nothing was changed


@pytest.mark.parametrize("external_id", ["user_nobody", "", "user_alice ", "u" * 300])
def test_a_user_the_application_does_not_know_is_said(harness: Harness, external_id: str) -> None:
    alice, _ = world(harness)
    token, _ = make(harness, alice, READ)

    done = run(harness.database_url, "api-keys", "revoke", "--user", external_id)

    assert done.returncode == 1
    assert "knows no user with this ID" in done.stderr
    assert "revoked" not in done.stdout
    assert status(harness, "GET", CURRENT, bearer(token)) == 200


def test_a_database_that_is_not_local_is_refused_without_the_flag() -> None:
    refused = run(REMOTE, "api-keys", "revoke", "--user", "user_alice")
    assert refused.returncode == 1
    assert "not local" in refused.stderr
    assert refused.stdout == ""
    allowed = run(REMOTE, "api-keys", "revoke", "--user", "user_alice", "--allow-remote")  # tries to connect
    assert allowed.returncode == 1
    assert "not local" not in allowed.stderr
    assert "Cannot connect to the database at db.example.invalid" in allowed.stderr
