"""Whether each shipped step is done (STEP-02, T-32), against PostgreSQL as the runtime role under forced row-level
security. A step is asked of its module's own list in the caller's context: it is done while a row of that context is
there, and open again when the row is gone. A row of another user, or of another organization of the same user, takes
no step.

A step another pack's module declares is tested by the lines inside that pack's markers, by the same rules."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest

from app.kernel.tenancy import Role
from app.modules.identity.domain import ExternalMembership
from tests.conftest import Harness

pytestmark = pytest.mark.db

ALICE, BOB = "user_alice", "user_bob"
ACME, GLOBEX = "org_acme", "org_globex"


def base(org: str | None) -> str:
    return "/api/v1" if org is None else f"/api/v1/orgs/{org}"


def created(harness: Harness, user: str, path: str, body: dict[str, Any] | None) -> dict[str, Any]:
    response = harness.client.post(path, json=body, headers=harness.login(user))
    assert response.status_code in (200, 201, 202), response.text
    return dict(response.json())


def deleted(harness: Harness, user: str, path: str) -> None:
    response = harness.client.delete(path, headers=harness.login(user))
    assert response.status_code == 204, response.text


def add_project(harness: Harness, user: str, org: str | None) -> str:
    return str(created(harness, user, f"{base(org)}/projects", {"name": "Plan"})["id"])


def remove_project(harness: Harness, org: str | None, project: str) -> None:
    # Deleting an organization's project is an admin's: Bob is Acme's admin.
    deleted(harness, ALICE if org is None else BOB, f"{base(org)}/projects/{project}")


# pack:files:start
def add_file(harness: Harness, user: str, org: str | None) -> str:
    # A declared upload is a file of the list already, before its bytes arrive.
    declared = {"name": "plan.txt", "media_type": "text/plain", "size_bytes": 12}
    return str(created(harness, user, f"{base(org)}/files", declared)["file"]["id"])


def remove_file(harness: Harness, org: str | None, file: str) -> None:
    deleted(harness, ALICE, f"{base(org)}/files/{file}")


# pack:files:end
# pack:rag:start
def add_document(harness: Harness, user: str, org: str | None) -> str:
    body = {"title": "Plan", "text": "The plan is to open at nine."}
    return str(created(harness, user, f"{base(org)}/rag/documents", body)["document"]["id"])


def remove_document(harness: Harness, org: str | None, document: str) -> None:
    deleted(harness, ALICE, f"{base(org)}/rag/documents/{document}")


# pack:rag:end
# pack:assistant:start
def add_conversation(harness: Harness, user: str, org: str | None) -> str:
    return str(created(harness, user, f"{base(org)}/assistant/conversations", None)["id"])


def remove_conversation(harness: Harness, org: str | None, conversation: str) -> None:
    deleted(harness, ALICE, f"{base(org)}/assistant/conversations/{conversation}")


# pack:assistant:end
@dataclass(frozen=True)
class Shipped:
    """A step, the module service whose list its check reads, and how a user makes and deletes a row of it (Alice
    deletes what she made). ``private`` says that a row is its user's alone, in an organization too."""

    key: str
    service: Callable[[Harness], Any]
    add: Callable[[Harness, str, str | None], str]
    remove: Callable[[Harness, str | None, str], None]
    private: bool = False


SHIPPED = [
    Shipped("projects.create", lambda h: h.container.projects.service, add_project, remove_project),
    # pack:files:start
    Shipped("files.upload", lambda h: h.container.files.service, add_file, remove_file),
    # pack:files:end
    # pack:rag:start
    Shipped("rag.add_document", lambda h: h.container.rag.service, add_document, remove_document),
    # pack:rag:end
    # pack:assistant:start
    Shipped(
        "assistant.ask",
        lambda h: h.container.assistant.conversations,
        add_conversation,
        remove_conversation,
        private=True,
    ),
    # pack:assistant:end
]
EACH = pytest.mark.parametrize("shipped", SHIPPED, ids=[shipped.key for shipped in SHIPPED])


@pytest.fixture
def people(make_harness: Callable[..., Harness]) -> Harness:
    """Alice belongs to Acme and to Globex, Bob to Acme only."""
    harness = make_harness()
    harness.directory.set(ALICE, [ExternalMembership(ACME, Role.MEMBER), ExternalMembership(GLOBEX, Role.ADMIN)])
    harness.directory.set(BOB, [ExternalMembership(ACME, Role.ADMIN)])
    return harness


def done(harness: Harness, key: str, user: str, org: str | None = None) -> bool:
    response = harness.client.get(f"{base(org)}/first-steps", headers=harness.login(user))
    assert response.status_code == 200, response.text
    [step] = [step for step in response.json()["steps"] if step["key"] == key]
    return bool(step["done"])


@EACH
def test_a_step_is_done_while_its_row_is_there_and_open_again_when_it_is_gone(
    people: Harness, shipped: Shipped
) -> None:
    for org in (None, ACME):
        assert not done(people, shipped.key, ALICE, org)

        row = shipped.add(people, ALICE, org)
        assert done(people, shipped.key, ALICE, org)

        shipped.remove(people, org, row)
        assert not done(people, shipped.key, ALICE, org)


@EACH
def test_a_personal_row_takes_the_step_in_its_owners_personal_context_alone(people: Harness, shipped: Shipped) -> None:
    shipped.add(people, ALICE, None)

    assert done(people, shipped.key, ALICE)
    assert not done(people, shipped.key, BOB)
    assert not done(people, shipped.key, ALICE, ACME)
    assert not done(people, shipped.key, ALICE, GLOBEX)


@EACH
def test_an_organizations_row_takes_the_step_in_that_organization_alone(people: Harness, shipped: Shipped) -> None:
    shipped.add(people, ALICE, ACME)

    assert done(people, shipped.key, ALICE, ACME)
    assert done(people, shipped.key, BOB, ACME) is not shipped.private
    assert not done(people, shipped.key, ALICE, GLOBEX)  # another organization of the same user
    assert not done(people, shipped.key, ALICE)
    assert not done(people, shipped.key, BOB)


@EACH
def test_a_row_of_an_organization_the_caller_is_not_in_takes_no_step(people: Harness, shipped: Shipped) -> None:
    shipped.add(people, ALICE, GLOBEX)  # Bob does not belong to Globex

    assert not done(people, shipped.key, BOB)
    assert not done(people, shipped.key, BOB, ACME)
    assert people.client.get(f"{base(GLOBEX)}/first-steps", headers=people.login(BOB)).status_code == 404


@EACH
def test_the_check_reads_one_row_of_the_modules_list_as_the_caller(
    people: Harness, monkeypatch: pytest.MonkeyPatch, shipped: Shipped
) -> None:
    service = type(shipped.service(people))
    listed = service.list
    asked: list[tuple[str | None, int, object]] = []

    def spy(self: Any, ctx: Any, limit: int, after: Any) -> Any:
        asked.append((ctx.external_org_id, limit, after))
        return listed(self, ctx, limit, after)

    monkeypatch.setattr(service, "list", spy)  # on the class: a service may be a frozen dataclass

    done(people, shipped.key, ALICE, ACME)

    assert asked == [(ACME, 1, None)]
