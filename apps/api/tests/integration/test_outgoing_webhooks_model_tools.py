"""What the assistant may read of outgoing webhooks (design R6, T-29): the host of an address and never the rest of
it, only for whoever may manage webhooks, and nothing is changed or sent by reading."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from app.kernel.authorization import is_allowed
from app.kernel.errors import ForbiddenError
from app.kernel.model_tools import ModelTool, model_tool_problems
from app.kernel.tenancy import Role
from app.modules.identity.domain import ExternalMembership
from app.modules.outgoing_webhooks.domain import MAX_ENDPOINTS, WEBHOOK_MANAGE
from app.modules.outgoing_webhooks.tools import WebhookEndpointArguments
from tests.conftest import Harness, superuser_query
from tests.model_tool_rules import assert_never_repeats_arguments, assert_result_is_kept_whole

pytestmark = pytest.mark.db

ACME = "org_acme"
# A webhook address often holds its receiver's password in the path or the query.
TOKEN = "s3cr3t-t0ken"
URL = f"https://hooks.example.com/services/{TOKEN}?key={TOKEN}"


def the_tool(harness: Harness) -> ModelTool:
    [tool] = [tool for tool in harness.container.model_tools() if tool.name == "list_webhook_endpoints"]
    return tool


def register(harness: Harness, user: str, url: str, org: str | None = None) -> None:
    path = "/api/v1/webhook-endpoints" if org is None else f"/api/v1/orgs/{org}/webhook-endpoints"
    body = {"url": url, "events": ["project.created"]}
    assert harness.client.post(path, json=body, headers=harness.login(user)).status_code == 201


def test_only_the_host_of_an_address_reaches_the_model(harness: Harness) -> None:
    register(harness, "user_alice", URL)
    register(harness, "user_bob", "https://not-alices.example.com/hooks")

    result = the_tool(harness).run(harness.context("user_alice"), WebhookEndpointArguments())

    assert result.model_dump() == {
        "deliveries_are_sent": False,  # the harness records them (OUTGOING_WEBHOOKS_MODE=mock)
        "endpoints": [
            {"host": "hooks.example.com", "events": ["project.created"], "enabled": True, "disabled_reason": None}
        ],
    }
    written = result.model_dump_json()
    assert TOKEN not in written
    assert "/services" not in written


@pytest.mark.parametrize(("mode", "sent"), [("sandbox", True), ("mock", False), ("disabled", False)])
def test_it_says_whether_deliveries_are_sent_at_all(
    make_harness: Callable[..., Harness], mode: str, sent: bool
) -> None:
    """An endpoint that is on receives nothing while the server sends nothing: the model is told so."""
    settings = {"outgoing_webhooks_mode": mode, "outgoing_webhooks_signing_key": "k" * 32}
    h = make_harness(settings_overrides=settings)

    result = the_tool(h).run(h.context("user_alice"), WebhookEndpointArguments())

    assert result.model_dump()["deliveries_are_sent"] is sent


def test_in_an_organization_it_is_for_administrators(harness: Harness) -> None:
    harness.directory.set("user_alice", [ExternalMembership(ACME, Role.ADMIN)])
    harness.directory.set("user_bob", [ExternalMembership(ACME, Role.MEMBER)])
    register(harness, "user_alice", "https://mine.example.com/hooks")
    register(harness, "user_alice", "https://ours.example.com/hooks", ACME)
    tool = the_tool(harness)
    admin, member = harness.context("user_alice", ACME), harness.context("user_bob", ACME)

    assert tool.requirement == WEBHOOK_MANAGE
    assert (is_allowed(admin, tool.requirement), is_allowed(member, tool.requirement)) == (True, False)
    listed = tool.run(admin, WebhookEndpointArguments()).model_dump()
    assert [endpoint["host"] for endpoint in listed["endpoints"]] == ["ours.example.com"]
    with pytest.raises(ForbiddenError):  # asked all the same, it refuses
        tool.run(member, WebhookEndpointArguments())


def test_it_only_reads_and_what_it_reads_is_declared_untrusted(harness: Harness) -> None:
    register(harness, "user_alice", URL)
    tool, alice = the_tool(harness), harness.context("user_alice")
    counted = (
        "SELECT (SELECT count(*) FROM app.audit_log), (SELECT count(*) FROM app.outbox), "
        "(SELECT count(*) FROM app.webhook_deliveries), (SELECT max(revision) FROM app.webhook_endpoints)"
    )
    before = superuser_query(harness.database_url, counted)

    tool.run(alice, WebhookEndpointArguments())

    assert superuser_query(harness.database_url, counted) == before
    # An address is written by whoever registered it: a host name can carry words meant for the model.
    assert tool.untrusted
    assert model_tool_problems([tool]) == []


def test_what_it_returns_repeats_no_argument(harness: Harness) -> None:
    """AST-05: what a result contains may be opened, so an argument never comes back. The tool takes none, and this
    holds for one it is given later."""
    register(harness, "user_alice", URL)

    assert_never_repeats_arguments(the_tool(harness), harness.context("user_alice"))


def test_what_it_returns_is_never_more_than_the_assistant_keeps(harness: Harness) -> None:
    """AST-04: as many endpoints as a workspace may have, with long host names and every event there is."""
    headers = harness.login("user_alice")
    offered = harness.client.get("/api/v1/webhook-endpoints", headers=headers).json()["events"]
    events = [event["name"] for event in offered]
    for number in range(MAX_ENDPOINTS):
        host = ".".join([f"{number}" + "h" * 60, "h" * 63, "h" * 63, "h" * 40, "example.com"])
        body = {"url": f"https://{host}/hooks", "events": events}
        assert harness.client.post("/api/v1/webhook-endpoints", json=body, headers=headers).status_code == 201

    assert_result_is_kept_whole(the_tool(harness), harness.context("user_alice"))
