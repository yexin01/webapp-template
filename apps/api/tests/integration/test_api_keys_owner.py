"""Whether the provider still lets the owner of an API key sign in (KEY-05, T-40).

A ban or a Directory Sync deprovisioning revokes a user's sessions at Clerk. A key has no session, so the API reads the
owner's state from Clerk and keeps it no longer than the staleness bound of DEC-009
(``MEMBERSHIP_MAX_STALENESS_SECONDS``, 300 s at most); when nothing that fresh is stored and Clerk cannot be read, the
key is refused with 503. A lock ends no session, so it bars no key (``tests/unit/test_api_keys_account.py``). Evidence:
mocked (Clerk, tokens, identity events), local (PostgreSQL).
"""

import json
import threading
from collections import Counter
from collections.abc import Callable
from datetime import timedelta

import anyio
import httpx
import pytest

from app.kernel.tenancy import Role
from app.modules.identity.adapters.clerk import ClerkMembershipDirectory, ClerkWebhookVerifier
from app.modules.identity.domain import ExternalMembership
from tests.conftest import Harness, superuser_query
from tests.integration.test_api_keys import (
    ACME,
    ACME_PROJECTS,
    GLOBEX,
    IN_ACME,
    ON,
    PERSONAL,
    PROJECTS,
    audit,
    bearer,
    get,
    make_key,
    refusal,
    unknown_token_refusal,
    world,
)
from tests.integration.test_api_keys_bursts import client_of
from tests.integration.test_platform import SVIX_SECRET, clerk_send
from tests.waiting import wait_until

pytestmark = pytest.mark.db

BOUND = 300  # the default of MEMBERSHIP_MAX_STALENESS_SECONDS, and the most (DEC-009)
Make = Callable[..., Harness]


@pytest.fixture
def harness(make_harness: Make) -> Harness:
    return make_harness(ON)


def status(harness: Harness, path: str, token: str) -> tuple[int, str | None]:
    response = get(harness, path, token)
    return response.status_code, response.json().get("code")


def test_a_banned_user_s_personal_key_is_refused_within_the_bound(harness: Harness) -> None:
    alice, _ = world(harness)
    token = make_key(harness, alice)["key"]
    assert get(harness, PROJECTS, token).status_code == 200

    harness.directory.barred.add("user_alice")  # banned in Clerk; no webhook tells the API
    harness.clock.advance(seconds=BOUND)  # what the first request read is still fresh enough
    assert get(harness, PROJECTS, token).status_code == 200
    harness.clock.advance(seconds=1)
    assert refusal(get(harness, PROJECTS, token)) == unknown_token_refusal(harness)


def test_a_user_barred_before_the_key_is_first_used_is_refused_at_once(harness: Harness) -> None:
    alice, _ = world(harness)
    token = make_key(harness, alice)["key"]
    harness.directory.barred.add("user_alice")

    assert refusal(get(harness, PROJECTS, token)) == unknown_token_refusal(harness)


def test_a_barred_user_s_organization_key_is_refused(harness: Harness) -> None:
    _, bob = world(harness)
    token = make_key(harness, bob, IN_ACME)["key"]
    assert get(harness, ACME_PROJECTS, token).status_code == 200

    harness.directory.barred.add("user_bob")  # banned at Clerk: the membership stays as it is
    harness.clock.advance(seconds=BOUND + 1)
    assert refusal(get(harness, ACME_PROJECTS, token)) == unknown_token_refusal(harness)


def test_a_key_works_again_once_its_owner_may_sign_in_again(harness: Harness) -> None:
    alice, _ = world(harness)
    token = make_key(harness, alice)["key"]
    harness.directory.barred.add("user_alice")
    assert get(harness, PROJECTS, token).status_code == 401

    harness.directory.barred.clear()
    harness.clock.advance(seconds=BOUND + 1)
    assert get(harness, PROJECTS, token).status_code == 200


def test_clerk_unreachable_past_the_bound_refuses_a_key_with_503(harness: Harness) -> None:
    alice, bob = world(harness)
    used, never_used = make_key(harness, alice)["key"], make_key(harness, bob)["key"]
    assert get(harness, PROJECTS, used).status_code == 200

    harness.directory.available = False
    harness.clock.advance(seconds=BOUND)
    assert get(harness, PROJECTS, used).status_code == 200
    assert status(harness, PROJECTS, never_used) == (503, "DEPENDENCY_UNAVAILABLE")
    harness.clock.advance(seconds=1)
    assert status(harness, PROJECTS, used) == (503, "DEPENDENCY_UNAVAILABLE")

    harness.directory.available = True
    assert get(harness, PROJECTS, used).status_code == 200


def test_requests_share_one_read_until_it_is_stale(harness: Harness) -> None:
    alice, _ = world(harness)
    first, second = make_key(harness, alice)["key"], make_key(harness, alice)["key"]

    for token in (first, second, first):
        assert get(harness, PROJECTS, token).status_code == 200
    assert harness.directory.account_reads == 1
    harness.clock.advance(seconds=BOUND + 1)
    assert get(harness, PROJECTS, second).status_code == 200
    assert harness.directory.account_reads == 2


def test_concurrent_requests_of_one_user_share_one_read(harness: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    alice, _ = world(harness)
    token = make_key(harness, alice)["key"]
    release, reads = threading.Event(), []

    def slow(external_user_id: str) -> bool:
        reads.append(external_user_id)
        assert release.wait(timeout=30)
        return True

    monkeypatch.setattr(harness.directory, "user_may_sign_in", slow)
    slots = harness.container.identity.resolver._read_slots
    answers: list[int] = []
    requests = [
        threading.Thread(target=lambda: answers.append(get(harness, PROJECTS, token).status_code)) for _ in range(3)
    ]
    try:
        for request in requests:
            request.start()
        wait_until(lambda: slots.in_use == 3, "one request reads, and two wait for that read")
    finally:
        release.set()
        for request in requests:
            request.join(timeout=30)
    assert answers == [200, 200, 200]
    assert reads == ["user_alice"]


@pytest.mark.parametrize(
    ("size", "held_by_keys", "page"),
    [(16, 12, [200] * 3), (8, 5, [200] * 3), (4, 1, [200] * 3), (3, 1, [200, 200, 503])],
)
def test_keys_waiting_for_clerk_never_take_the_reads_kept_for_sessions(
    make_harness: Make, monkeypatch: pytest.MonkeyPatch, size: int, held_by_keys: int, page: list[int]
) -> None:
    """Clerk not answering for the owners of keys holds their requests, but of the provider reads in flight three stay
    free, or a quarter if that is more: a page of a signed-in user whose membership must be read, three requests at
    once, gets its answers. (Of the smallest bound, three, keys may have one.)"""
    harness = make_harness({**ON, "clerk_max_concurrent_reads": size})
    world(harness)
    keys = []
    for owner in range(size):  # each with a read of its own: together they ask for every slot
        harness.directory.set(f"user_owner{owner}", [])
        keys.append(make_key(harness, harness.login(f"user_owner{owner}"))["key"])
    harness.directory.set("user_carol", [ExternalMembership(ACME, Role.MEMBER)])
    carol = harness.login("user_carol")
    assert harness.client.get(ACME_PROJECTS, headers=carol).status_code == 200
    harness.clock.advance(seconds=BOUND + 1)  # carol's membership is older than the bound now
    release, together = threading.Event(), threading.Event()
    real = harness.directory.list_user_memberships

    def hung(external_user_id: str) -> bool:  # Clerk not answering GET /v1/users/{id}
        assert release.wait(timeout=30)
        return True

    def read(external_user_id: str) -> list[ExternalMembership]:  # answers once the page's requests have met
        assert together.wait(timeout=30)
        return real(external_user_id)

    monkeypatch.setattr(harness.directory, "user_may_sign_in", hung)
    monkeypatch.setattr(harness.directory, "list_user_memberships", read)
    slots = harness.container.identity.resolver._read_slots
    refused: list[int] = []
    answers: list[int] = []
    requests = [
        threading.Thread(target=lambda key=key: refused.append(get(harness, PROJECTS, key).status_code)) for key in keys
    ]
    of_the_page = [
        threading.Thread(target=lambda: answers.append(harness.client.get(ACME_PROJECTS, headers=carol).status_code))
        for _ in range(3)
    ]
    try:
        for request in requests:
            request.start()
        wait_until(lambda: slots.in_use + len(refused) == size, "each key request holds a slot or is refused")
        held, at_once = slots.in_use, list(refused)
        for request in of_the_page:
            request.start()
        wait_until(lambda: slots.in_use + len(answers) == held + 3, "each of the page holds a slot or is refused")
    finally:
        together.set()
        release.set()
        for request in requests + of_the_page:
            request.join(timeout=30)
    assert sorted(answers) == page
    assert (held, at_once) == (held_by_keys, [503] * (size - held_by_keys))


@pytest.mark.parametrize("mirror", ["stale", "without them"])
@pytest.mark.parametrize(("size", "held_by_keys"), [(8, 5), (3, 1)])
def test_reads_of_key_owners_memberships_leave_the_reads_kept_for_sessions_too(
    make_harness: Make, monkeypatch: pytest.MonkeyPatch, size: int, held_by_keys: int, mirror: str
) -> None:
    """The same for the other read that a key may need: of its owner's memberships, once those the API holds are older
    than the bound, or do not name the key's organization."""
    harness = make_harness({**ON, "clerk_max_concurrent_reads": size})
    world(harness)
    owners = [f"user_owner{n}" for n in range(size)]  # each with a read of its own: together they ask for every slot
    keys = []
    for owner in owners:
        harness.directory.set(owner, [ExternalMembership(ACME, Role.MEMBER)])
        keys.append(make_key(harness, harness.login(owner), IN_ACME)["key"])
        if mirror == "without them":
            harness.directory.set(owner, [])
    harness.clock.advance(seconds=BOUND + (mirror == "without them"))
    first = {get(harness, ACME_PROJECTS, key).status_code for key in keys}  # each owner's sign-in is read here
    assert first == {200 if mirror == "stale" else 401}
    harness.clock.advance(seconds=1 if mirror == "stale" else 31)  # past the bound, or a miss's cooldown
    harness.directory.set("user_carol", [ExternalMembership(ACME, Role.MEMBER)])
    carol = harness.login("user_carol")
    real, release = harness.directory.list_user_memberships, threading.Event()

    def hung(external_user_id: str) -> list[ExternalMembership]:  # Clerk not answering for the owners of the keys
        assert external_user_id not in owners or release.wait(timeout=30)
        return real(external_user_id)

    monkeypatch.setattr(harness.directory, "list_user_memberships", hung)
    slots = harness.container.identity.resolver._read_slots
    answers: list[int] = []
    requests = [
        threading.Thread(target=lambda key=key: answers.append(get(harness, ACME_PROJECTS, key).status_code))
        for key in keys
    ]
    try:
        for request in requests:
            request.start()
        wait_until(lambda: slots.in_use + len(answers) == size, "each key request holds a slot or is refused")
        held = slots.in_use
        session = harness.client.get(ACME_PROJECTS, headers=carol)  # carol's membership is not mirrored yet
    finally:
        release.set()
        for request in requests:
            request.join(timeout=30)
    assert session.status_code == 200
    assert held == held_by_keys
    assert Counter(answers) == {200 if mirror == "stale" else 401: held, 503: size - held}


def test_a_session_does_not_wait_behind_a_read_that_its_owner_s_keys_began(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Requests of one user share a read of their memberships, but no session shares one that a key began: Clerk not
    answering it, or its two places to wait taken by keys, is nothing to the owner's own session."""
    _, bob = world(harness)
    token = make_key(harness, bob, IN_ACME)["key"]
    harness.clock.advance(seconds=BOUND)
    assert get(harness, ACME_PROJECTS, token).status_code == 200  # whether Clerk bars bob is read here
    harness.clock.advance(seconds=1)  # his memberships are now older than the bound
    real, asked, release = harness.directory.list_user_memberships, [], threading.Event()

    def first_hangs(external_user_id: str) -> list[ExternalMembership]:
        asked.append(external_user_id)
        assert len(asked) > 1 or release.wait(timeout=30)
        return real(external_user_id)

    monkeypatch.setattr(harness.directory, "list_user_memberships", first_hangs)
    slots = harness.container.identity.resolver._read_slots
    answers: list[int] = []
    requests = [
        threading.Thread(target=lambda: answers.append(get(harness, ACME_PROJECTS, token).status_code))
        for _ in range(3)
    ]
    try:
        for request in requests:
            request.start()
        wait_until(lambda: slots.in_use == 3, "one request with the key reads, and two wait for that read")
        session = harness.client.get(ACME_PROJECTS, headers=bob)
    finally:
        release.set()
        for request in requests:
            request.join(timeout=30)
    assert session.status_code == 200
    assert answers == [200, 200, 200]
    assert asked == ["user_bob", "user_bob"]


def test_a_membership_read_that_fails_for_a_key_fails_for_no_session(make_harness: Make) -> None:
    """After a failure Clerk is not asked again for some seconds, so that an outage costs one timeout. One that a key
    met is waited out by keys alone: Clerk may be refusing what is asked about its owner, and not every request."""
    refused: set[str] = set()

    def clerk(request: httpx.Request) -> httpx.Response:
        _v1, _users, user_id, *memberships = request.url.path.strip("/").split("/")
        if not memberships:
            return httpx.Response(200, stream=httpx.ByteStream(json.dumps({"id": user_id, "banned": False}).encode()))
        if user_id in refused:
            return httpx.Response(429, json={"errors": [{"code": "too_many_requests"}]})
        return httpx.Response(200, json={"data": [{"role": "org:member", "organization": {"id": ACME}}]})

    harness = make_harness(
        ON,
        directory=ClerkMembershipDirectory(
            secret_key="sk_test_only_x", api_url="https://api.clerk.invalid", transport=httpx.MockTransport(clerk)
        ),
    )
    bob, carol = harness.login("user_bob"), harness.login("user_carol")
    key = make_key(harness, bob, IN_ACME)["key"]
    assert harness.client.get(ACME_PROJECTS, headers=carol).status_code == 200
    harness.clock.advance(seconds=BOUND)
    assert get(harness, ACME_PROJECTS, key).status_code == 200  # whether Clerk bars bob is read here
    harness.clock.advance(seconds=1)  # both memberships are older than the bound now
    refused.add("user_bob")
    assert status(harness, ACME_PROJECTS, key) == (503, "DEPENDENCY_UNAVAILABLE")

    assert harness.client.get(ACME_PROJECTS, headers=carol).status_code == 200


def test_an_owner_s_session_finds_a_new_organization_while_their_key_misses_another(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A program goes on with the key of an organization that its owner has left, and now and then a miss of its reads
    Clerk. The owner's session, in an organization they have just joined, reads Clerk for itself."""
    _, bob = world(harness)
    key = make_key(harness, bob, IN_ACME)["key"]
    harness.directory.set("user_bob", [])  # bob leaves Acme
    harness.clock.advance(seconds=BOUND + 1)
    assert get(harness, ACME_PROJECTS, key).status_code == 401
    harness.clock.advance(seconds=31)  # past a miss's cooldown
    real, asked, release = harness.directory.list_user_memberships, [], threading.Event()

    def first_hangs(external_user_id: str) -> list[ExternalMembership]:
        answer = real(external_user_id)
        asked.append(external_user_id)
        assert len(asked) > 1 or release.wait(timeout=30)
        return answer

    monkeypatch.setattr(harness.directory, "list_user_memberships", first_hangs)
    program = threading.Thread(target=lambda: get(harness, ACME_PROJECTS, key))
    try:
        program.start()
        wait_until(lambda: asked, "the key's miss reads Clerk")
        harness.directory.set("user_bob", [ExternalMembership(GLOBEX, Role.MEMBER)])
        session = harness.client.get(f"/api/v1/orgs/{GLOBEX}/projects", headers=bob)
    finally:
        release.set()
        program.join(timeout=30)
    assert session.status_code == 200
    assert asked == ["user_bob", "user_bob"]


def test_a_key_whose_owner_was_read_is_served_while_others_wait_for_clerk(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Clerk not answering for some owners holds the sign-ins of their keys, as many as may read it at once. There are
    more places than those (KEY-07), so a key whose owner was read within the bound does not wait behind them."""
    waiting = []
    for user, count in (("user_dan", 5), ("user_eve", 5), ("user_fay", 1)):
        harness.directory.set(user, [])
        waiting += [make_key(harness, harness.login(user))["key"]] * count
    harness.directory.set("user_carol", [])
    known = make_key(harness, harness.login("user_carol"))["key"]
    assert get(harness, PROJECTS, known).status_code == 200  # carol is read here, before Clerk stops answering
    release = threading.Event()

    def hung(external_user_id: str) -> bool:
        assert release.wait(timeout=30)
        return True

    monkeypatch.setattr(harness.directory, "user_may_sign_in", hung)
    slots = harness.container.identity.resolver._read_slots
    answered: list[int] = []

    async def together() -> int:
        async with client_of(harness) as client:

            async def ask(token: str) -> None:
                answered.append((await client.get(PROJECTS, headers=bearer(token))).status_code)

            with anyio.fail_after(60):  # only ends a broken test
                async with anyio.create_task_group() as requests:
                    for token in waiting:
                        requests.start_soon(ask, token)
                    while slots.in_use < 5:  # all that keys may hold of the eight: two with a key at once, and fay's
                        await anyio.sleep(0.01)
                    status = (await client.get(PROJECTS, headers=bearer(known))).status_code
                    release.set()
        return status

    try:
        assert anyio.run(together) == 200
    finally:
        release.set()
    assert answered == [200] * len(waiting)  # the others with the same keys waited for their turn, and none was refused


def test_the_key_s_limit_comes_before_the_read(make_harness: Make) -> None:
    harness = make_harness({**ON, "api_keys_requests_per_key_per_minute": 1, "membership_max_staleness_seconds": 0})
    alice, _ = world(harness)
    token = make_key(harness, alice)["key"]

    assert get(harness, PROJECTS, token).status_code == 200
    harness.clock.advance(seconds=1)  # what was read is stale now: a request that got so far would read again
    assert get(harness, PROJECTS, token).status_code == 429
    assert harness.directory.account_reads == 1


def test_a_user_updated_webhook_makes_the_next_request_read_again(make_harness: Make) -> None:
    harness = make_harness(ON, identity_webhook_verifier=ClerkWebhookVerifier(SVIX_SECRET))
    alice, _ = world(harness)
    token = make_key(harness, alice)["key"]
    assert get(harness, PROJECTS, token).status_code == 200

    harness.directory.barred.add("user_alice")
    assert clerk_send(harness, "user.updated", {"id": "user_alice"}).status_code == 200
    assert refusal(get(harness, PROJECTS, token)) == unknown_token_refusal(harness)


def test_what_a_user_updated_webhook_says_is_not_believed(make_harness: Make) -> None:
    harness = make_harness(ON, identity_webhook_verifier=ClerkWebhookVerifier(SVIX_SECRET))
    alice, _ = world(harness)
    token = make_key(harness, alice)["key"]
    assert get(harness, PROJECTS, token).status_code == 200

    event = {"id": "user_alice", "banned": True, "locked": True}
    assert clerk_send(harness, "user.updated", event).status_code == 200
    assert get(harness, PROJECTS, token).status_code == 200  # the directory was read again, and says the user may
    assert harness.directory.account_reads == 2


def test_while_keys_are_off_a_user_updated_is_ignored_as_before(make_harness: Make) -> None:
    harness = make_harness(identity_webhook_verifier=ClerkWebhookVerifier(SVIX_SECRET))  # keys off, the default
    alice, _ = world(harness)
    assert harness.client.get(PROJECTS, headers=alice).status_code == 200  # alice has a row from here on

    assert clerk_send(harness, "user.updated", {"id": "user_alice"}, msg_id="msg_off").status_code == 200

    assert superuser_query(
        harness.database_url, "SELECT status FROM app.identity_events WHERE event_id = 'msg_off'"
    ) == [("ignored",)]
    assert superuser_query(
        harness.database_url, "SELECT sign_in_generation FROM app.users WHERE clerk_user_id = 'user_alice'"
    ) == [(0,)]


def report_change(harness: Harness) -> None:
    assert clerk_send(harness, "user.updated", {"id": "user_alice"}).status_code == 200


# The two clocks are those of two instances: the one that reads Clerk and the one that handles the event. The test's one
# clock stands for each in turn, and the order of a report and a read is never taken from their stamps.
@pytest.mark.parametrize("handler_behind", [-1, 10], ids=["handled-later", "handlers-clock-behind"])
def test_a_webhook_during_a_read_discards_what_the_read_saw(
    make_harness: Make, monkeypatch: pytest.MonkeyPatch, handler_behind: int
) -> None:
    """A read under way when Clerk reports a change may have seen the user as before it: it is not kept, and the request
    that made it is refused with 503, not honoured on it."""
    harness = make_harness(ON, identity_webhook_verifier=ClerkWebhookVerifier(SVIX_SECRET))
    alice, _ = world(harness)
    token = make_key(harness, alice)["key"]
    reading, answer = threading.Event(), threading.Event()
    directory = harness.directory
    real = directory.user_may_sign_in

    def slow(external_user_id: str) -> bool:
        said = real(external_user_id)  # as Clerk had it before the ban
        reading.set()
        assert answer.wait(timeout=30)
        return said

    monkeypatch.setattr(directory, "user_may_sign_in", slow)
    answers: list[tuple[int, str | None]] = []
    request = threading.Thread(target=lambda: answers.append(status(harness, PROJECTS, token)))
    harness.clock.advance(seconds=10)
    request.start()
    try:
        assert reading.wait(timeout=30)
        directory.barred.add("user_alice")
        harness.clock.advance(seconds=-handler_behind)
        report_change(harness)
        harness.clock.advance(seconds=handler_behind)
    finally:
        answer.set()
        request.join(timeout=30)
    monkeypatch.setattr(directory, "user_may_sign_in", real)
    assert answers == [(503, "DEPENDENCY_UNAVAILABLE")]
    assert refusal(get(harness, PROJECTS, token)) == unknown_token_refusal(harness)


def test_a_webhook_discards_a_stored_answer_stamped_by_a_clock_ahead(make_harness: Make) -> None:
    """The instance that read Clerk may be ahead of the one that handles the event: the event discards the answer all
    the same."""
    harness = make_harness(ON, identity_webhook_verifier=ClerkWebhookVerifier(SVIX_SECRET))
    alice, _ = world(harness)
    token = make_key(harness, alice)["key"]
    harness.clock.advance(seconds=10)
    assert get(harness, PROJECTS, token).status_code == 200

    harness.directory.barred.add("user_alice")
    harness.clock.advance(seconds=-10)
    report_change(harness)
    assert refusal(get(harness, PROJECTS, token)) == unknown_token_refusal(harness)


def test_a_report_discards_a_read_of_the_same_instant_and_the_next_read_is_kept(make_harness: Make) -> None:
    harness = make_harness(ON, identity_webhook_verifier=ClerkWebhookVerifier(SVIX_SECRET))
    alice, _ = world(harness)
    token = make_key(harness, alice)["key"]
    assert get(harness, PROJECTS, token).status_code == 200

    report_change(harness)
    assert get(harness, PROJECTS, token).status_code == 200
    assert get(harness, PROJECTS, token).status_code == 200
    assert harness.directory.account_reads == 2


def stored_by_another_instance(harness: Harness, *, barred: bool, seconds_ahead: int) -> None:
    """What another instance's read, stamped by its own clock, has just kept for alice."""
    superuser_query(
        harness.database_url,
        "UPDATE app.users SET sign_in_barred = %s, sign_in_checked_at = %s WHERE clerk_user_id = 'user_alice'",
        (barred, harness.clock.now() + timedelta(seconds=seconds_ahead)),
    )


@pytest.mark.parametrize(
    ("this_read_allows", "other_barred", "other_ahead"),
    [(False, False, 10), (True, True, -1)],
    ids=["barred-over-a-later-stamped-allowed", "allowed-not-over-a-fresh-barred"],
)
def test_of_two_reads_the_barred_one_is_kept(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, this_read_allows: bool, other_barred: bool, other_ahead: int
) -> None:
    """Two instances read the user around a ban. Whichever of them writes last, and however their clocks stand, the
    answer that bars the user is the one kept, so the request is refused."""
    alice, _ = world(harness)
    token = make_key(harness, alice)["key"]

    def read(external_user_id: str) -> bool:
        stored_by_another_instance(harness, barred=other_barred, seconds_ahead=other_ahead)
        return this_read_allows

    monkeypatch.setattr(harness.directory, "user_may_sign_in", read)
    assert refusal(get(harness, PROJECTS, token)) == unknown_token_refusal(harness)


@pytest.mark.parametrize("barred", [True, False], ids=["barred", "outage"])
def test_a_revoked_key_of_an_owner_who_could_not_use_it_is_not_audited(harness: Harness, barred: bool) -> None:
    alice, _ = world(harness)
    made = make_key(harness, alice)
    assert harness.client.delete(f"{PERSONAL}/{made['id']}", headers=alice).status_code == 204
    if barred:
        harness.directory.barred.add("user_alice")
    else:
        harness.directory.available = False

    assert refusal(get(harness, PROJECTS, made["key"])) == unknown_token_refusal(harness)
    assert [entry for entry in audit(harness) if entry[0] == "api_key:use_revoked"] == []
