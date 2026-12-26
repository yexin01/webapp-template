"""What the audit log's readers find of a key (KEY-06, AUD-01, AUD-02). It needs the audit pack's routes beside the
api-keys pack, so it goes when either does. Evidence: mocked (tokens, the membership directory), local (PostgreSQL).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from tests.conftest import Harness
from tests.integration.test_api_keys import ACME, ACME_PROJECTS, IN_ACME, ON, PERSONAL, get, make_key, world

pytestmark = pytest.mark.db

LOG = "/api/v1/audit-log"
ACME_LOG = f"/api/v1/orgs/{ACME}/audit-log"


@pytest.fixture(name="harness")
def harness_fixture(make_harness: Callable[..., Harness]) -> Harness:
    return make_harness(ON)


def entries(harness: Harness, session: dict[str, str], path: str = ACME_LOG) -> list[tuple[Any, ...]]:
    """What the reader is shown of keys: who did what to which key, and how it ended. The newest first."""
    response = harness.client.get(path, params={"target_type": "api_key"}, headers=session)
    assert response.status_code == 200, response.text
    return [
        (item["action"], item["outcome"], item["target_id"], item["actor_user_id"], item["you"])
        for item in response.json()["items"]
    ]


def test_an_administrator_reads_what_became_of_a_member_s_key_and_nothing_of_the_key(harness: Harness) -> None:
    alice, bob = world(harness)
    key = make_key(harness, bob, IN_ACME, name="Payroll export")
    assert harness.client.delete(f"{IN_ACME}/{key['id']}", headers=bob).status_code == 204
    assert get(harness, ACME_PROJECTS, key["key"]).status_code == 401

    member = str(harness.context("user_bob").user_id)
    assert entries(harness, alice) == [
        # Whoever held the key: the entry can only name its owner.
        ("api_key:use_revoked", "denied", key["id"], member, False),
        ("api_key:revoke", "succeeded", key["id"], member, False),
        ("api_key:create", "succeeded", key["id"], member, False),
    ]
    shown = harness.client.get(ACME_LOG, headers=alice).text
    assert key["key"] not in shown
    assert "Payroll" not in shown
    assert f'"{key["hint"]}"' not in shown
    # The member reads their own list of keys, and not the organization's log.
    assert harness.client.get(ACME_LOG, headers=bob).status_code == 403


def test_the_end_that_an_operator_puts_to_a_key_names_nobody(harness: Harness) -> None:
    alice, bob = world(harness)
    personal, team = make_key(harness, bob), make_key(harness, bob, IN_ACME)
    assert harness.container.api_keys.service.revoke_all("user_bob") is not None

    member = str(harness.context("user_bob").user_id)
    assert entries(harness, alice) == [
        ("api_key:revoke", "succeeded", team["id"], None, False),
        ("api_key:create", "succeeded", team["id"], member, False),
    ]
    # An entry of no user and no organization is in nobody's log: the owner finds the key gone from their list alone.
    assert entries(harness, bob, LOG) == [("api_key:create", "succeeded", personal["id"], member, True)]
    assert harness.client.get(PERSONAL, headers=bob).json()["items"] == []
