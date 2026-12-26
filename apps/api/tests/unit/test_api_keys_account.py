"""What is asked of Clerk for an API key (KEY-05): whether its owner is barred, ``GET /v1/users/{user_id}`` of the
Backend API, and the breaker that this read shares with the one of the owner's memberships.

From the Backend User object (https://clerk.com/docs/reference/backend/types/backend-user) and the Backend API's
specification (operation ``GetUser``, https://github.com/clerk/openapi-specs/blob/main/bapi/2026-11-18.yml), and the
pages of what bars a user, all read 2026-12-25: a ban revokes the user's sessions
(https://clerk.com/docs/reference/backend/user/ban-user), as a Directory Sync deprovisioning does
(``deprovisioned``), so either bars their keys. A lock only stops new sign-ins
(https://clerk.com/docs/reference/backend/user/lock-user says nothing of sessions), and anyone who knows a sign-in
identifier can cause one, so it bars no key. An unknown user is a 404 with Clerk's error document.

The adapter's own HTTP client is used, on an in-process mock transport: nothing leaves the machine.
"""

from __future__ import annotations

import gzip
import json
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest

from app.kernel.errors import DependencyUnavailableError
from app.modules.identity.adapters.clerk import ClerkMembershipDirectory
from app.modules.identity.ports import MembershipListTooLargeError
from tests.stub_server import stub_server

API = "https://api.clerk.invalid"
SECRET_KEY = "sk_test_only_x"
# What a request with a key may have to ask of Clerk.
READS_FOR_A_KEY = [ClerkMembershipDirectory.user_may_sign_in, ClerkMembershipDirectory.list_memberships_for_a_key]
Read = Callable[[ClerkMembershipDirectory, str], Any]
for_each_read = pytest.mark.parametrize("read", READS_FOR_A_KEY, ids=["the owner", "the owner's memberships"])


def unread(response: httpx.Response) -> httpx.Response:
    """A mock's answer as one off the wire: not read yet, so that it can be read as it was sent. One made with
    ``content`` or ``json`` is read already; one made with ``stream`` is left as it is."""
    if not response.is_stream_consumed:
        return response
    return httpx.Response(response.status_code, headers=response.headers, stream=httpx.ByteStream(response.content))


def directory(handler: Callable[[httpx.Request], httpx.Response]) -> ClerkMembershipDirectory:
    transport = httpx.MockTransport(lambda request: unread(handler(request)))
    return ClerkMembershipDirectory(secret_key=SECRET_KEY, api_url=API, clock=lambda: 1_000.0, transport=transport)


def user(user_id: str = "user_1", **flags: Any) -> dict[str, Any]:
    fields = {"object": "user", "id": user_id, "banned": False, "locked": False, "lockout_expires_in_seconds": None}
    return {**fields, **flags}


class Answer:
    """Answers every request with one response, and keeps the requests."""

    def __init__(self, response: httpx.Response) -> None:
        self.response = response
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.response


@pytest.mark.parametrize("flags", [{}, {"deprovisioned": False}], ids=["without", "with-deprovisioned"])
def test_a_user_who_is_not_restricted_may_sign_in(flags: dict[str, Any]) -> None:
    answer = Answer(httpx.Response(200, json=user(**flags)))

    assert directory(answer).user_may_sign_in("user_1") is True

    [request] = answer.requests
    assert (request.method, str(request.url)) == ("GET", f"{API}/v1/users/user_1")
    assert request.headers["authorization"] == f"Bearer {SECRET_KEY}"
    assert request.headers["accept-encoding"] == "identity"  # an answer is never unpacked


@pytest.mark.parametrize(
    "flags",
    [{"banned": True}, {"deprovisioned": True}, {"banned": True, "locked": True}],
    ids=["banned", "deprovisioned", "banned-and-locked"],
)
def test_a_banned_or_deprovisioned_user_may_not(flags: dict[str, Any]) -> None:
    assert directory(Answer(httpx.Response(200, json=user(**flags)))).user_may_sign_in("user_1") is False


@pytest.mark.parametrize(
    "answer",
    [user(locked=True, lockout_expires_in_seconds=3600), user(locked=None), {**user(), "locked": "later"}],
    ids=["locked", "lock-unknown", "lock-as-text"],
)
def test_a_lock_bars_no_key(answer: dict[str, Any]) -> None:
    """A lock is not read: it ends no session, and anyone who knows the sign-in identifier can cause one."""
    assert directory(Answer(httpx.Response(200, json=answer))).user_may_sign_in("user_1") is True


def test_a_user_clerk_no_longer_knows_may_not() -> None:
    gone = httpx.Response(404, json={"errors": [{"code": "resource_not_found", "message": "not found"}]})
    assert directory(Answer(gone)).user_may_sign_in("user_1") is False


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(404, text="not found"),  # a wrong address would answer every user with it
        httpx.Response(401, json={"errors": [{"code": "authentication_invalid"}]}),
        httpx.Response(403, json={"errors": [{"code": "forbidden"}]}),
        httpx.Response(429, json={"errors": [{"code": "too_many_requests"}]}),
        httpx.Response(500, text="oops"),
        httpx.Response(302, headers={"location": "https://elsewhere.invalid/v1/users/user_1"}),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json=[user()]),
        httpx.Response(200, json={k: v for k, v in user().items() if k != "banned"}),
        httpx.Response(200, json=user(banned="false")),
        httpx.Response(200, json=user(deprovisioned="yes")),
        httpx.Response(200, json=user("user_2")),  # an answer about somebody else
        httpx.Response(200, json=user(public_metadata={"big": "x" * (1024 * 1024)})),
        httpx.Response(
            200,
            headers={"content-encoding": "gzip"},
            stream=httpx.ByteStream(gzip.compress(json.dumps(user()).encode())),
        ),
    ],
    ids=[
        "404-not-from-clerk",
        "401",
        "403",
        "429",
        "500",
        "redirect",
        "not-json",
        "a-list",
        "no-banned",
        "banned-as-text",
        "deprovisioned-as-text",
        "another-user",
        "too-large",
        "compressed",
    ],
)
def test_an_answer_that_does_not_say_is_an_outage_never_a_yes(response: httpx.Response) -> None:
    with pytest.raises(DependencyUnavailableError):
        directory(Answer(response)).user_may_sign_in("user_1")


@for_each_read
def test_a_timeout_is_an_outage_and_the_reads_that_follow_fail_fast(read: Read) -> None:
    """A provider that is down costs one timeout, not one for each request with a key, whatever each has to ask."""
    calls: list[httpx.Request] = []

    def slow(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        raise httpx.ReadTimeout("timed out", request=request)

    clerk = directory(slow)
    for one in (read, *READS_FOR_A_KEY):
        with pytest.raises(DependencyUnavailableError):
            one(clerk, "user_1")
    assert len(calls) == 1


def test_an_answer_that_comes_slower_than_the_timeout_is_an_outage() -> None:
    """Each piece within the client's own timeout, all of them past it: the read of a key's owner, which holds one of
    the provider reads in flight, ends there."""
    now = [1_000.0]

    class Drip(httpx.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            body = json.dumps(user()).encode()
            for at in range(0, len(body), 8):
                now[0] += 1.0
                yield body[at : at + 8]

    clerk = ClerkMembershipDirectory(
        secret_key=SECRET_KEY,
        api_url=API,
        clock=lambda: now[0],
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, stream=Drip())),
    )
    with pytest.raises(DependencyUnavailableError):
        clerk.user_may_sign_in("user_1")


def test_the_read_of_a_key_s_owner_never_goes_through_the_environments_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    """``CLERK_API_URL`` may be ``http`` on this machine: through a proxy the secret key would leave it in clear."""
    with stub_server(lambda _request: (502, {})) as proxy, stub_server(lambda _request: (200, user())) as own:
        for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
            monkeypatch.setenv(name, proxy.url)
        for name in ("NO_PROXY", "no_proxy"):
            monkeypatch.delenv(name, raising=False)
        clerk = ClerkMembershipDirectory(secret_key=SECRET_KEY, api_url=own.url)
        try:
            assert clerk.user_may_sign_in("user_1") is True
        finally:
            clerk.close()
    assert (len(own.requests), proxy.requests) == (1, [])


@for_each_read
def test_a_session_s_read_that_failed_holds_back_the_reads_for_keys_too(read: Read) -> None:
    calls: list[httpx.Request] = []

    def down(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(500, text="oops")

    clerk = directory(down)
    with pytest.raises(DependencyUnavailableError):
        clerk.list_user_memberships("user_1")
    with pytest.raises(DependencyUnavailableError):
        read(clerk, "user_1")
    assert len(calls) == 1


@for_each_read
def test_a_failing_read_for_a_key_never_holds_back_the_reads_a_session_needs(read: Read) -> None:
    """The reads that only keys make open a breaker of their own: no key can make a session's membership read fail."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/v1/users/user_1"):
            return httpx.Response(500, text="oops")
        return httpx.Response(200, json={"data": []})

    clerk = directory(handler)
    with pytest.raises(DependencyUnavailableError):
        read(clerk, "user_1")

    assert clerk.list_user_memberships("user_2") == []


def test_an_owner_with_too_many_memberships_to_read_holds_back_no_other_key() -> None:
    """One user's list, not an outage, as for a session."""

    def handler(request: httpx.Request) -> httpx.Response:
        count = int(request.url.params["limit"]) if "/user_big/" in request.url.path else 1
        return httpx.Response(200, json={"data": [{"role": "org:member", "organization": {"id": "org_a"}}] * count})

    clerk = directory(handler)
    with pytest.raises(MembershipListTooLargeError):
        clerk.list_memberships_for_a_key("user_big")

    assert [m.external_org_id for m in clerk.list_memberships_for_a_key("user_1")] == ["org_a"]
