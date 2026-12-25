"""Reading memberships from the Clerk Backend API (DEC-009, §16.4).

The adapter's own HTTP client is used, on an in-process mock transport, so its
credentials, request paths, and pagination are what the tests see. Nothing
leaves the machine.
"""

from __future__ import annotations

import base64
import logging
import uuid
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.kernel.diagnostics import IntegrationInfo, IntegrationKey, IntegrationMode, Outcome
from app.kernel.errors import DependencyUnavailableError, ProviderRejectedError
from app.kernel.tenancy import ContextKind, Role, TenantContext
from app.modules.diagnostics.service import run_probe
from app.modules.identity.adapters import clerk
from app.modules.identity.adapters.clerk import ClerkInstanceKeys, ClerkMembershipDirectory, ClerkRejected
from app.modules.identity.domain import ExternalMembership
from app.modules.identity.ports import MembershipListTooLargeError, SigningKey
from app.modules.identity.probe import IdentityProbe
from tests.stub_server import stub_server

API = "https://api.clerk.invalid"
SECRET_KEY = "sk_test_only_x"


class FakeMonotonic:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


def directory(
    handler: Callable[[httpx.Request], httpx.Response], clock: FakeMonotonic | None = None
) -> ClerkMembershipDirectory:
    return ClerkMembershipDirectory(
        secret_key=SECRET_KEY, api_url=API, clock=clock or FakeMonotonic(), transport=httpx.MockTransport(handler)
    )


def membership(org_id: str, role: str = "org:member") -> dict[str, Any]:
    return {"object": "organization_membership", "role": role, "organization": {"id": org_id, "name": "x"}}


class ClerkUsers:
    """The memberships endpoint: authenticates, routes by user, and pages by ``limit`` and ``offset``."""

    def __init__(self, memberships: dict[str, int]) -> None:
        self.memberships = memberships  # user ID -> number of organizations
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.headers.get("authorization") != f"Bearer {SECRET_KEY}":
            return httpx.Response(401, json={"errors": [{"code": "authentication_invalid"}]})
        prefix, _, rest = request.url.path.partition("/v1/users/")
        user_id, _, endpoint = rest.partition("/")
        if prefix or endpoint != "organization_memberships" or user_id not in self.memberships:
            return httpx.Response(404, json={"errors": []})
        offset, limit = int(request.url.params["offset"]), int(request.url.params["limit"])
        total = self.memberships[user_id]
        page = [membership(f"org_{n:05d}") for n in range(offset, min(offset + limit, total))]
        return httpx.Response(200, json={"data": page, "total_count": total})

    def pages(self) -> list[tuple[str, str]]:
        return [(r.url.params["limit"], r.url.params["offset"]) for r in self.requests]


def test_reads_memberships_and_roles() -> None:
    body = {"data": [membership("org_a", "org:admin"), membership("org_b")], "total_count": 2}
    d = directory(lambda request: httpx.Response(200, json=body))
    assert d.list_user_memberships("user_1") == [
        ExternalMembership("org_a", Role.ADMIN),
        ExternalMembership("org_b", Role.MEMBER),
    ]


@pytest.mark.parametrize(
    ("count", "pages"),
    [
        (3, [("500", "0")]),
        (1_000, [("500", "0"), ("500", "500"), ("500", "1000")]),  # a full last page: one more, empty, page
        (1_234, [("500", "0"), ("500", "500"), ("500", "1000")]),
        (4_999, [("500", str(offset)) for offset in range(0, 5_000, 500)]),  # the most one read returns
    ],
)
def test_sends_the_secret_and_reads_every_page(count: int, pages: list[tuple[str, str]]) -> None:
    clerk_api = ClerkUsers({"user_1": count})
    d = directory(clerk_api)
    read = d.list_user_memberships("user_1")
    assert [m.external_org_id for m in read] == [f"org_{n:05d}" for n in range(count)]
    assert clerk_api.pages() == pages
    assert {(r.url.host, r.url.path) for r in clerk_api.requests} == {
        ("api.clerk.invalid", "/v1/users/user_1/organization_memberships")
    }


@pytest.mark.parametrize("count", [5_000, 1_000_000])  # 5,000: every page full, though nothing follows
def test_a_read_that_may_be_cut_off_is_refused_without_opening_the_breaker(
    caplog: pytest.LogCaptureFixture, count: int
) -> None:
    """Every page full: the list may go on, and applying it would delete the memberships it lacks.

    The read fails closed (503). It is one user's list, not an outage, so other
    users' reads still reach Clerk.
    """
    clerk_api = ClerkUsers({"user_big": count, "user_1": 2})
    d = directory(clerk_api)
    with caplog.at_level(logging.WARNING, logger=clerk.__name__), pytest.raises(MembershipListTooLargeError):
        d.list_user_memberships("user_big")
    assert len(clerk_api.requests) == clerk._MEMBERSHIP_MAX_PAGES
    assert issubclass(MembershipListTooLargeError, DependencyUnavailableError)  # a 503, never a partial read
    records = [r for r in caplog.records if r.name == clerk.__name__]
    assert [r.getMessage() for r in records] == ["clerk_directory_truncated"]
    assert "user_big" not in str([vars(r) for r in records])

    assert [m.external_org_id for m in d.list_user_memberships("user_1")] == ["org_00000", "org_00001"]
    assert len(clerk_api.requests) == clerk._MEMBERSHIP_MAX_PAGES + 1


def test_a_rejected_secret_is_an_outage() -> None:
    d = ClerkMembershipDirectory(
        secret_key="sk_test_only_revoked", api_url=API, transport=httpx.MockTransport(ClerkUsers({"user_1": 1}))
    )
    with pytest.raises(DependencyUnavailableError) as excinfo:
        d.list_user_memberships("user_1")
    # Every request fails alike; the cause says why, and the probe's key check names the variable.
    assert isinstance(excinfo.value.__cause__, ClerkRejected)
    assert excinfo.value.__cause__.status == 401


def test_an_unknown_user_has_no_memberships() -> None:
    d = directory(lambda request: httpx.Response(404, json={"errors": []}))
    assert d.list_user_memberships("user_gone") == []


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(404, text="<html>no such page</html>"),
        httpx.Response(404, json={"detail": "Not Found"}),
        httpx.Response(404),
        httpx.Response(404, json=["not Clerk's error document"]),
    ],
    ids=["a web page", "another API", "empty", "a list"],
)
def test_a_404_that_is_not_clerks_is_an_outage_not_a_user_with_no_memberships(
    response: httpx.Response, caplog: pytest.LogCaptureFixture
) -> None:
    """A wrong address or a proxy answers 404 for every user: read as "no memberships", it would take every
    organization away from whoever is read, silently."""
    d = directory(lambda request: response)
    with pytest.raises(DependencyUnavailableError):
        d.list_user_memberships("user_1")
    assert [(r.message, r.__dict__["status_code"]) for r in caplog.records] == [("clerk_directory_error", 404)]


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="<html>maintenance</html>"),  # not JSON
        httpx.Response(200, json=None),
        httpx.Response(200, json={"total_count": 0}),  # no data: never read as "no memberships"
        httpx.Response(200, json={"data": "x"}),
        httpx.Response(200, json={"data": ""}),  # nothing to iterate is not "no memberships"
        httpx.Response(200, json={"data": {}}),
        httpx.Response(200, json=""),
        httpx.Response(200, json={"data": ["x"]}),
        httpx.Response(200, json={"data": [{"role": "org:admin", "organization": "org_a"}]}),
        httpx.Response(200, json=[membership("org_a"), 7]),
        # One unreadable item makes the whole read fail: dropping it would remove that membership.
        httpx.Response(200, json={"data": [membership("org_a"), {"role": "org:admin", "organization": None}]}),
        httpx.Response(200, json={"data": [membership("org_a"), {"role": "org:admin", "organization": {"id": 7}}]}),
    ],
)
def test_a_malformed_answer_is_an_outage_not_a_server_error(response: httpx.Response) -> None:
    d = directory(lambda request: response)
    with pytest.raises(DependencyUnavailableError):
        d.list_user_memberships("user_1")


def test_after_a_failure_reads_fail_fast_for_a_short_time() -> None:
    """During an outage, requests do not each wait out the timeout (§16.4)."""
    calls: list[httpx.Request] = []
    status = {"code": 503}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(status["code"], json={"data": [membership("org_a")]})

    clock = FakeMonotonic()
    d = directory(handler, clock)
    with pytest.raises(DependencyUnavailableError):
        d.list_user_memberships("user_1")
    assert len(calls) == 1
    status["code"] = 200
    clock.now += clerk._DIRECTORY_COOLDOWN_SECONDS - 0.1
    with pytest.raises(DependencyUnavailableError):
        d.list_user_memberships("user_1")
    assert len(calls) == 1  # failed fast, no request
    clock.now += 0.1
    assert d.list_user_memberships("user_1") == [ExternalMembership("org_a", Role.MEMBER)]
    assert len(calls) == 2


def test_connection_failures_open_the_breaker_too() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        raise httpx.ConnectTimeout("timed out")

    d = directory(handler)
    for _ in range(3):
        with pytest.raises(DependencyUnavailableError):
            d.list_user_memberships("user_1")
    assert len(calls) == 1


def test_each_page_is_bounded_by_a_short_timeout() -> None:
    d = ClerkMembershipDirectory(secret_key=SECRET_KEY, api_url=API)
    try:
        assert d._client.timeout == httpx.Timeout(5.0)
    finally:
        d.close()


def test_the_secret_key_for_this_machine_does_not_go_through_the_environments_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``CLERK_API_URL`` may be ``http`` on this machine (tests and proofs): through a proxy the secret key would leave
    it in clear text."""
    nobody = (200, {"data": [], "total_count": 0})
    with stub_server(lambda _request: (502, {})) as proxy, stub_server(lambda _request: nobody) as own:
        for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
            monkeypatch.setenv(name, proxy.url)
        for name in ("NO_PROXY", "no_proxy"):
            monkeypatch.delenv(name, raising=False)
        d = ClerkMembershipDirectory(secret_key=SECRET_KEY, api_url=own.url)
        try:
            assert d.list_user_memberships("user_1") == []
        finally:
            d.close()
    assert (len(own.requests), proxy.requests) == (1, [])


@pytest.mark.parametrize(("url", "read"), [(API, True), ("http://127.0.0.1:4010", False)])
def test_only_an_https_backend_api_reads_the_environments_proxy(url: str, read: bool) -> None:
    """An ``https`` address keeps the operator's proxy, which can only tunnel it."""
    d = ClerkMembershipDirectory(secret_key=SECRET_KEY, api_url=url)
    try:
        assert d._client.trust_env is read
    finally:
        d.close()


# -- The keys each configured value leads to, for the probe's key-pair check -------------------------------


def rsa_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def jwk(key: rsa.RSAPrivateKey, kid: str) -> dict[str, str]:
    n = key.public_key().public_numbers().n
    encoded = base64.urlsafe_b64encode(n.to_bytes((n.bit_length() + 7) // 8, "big")).decode().rstrip("=")
    return {"use": "sig", "kty": "RSA", "kid": kid, "alg": "RS256", "n": encoded, "e": "AQAB"}


def pem(key: rsa.RSAPrivateKey) -> str:
    return (
        key.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )


INSTANCE, OTHER = rsa_key(), rsa_key()
ISSUER = "https://example-app.clerk.invalid"


class ClerkInstance:
    """The Backend API's key set (with the secret key) and memberships, and the Frontend API's key set."""

    def __init__(self, backend: list[dict[str, str]], frontend: list[dict[str, str]]) -> None:
        self.backend, self.frontend = backend, frontend
        self.users = ClerkUsers({"user_1": 1})

    def backend_api(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/jwks":
            if request.headers.get("authorization") != f"Bearer {SECRET_KEY}":
                return httpx.Response(401, json={"errors": [{"code": "authentication_invalid"}]})
            return httpx.Response(200, json={"keys": self.backend})
        return self.users(request)

    def frontend_api(self, request: httpx.Request) -> httpx.Response:
        assert str(request.url) == f"{ISSUER}/.well-known/jwks.json"
        assert "authorization" not in request.headers  # the Frontend API's key set is public
        return httpx.Response(200, json={"keys": self.frontend})

    def keys(self, jwt_public_key: str | None = None) -> ClerkInstanceKeys:
        return ClerkInstanceKeys(
            directory(self.backend_api), ISSUER, jwt_public_key, transport=httpx.MockTransport(self.frontend_api)
        )


def test_the_backend_api_key_set_is_read_with_the_secret_key() -> None:
    ec = {"kty": "EC", "kid": "ins_ec", "crv": "P-256", "x": "AAAA", "y": "AAAA"}
    seen: list[httpx.Request] = []

    def backend_api(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"keys": [jwk(INSTANCE, "ins_1"), ec]})

    assert directory(backend_api).signing_keys() == (SigningKey("ins_1", INSTANCE.public_key().public_numbers().n),)
    assert [(r.url.path, r.headers["authorization"]) for r in seen] == [("/v1/jwks", f"Bearer {SECRET_KEY}")]


@pytest.mark.parametrize(
    ("status", "names"),
    [(401, "refused CLERK_SECRET_KEY (401)"), (403, "refused CLERK_SECRET_KEY (403)"), (404, "CLERK_API_URL")],
)
def test_a_refused_secret_key_or_a_wrong_api_url_is_named(status: int, names: str) -> None:
    d = directory(lambda request: httpx.Response(status, json={"errors": []}))
    with pytest.raises(ProviderRejectedError) as excinfo:
        d.signing_keys()
    assert names in excinfo.value.public_message
    assert isinstance(excinfo.value.__cause__, ClerkRejected)
    assert excinfo.value.__cause__.status == status


def key_set_of(*keys: dict[str, str]) -> Callable[[httpx.Request], httpx.Response]:
    return lambda request: httpx.Response(200, json={"keys": list(keys)})


# Answers of either API that no key set can be read from: each is an outage (503), never a 500 of the probe.
UNREADABLE_KEY_SETS = [
    pytest.param(lambda request: httpx.Response(200, text="<html>"), id="no JSON"),
    pytest.param(lambda request: httpx.Response(200, json={"keys": "none"}), id="no key list"),
    pytest.param(key_set_of({"kty": "RSA", "kid": "ins_1", "n": "!!"}), id="a malformed modulus"),
    pytest.param(key_set_of({"kty": "RSA", "kid": "ins_1", "n": "AQAB!"}), id="a character outside base64url"),
    pytest.param(key_set_of({"kty": "RSA", "kid": "ins_1", "n": "AAAA"}), id="a modulus of zero"),
]


@pytest.mark.parametrize(
    "answer", [pytest.param(lambda request: httpx.Response(500), id="a server error"), *UNREADABLE_KEY_SETS]
)
def test_a_key_set_that_cannot_be_read_is_an_outage(answer: Callable[[httpx.Request], httpx.Response]) -> None:
    with pytest.raises(DependencyUnavailableError) as excinfo:
        directory(answer).signing_keys()
    assert not isinstance(excinfo.value, ProviderRejectedError)


def test_another_refusal_of_the_backend_api_is_an_outage_logged_with_its_status(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Neither the secret key nor the address (a rate limit, say): the log names the status, not a bad key set."""
    with caplog.at_level(logging.WARNING, logger=clerk.__name__), pytest.raises(DependencyUnavailableError) as excinfo:
        directory(lambda request: httpx.Response(429, json={"errors": []})).signing_keys()
    assert not isinstance(excinfo.value, ProviderRejectedError)
    records = [r for r in caplog.records if r.name == clerk.__name__]
    assert [(r.getMessage(), vars(r).get("status_code")) for r in records] == [("clerk_directory_error", 429)]


def test_the_frontend_api_key_set_and_the_configured_key_are_read_beside_it() -> None:
    clerk_api = ClerkInstance([jwk(INSTANCE, "ins_1")], [jwk(INSTANCE, "ins_1"), jwk(OTHER, "ins_2")])
    keys = clerk_api.keys(pem(OTHER)).read()
    n_instance, n_other = INSTANCE.public_key().public_numbers().n, OTHER.public_key().public_numbers().n
    assert keys.backend == (SigningKey("ins_1", n_instance),)
    assert keys.frontend == (SigningKey("ins_1", n_instance), SigningKey("ins_2", n_other))
    assert keys.configured == SigningKey(None, n_other)
    assert clerk_api.keys().read().configured is None


@pytest.mark.parametrize(
    "answer", [pytest.param(lambda request: httpx.Response(503), id="a server error"), *UNREADABLE_KEY_SETS]
)
def test_a_frontend_api_that_cannot_be_read_is_an_outage(answer: Callable[[httpx.Request], httpx.Response]) -> None:
    keys = ClerkInstanceKeys(
        directory(ClerkInstance([jwk(INSTANCE, "ins_1")], []).backend_api),
        ISSUER,
        None,
        transport=httpx.MockTransport(answer),
    )
    with pytest.raises(DependencyUnavailableError):
        keys.read()


CALLER = TenantContext(uuid.uuid4(), "user_1", ContextKind.PERSONAL)
INFO = IntegrationInfo(IntegrationKey.IDENTITY, "Clerk", IntegrationMode.SANDBOX)


@pytest.mark.parametrize(
    ("backend", "frontend", "configured", "outcome", "error_code"),
    [
        pytest.param([jwk(INSTANCE, "ins_1")], [jwk(INSTANCE, "ins_1")], None, Outcome.PASSED, None, id="one instance"),
        pytest.param(
            [jwk(INSTANCE, "ins_1")], [jwk(INSTANCE, "ins_1")], INSTANCE, Outcome.PASSED, None, id="and its PEM"
        ),
        pytest.param(
            [jwk(OTHER, "ins_2")],
            [jwk(INSTANCE, "ins_1")],
            None,
            Outcome.FAILED,
            "clerk_instances_differ",
            id="two instances",
        ),
        pytest.param(
            [jwk(INSTANCE, "ins_1")],
            [jwk(INSTANCE, "ins_1")],
            OTHER,
            Outcome.FAILED,
            "clerk_jwt_key_foreign",
            id="another instance's PEM",
        ),
    ],
)
def test_the_probe_reads_the_key_sets_through_the_adapters(
    backend: list[dict[str, str]],
    frontend: list[dict[str, str]],
    configured: rsa.RSAPrivateKey | None,
    outcome: Outcome,
    error_code: str | None,
) -> None:
    clerk_api = ClerkInstance(backend, frontend)
    keys = clerk_api.keys(pem(configured) if configured else None)
    result = run_probe(IdentityProbe(INFO, directory(clerk_api.backend_api), keys), CALLER)
    assert (result.outcome, result.error_code) == (outcome, error_code)
    assert (len(clerk_api.users.requests) == 1) == (outcome is Outcome.PASSED)  # a refusal reads no memberships


def test_a_refused_secret_key_fails_the_probe_with_what_to_fix() -> None:
    clerk_api = ClerkInstance([jwk(INSTANCE, "ins_1")], [jwk(INSTANCE, "ins_1")])
    revoked = ClerkMembershipDirectory(
        secret_key="sk_test_only_revoked", api_url=API, transport=httpx.MockTransport(clerk_api.backend_api)
    )
    keys = ClerkInstanceKeys(revoked, ISSUER, None, transport=httpx.MockTransport(clerk_api.frontend_api))
    result = run_probe(IdentityProbe(INFO, revoked, keys), CALLER)
    assert (result.outcome, result.error_code) == (Outcome.FAILED, "not_configured")
    assert "refused CLERK_SECRET_KEY (401)" in result.summary
