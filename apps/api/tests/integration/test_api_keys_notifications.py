"""The notice of a new key as its user finds it (KEY-12, NTF-01, NTF-02). It needs the notifications pack's table and
adapter beside the api-keys pack, so it goes when either does."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from tests.conftest import Harness, superuser_query
from tests.integration.test_api_keys import ACME, IN_ACME, ON, make_key, world

pytestmark = pytest.mark.db

API = "/api/v1/notifications"


@pytest.fixture(name="harness")
def harness_fixture(make_harness: Callable[..., Harness]) -> Harness:
    return make_harness(ON)


def found(harness: Harness, session: dict[str, str]) -> list[dict[str, Any]]:
    response = harness.client.get(API, headers=session)
    assert response.status_code == 200, response.text
    return response.json()["items"]


def test_the_owner_finds_the_notice_and_nobody_else_does(harness: Harness) -> None:
    alice, bob = world(harness)
    make_key(harness, bob, IN_ACME)
    assert [(n["kind"], n["title"], n["link"], n["org_id"]) for n in found(harness, bob)] == [
        ("api_keys.created", "An API key was made in your name", "/api-keys", ACME)
    ]
    assert found(harness, alice) == []  # the organization's administrator


def test_whoever_holds_the_session_cannot_turn_the_notice_off_before_making_a_key(harness: Harness) -> None:
    alice, _ = world(harness)
    kinds = harness.client.get(f"{API}/preferences", headers=alice).json()["items"]
    assert "api_keys.created" not in [kind["kind"] for kind in kinds]
    off = harness.client.put(f"{API}/preferences/api_keys.created", json={"enabled": False}, headers=alice)
    assert off.status_code == 404
    make_key(harness, alice)
    assert [n["kind"] for n in found(harness, alice)] == ["api_keys.created"]


def test_an_event_handled_twice_is_one_notification(harness: Harness) -> None:
    alice, _ = world(harness)
    make_key(harness, alice)
    superuser_query(
        harness.database_url,
        "UPDATE app.outbox SET status = 'pending', attempts = 0, processed_at = NULL"
        " WHERE event_type = 'api_keys.created'",
    )
    assert harness.container.kernel.outbox.drain().processed == 1
    assert len(found(harness, alice)) == 1
