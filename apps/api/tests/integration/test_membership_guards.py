"""The membership mirror's guards that no other test pins (TEN-03, TEN-07).

Each test below fails when one guard of the identity repository or service is removed: a statement that touches
only one user's or one organization's rows, the role update of a refresh, the user row lock that orders two refreshes,
the staleness bound, a failed read that must not read as "not a member", and a webhook that provisions the user it
names.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import psycopg
import pytest

from app.kernel.tenancy import Role, VerifiedIdentity
from app.modules.identity.adapters.clerk import ClerkWebhookVerifier
from app.modules.identity.adapters.repository import PgIdentityRepository
from app.modules.identity.domain import ExternalMembership
from tests.conftest import Harness, superuser_query
from tests.integration.test_identity import BlockingDirectory, _busy_read_slots, _resolve, _stale_member, _wait_until
from tests.integration.test_platform import SVIX_SECRET, clerk_send
from tests.lock_waits import wait_for_lock_wait

pytestmark = pytest.mark.db

MEMBERSHIPS = (
    "SELECT u.clerk_user_id, o.clerk_org_id, m.role FROM app.organization_memberships m "
    "JOIN app.users u ON u.id = m.user_id JOIN app.organizations o ON o.id = m.org_id ORDER BY 1, 2"
)
PER_USER = (
    "SELECT u.clerk_user_id, count(*) FROM app.organization_memberships m JOIN app.users u ON u.id = m.user_id "
    "GROUP BY 1 ORDER BY 1"
)
PER_ORG = (
    "SELECT o.clerk_org_id, count(*) FROM app.organization_memberships m JOIN app.organizations o ON o.id = m.org_id "
    "GROUP BY 1 ORDER BY 1"
)


def user_id(h: Harness, external_user_id: str) -> Any:
    return superuser_query(h.database_url, "SELECT id FROM app.users WHERE clerk_user_id = %s", (external_user_id,))[0][
        0
    ]


@pytest.fixture
def two_users(make_harness: Callable[..., Harness]) -> Harness:
    """user_a (admin of org_x, member of org_y) and user_b (member of both), all mirrored, with signed webhooks."""
    h: Harness = make_harness(identity_webhook_verifier=ClerkWebhookVerifier(SVIX_SECRET))
    h.directory.set("user_a", [ExternalMembership("org_x", Role.ADMIN), ExternalMembership("org_y", Role.MEMBER)])
    h.directory.set("user_b", [ExternalMembership("org_x", Role.MEMBER), ExternalMembership("org_y", Role.MEMBER)])
    for user in ("user_a", "user_b"):
        h.container.identity.resolver.organization(VerifiedIdentity(user), "org_x")
    assert superuser_query(h.database_url, PER_USER) == [("user_a", 2), ("user_b", 2)]
    return h


# -- Each statement touches one user's or one organization's rows (TEN-03) --------------------


def test_a_refresh_of_one_user_leaves_the_other_users_memberships(two_users: Harness) -> None:
    h = two_users
    h.directory.set("user_a", [])  # user_a left every organization in Clerk
    h.clock.advance(seconds=1)
    h.container.identity.resolver.refresh_memberships(user_id(h, "user_a"), "user_a")
    assert superuser_query(h.database_url, PER_USER) == [("user_b", 2)]


def test_organization_deleted_leaves_the_other_organizations(two_users: Harness) -> None:
    h = two_users
    assert clerk_send(h, "organization.deleted", {"id": "org_x", "deleted": True}).json()["status"] == "processed"
    assert superuser_query(h.database_url, PER_ORG) == [("org_y", 2)]


def test_user_deleted_leaves_the_other_users(two_users: Harness) -> None:
    h = two_users
    assert clerk_send(h, "user.deleted", {"id": "user_a", "deleted": True}).json()["status"] == "processed"
    assert superuser_query(h.database_url, PER_USER) == [("user_b", 2)]


def test_a_members_own_membership_is_read_by_user_even_where_row_level_security_does_not_filter(
    two_users: Harness,
) -> None:
    """app_api's policy filters by the request's user as well; app_worker's lets every row through, so only the
    statement's own filter keeps user_a's admin role from answering for user_b."""
    h = two_users
    with psycopg.connect(h.database_url) as conn:
        conn.execute("SET LOCAL ROLE app_worker")
        conn.execute("SELECT set_config('app.user_id', %s, true)", (str(user_id(h, "user_b")),))
        record = PgIdentityRepository(conn).get_my_membership("org_x")
    assert record is not None
    assert record.role is Role.MEMBER


def test_organization_deleted_removes_its_membership_rows(two_users: Harness) -> None:
    """The tombstone hides the organization; its rows go too, so no later read of them can grant anything."""
    h = two_users
    assert clerk_send(h, "organization.deleted", {"id": "org_x", "deleted": True}).json()["status"] == "processed"
    assert [row for row in superuser_query(h.database_url, MEMBERSHIPS) if row[1] == "org_x"] == []


@pytest.mark.parametrize("first", ["the refresh", "the deletion"])
def test_a_refresh_that_meets_the_organizations_deletion_leaves_no_membership_in_it(
    two_users: Harness, first: str
) -> None:
    """A read of the provider taken before the deletion still lists the organization. Whichever of the two writes
    first, the other one waits for it: a deletion that did not wait would not see the row a refresh had inserted and
    not yet committed, and that row would stay in a deleted organization."""
    h = two_users
    h.container.identity.resolver.personal(VerifiedIdentity("user_c"))
    uid = user_id(h, "user_c")
    listed, stamp = [ExternalMembership("org_x", Role.MEMBER)], h.clock.now() + timedelta(seconds=1)
    transactions = h.container.identity.resolver._tx
    done = threading.Event()

    def other() -> None:
        with transactions.as_system() as t:
            if first == "the refresh":
                t.repo.mark_org_deleted("org_x")
            else:
                t.repo.replace_user_memberships(uid, listed, stamp)
        done.set()

    with psycopg.connect(h.database_url) as open_transaction:
        repo = PgIdentityRepository(open_transaction)
        if first == "the refresh":
            assert repo.replace_user_memberships(uid, listed, stamp)
        else:
            repo.mark_org_deleted("org_x")
        thread = threading.Thread(target=other)
        thread.start()
        wait_for_lock_wait(h.database_url, or_until=done)  # until the other one waits, or has finished
        open_transaction.commit()
        thread.join(15)
    assert done.is_set()
    assert [row for row in superuser_query(h.database_url, MEMBERSHIPS) if row[1] == "org_x"] == []


# -- Role changes and removals are applied within the bound (TEN-07) ---------------------------


def test_a_demotion_in_the_provider_reaches_the_mirror_and_the_next_request_after_the_bound(
    two_users: Harness,
) -> None:
    h = two_users
    h.directory.set("user_a", [ExternalMembership("org_x", Role.MEMBER), ExternalMembership("org_y", Role.MEMBER)])
    h.clock.advance(seconds=h.container.settings.membership_max_staleness_seconds + 1)
    ctx = h.container.identity.resolver.organization(VerifiedIdentity("user_a"), "org_x")
    assert ctx.role is Role.MEMBER
    assert ("user_a", "org_x", "member") in superuser_query(h.database_url, MEMBERSHIPS)


def test_a_row_exactly_at_the_bound_is_still_fresh(harness: Harness) -> None:
    h = harness
    dave = _stale_member(h, "user_dave")
    calls = h.directory.calls
    h.clock.advance(seconds=h.container.settings.membership_max_staleness_seconds)  # exactly the bound
    h.container.identity.resolver.organization(dave, "org_d")
    assert h.directory.calls == calls
    h.clock.advance(seconds=1)  # one second past it: read again
    h.container.identity.resolver.organization(dave, "org_d")
    assert h.directory.calls == calls + 1


def test_a_stalled_older_read_cannot_overwrite_a_newer_one(harness: Harness) -> None:
    """The user row lock orders two refreshes of one user. An older read, past its watermark check, stalls inside
    the apply (it waits for an organization row another transaction inserted and has not committed). A newer read,
    taken after a removal in Clerk, queues behind it and is applied last. Without the lock the newer read finishes
    first, and the older one re-adds the removed membership and moves the watermark back."""
    h = harness
    h.directory.set("user_x", [ExternalMembership("org_a", Role.MEMBER)])
    uid = h.container.identity.resolver.organization(VerifiedIdentity("user_x"), "org_a").user_id
    older_stamp, newer_stamp = h.clock.now() + timedelta(seconds=1), h.clock.now() + timedelta(seconds=2)
    transactions = h.container.identity.resolver._tx
    a, z = ExternalMembership("org_a", Role.MEMBER), ExternalMembership("org_z", Role.MEMBER)

    def apply(listed: list[ExternalMembership], stamp: Any) -> None:
        with transactions.as_system() as t:
            t.repo.replace_user_memberships(uid, listed, stamp)

    with psycopg.connect(h.database_url) as helper:
        helper.execute("INSERT INTO app.organizations (clerk_org_id) VALUES ('org_z')")  # not committed yet
        older = threading.Thread(target=apply, args=([a, z], older_stamp))
        older.start()
        wait_for_lock_wait(h.database_url)  # the older read waits for org_z
        newer = threading.Thread(target=apply, args=([a], newer_stamp))  # Clerk: the org_z membership was removed
        newer.start()
        newer.join(3)
        helper.commit()  # org_z exists now: the older read goes on
        older.join(15)
        newer.join(15)
    assert not older.is_alive()
    assert not newer.is_alive()
    assert [row[1] for row in superuser_query(h.database_url, MEMBERSHIPS) if row[0] == "user_x"] == ["org_a"]
    watermark = superuser_query(h.database_url, "SELECT memberships_verified_at FROM app.users WHERE id = %s", (uid,))
    assert watermark[0][0] == newer_stamp


def test_waiters_for_a_missing_active_organization_fail_closed(harness: Harness) -> None:
    """Requests that wait for one read of the provider share its outcome: when it fails, each answers 503, never
    the "not a member" of a read that succeeded."""
    h = harness
    carol = VerifiedIdentity("user_carol", active_org_id="org_c")
    h.directory.set("user_carol", [ExternalMembership("org_c", Role.MEMBER)])
    h.container.identity.resolver.personal(carol)  # provisioned, never read: the organization is not mirrored
    clerk_api = BlockingDirectory(h, fail=True)
    outcomes: list[str] = []
    threads = [threading.Thread(target=_resolve, args=(h, carol, "org_c", outcomes)) for _ in range(3)]
    try:
        for thread in threads:
            thread.start()
        assert _wait_until(lambda: _busy_read_slots(h) == 3)
    finally:
        clerk_api.finish.set()
        for thread in threads:
            thread.join(10)
    assert outcomes == ["DEPENDENCY_UNAVAILABLE"] * 3
    assert clerk_api.reads == 1


# -- A membership event provisions the user it names ------------------------------------------


def test_a_membership_event_provisions_the_user_it_names(make_harness: Callable[..., Harness]) -> None:
    """The mirror is ready before the user's first request."""
    h: Harness = make_harness(identity_webhook_verifier=ClerkWebhookVerifier(SVIX_SECRET))
    h.directory.set("user_new", [ExternalMembership("org_n", Role.ADMIN)])
    event = {"public_user_data": {"user_id": "user_new"}, "organization": {"id": "org_n"}, "role": "org:admin"}
    assert clerk_send(h, "organizationMembership.created", event).json()["status"] == "processed"
    assert superuser_query(h.database_url, MEMBERSHIPS) == [("user_new", "org_n", "admin")]


# -- A webhook names Clerk identifiers only ----------------------------------------------------

# Longer than the column allows, a path within the Backend API's address, another kind of identifier, a NUL.
NOT_A_USER = ["user_" + "a" * 300, "../organizations", "org_abc", "user_a\x00b"]
NOT_AN_ORGANIZATION = ["org_" + "a" * 300, "../organizations", "user_abc", "org_a\x00b"]


@pytest.mark.parametrize("external_user_id", NOT_A_USER, ids=["too-long", "path", "other-kind", "nul"])
def test_a_membership_event_that_names_no_clerk_user_is_ignored(
    make_harness: Callable[..., Harness], external_user_id: str
) -> None:
    """A session token's subject has to be a user ID; an event's user does too, before it is stored or becomes part of
    an address of the Backend API. One that is not is set aside (200, so the sender does not retry it for ever)."""
    h: Harness = make_harness(identity_webhook_verifier=ClerkWebhookVerifier(SVIX_SECRET))
    event = {"public_user_data": {"user_id": external_user_id}, "organization": {"id": "org_n"}}
    response = clerk_send(h, "organizationMembership.created", event)
    assert (response.status_code, response.json().get("status")) == (200, "ignored")
    assert superuser_query(h.database_url, "SELECT count(*) FROM app.users") == [(0,)]
    assert h.directory.calls == 0


@pytest.mark.parametrize("external_org_id", NOT_AN_ORGANIZATION, ids=["too-long", "path", "other-kind", "nul"])
def test_an_organization_deletion_that_names_no_clerk_organization_is_ignored(
    make_harness: Callable[..., Harness], external_org_id: str
) -> None:
    h: Harness = make_harness(identity_webhook_verifier=ClerkWebhookVerifier(SVIX_SECRET))
    response = clerk_send(h, "organization.deleted", {"id": external_org_id, "deleted": True})
    assert (response.status_code, response.json().get("status")) == (200, "ignored")
    assert superuser_query(h.database_url, "SELECT count(*) FROM app.organizations") == [(0,)]
