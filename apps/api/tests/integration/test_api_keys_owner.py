"""Whether the provider still lets the owner of an API key sign in (KEY-05, T-40).

A ban, a lock or a Directory Sync deprovisioning ends a session with the provider's session, within about a minute. A key
has no session, so the API reads the owner's state from Clerk and keeps it no longer than the staleness bound of DEC-009
(``MEMBERSHIP_MAX_STALENESS_SECONDS``, 300 s at most); when nothing that fresh is stored and Clerk cannot be read, the
key is refused with 503. Evidence: mocked (Clerk, tokens, identity events), local (PostgreSQL).
"""

import threading
from collections.abc import Callable

import pytest

from app.modules.identity.adapters.clerk import ClerkWebhookVerifier
from tests.conftest import Harness
from tests.integration.test_api_keys import (
    ACME_PROJECTS,
    IN_ACME,
    ON,
    PERSONAL,
    PROJECTS,
    audit,
    get,
    make_key,
    refusal,
    unknown_token_refusal,
    world,
)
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


def test_a_locked_user_s_organization_key_is_refused(harness: Harness) -> None:
    _, bob = world(harness)
    token = make_key(harness, bob, IN_ACME)["key"]
    assert get(harness, ACME_PROJECTS, token).status_code == 200

    harness.directory.barred.add("user_bob")  # locked: the membership stays as it is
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


def test_the_key_s_limit_comes_before_the_read(make_harness: Make) -> None:
    harness = make_harness({**ON, "api_keys_requests_per_key_per_minute": 1, "membership_max_staleness_seconds": 0})
    alice, _ = world(harness)
    token = make_key(harness, alice)["key"]

    assert get(harness, PROJECTS, token).status_code == 200
    assert get(harness, PROJECTS, token).status_code == 429
    assert harness.directory.account_reads == 1


def test_a_user_updated_webhook_makes_the_next_request_read_again(make_harness: Make) -> None:
    harness = make_harness(ON, identity_webhook_verifier=ClerkWebhookVerifier(SVIX_SECRET))
    alice, _ = world(harness)
    token = make_key(harness, alice)["key"]
    assert get(harness, PROJECTS, token).status_code == 200

    harness.directory.barred.add("user_alice")
    assert clerk_send(harness, "user.updated", {"id": "user_alice"}).status_code == 200
    harness.clock.advance(seconds=1)  # time passes: only a read that starts after the report is kept
    assert refusal(get(harness, PROJECTS, token)) == unknown_token_refusal(harness)


def test_what_a_user_updated_webhook_says_is_not_believed(make_harness: Make) -> None:
    harness = make_harness(ON, identity_webhook_verifier=ClerkWebhookVerifier(SVIX_SECRET))
    alice, _ = world(harness)
    token = make_key(harness, alice)["key"]
    assert get(harness, PROJECTS, token).status_code == 200

    event = {"id": "user_alice", "banned": True, "locked": True}
    assert clerk_send(harness, "user.updated", event).status_code == 200
    harness.clock.advance(seconds=1)
    assert get(harness, PROJECTS, token).status_code == 200  # the directory was read again, and says the user may
    assert harness.directory.account_reads == 2


def test_a_webhook_during_a_read_discards_what_the_read_saw(
    make_harness: Make, monkeypatch: pytest.MonkeyPatch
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
    request.start()
    try:
        assert reading.wait(timeout=30)
        directory.barred.add("user_alice")
        harness.clock.advance(seconds=1)
        assert clerk_send(harness, "user.updated", {"id": "user_alice"}).status_code == 200
    finally:
        answer.set()
        request.join(timeout=30)
    monkeypatch.setattr(directory, "user_may_sign_in", real)
    assert answers == [(503, "DEPENDENCY_UNAVAILABLE")]
    harness.clock.advance(seconds=1)
    assert refusal(get(harness, PROJECTS, token)) == unknown_token_refusal(harness)


def test_only_a_read_that_starts_after_the_latest_report_is_trusted(make_harness: Make) -> None:
    """What was read at the time of a report, or before it, is no longer trusted; and a report never moves back, when an
    instance whose clock is behind handles a later delivery."""
    harness = make_harness(ON, identity_webhook_verifier=ClerkWebhookVerifier(SVIX_SECRET))
    alice, _ = world(harness)
    token = make_key(harness, alice)["key"]
    assert get(harness, PROJECTS, token).status_code == 200

    def report() -> None:
        assert clerk_send(harness, "user.updated", {"id": "user_alice"}).status_code == 200

    report()  # at the instant of the read above
    assert status(harness, PROJECTS, token) == (503, "DEPENDENCY_UNAVAILABLE")  # nor can a read made now be kept
    harness.clock.advance(seconds=10)
    assert get(harness, PROJECTS, token).status_code == 200

    report()
    harness.clock.advance(seconds=-5)
    report()  # handled by a clock that is behind: the report stays where it was
    harness.clock.advance(seconds=1)
    assert status(harness, PROJECTS, token) == (503, "DEPENDENCY_UNAVAILABLE")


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
