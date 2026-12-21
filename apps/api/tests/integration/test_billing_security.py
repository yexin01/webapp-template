"""Negative security tests of billing through the HTTP API (spec §7.4: NT-10 and NT-12).

Moved from test_api_security.py, whose ``world`` fixture they share.
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.conftest import Harness
from tests.integration.test_api_security import ACME, world_fixture  # noqa: F401 - the world fixture

pytestmark = pytest.mark.db


def test_nt10_redirect_and_client_claims_never_grant_pro(harness: Harness, world: dict[str, Any]) -> None:
    r = harness.client.get("/api/v1/pro/insight?session_id=cs_forged&status=active", headers=world["carol"])
    assert r.status_code == 403
    assert r.json()["code"] == "ENTITLEMENT_REQUIRED"


def test_nt12_subscribers_pro_is_not_shared_with_org_members(harness: Harness, world: dict[str, Any]) -> None:
    """DEC-002 (b): Alice's Pro covers her own actions in Acme, never Bob's (full table: test_org_entitlements)."""
    from tests.integration.test_billing import make_pro

    make_pro(harness, "user_alice")
    assert harness.client.get(f"/api/v1/orgs/{ACME}/pro/insight", headers=world["alice"]).status_code == 200
    r = harness.client.get(f"/api/v1/orgs/{ACME}/pro/insight", headers=world["bob"])
    assert r.status_code == 403
    assert r.json()["code"] == "ENTITLEMENT_REQUIRED"
    assert harness.client.get(f"/api/v1/orgs/{ACME}/entitlement", headers=world["bob"]).json()["plan"] == "free"
