"""The identity module's authentication of AI agents (DEC-016): ``build_agent_auth``, over a resolver on tables.

The MCP endpoint's own checks are in test_mcp_routes.py, and the whole path, with the context resolver and PostgreSQL,
in tests/integration/test_mcp.py. These pin what the identity module adds on its own: the bearer token alone, the rule
for sessions someone else started, and the grant, checked here again whatever the dispatcher checked before.

Evidence: mocked.
"""

from __future__ import annotations

import base64
import inspect
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.dependencies.utils import get_dependant
from jwt import api_jws
from jwt.algorithms import RSAAlgorithm
from starlette.requests import Request

from app.bootstrap import build_container
from app.kernel.errors import AuthenticationError, ForbiddenError, NotFoundError
from app.kernel.http.agent_tools import AgentAuth, AgentIdentity
from app.kernel.http.auth import recording_request
from app.kernel.tenancy import ContextKind, Role, TenantContext, VerifiedIdentity
from app.modules.identity.adapters import clerk
from app.modules.identity.adapters.clerk import ClerkTokenVerifier
from app.modules.identity.adapters.clerk_access_tokens import ClerkAccessTokenVerifier
from app.modules.identity.adapters.fakes import RejectingAgentVerifier
from app.modules.identity.routes import build_agent_auth
from tests.conftest import make_settings

ALICE = "user_alice"
PUBLISHABLE = "pk_test_" + base64.b64encode(b"example.clerk.accounts.dev$").decode()
ORIGIN = "http://localhost:3000"
# Clerk configured, with the authorized party a session token names; the publishable key is fake.
CLERK = {"clerk_publishable_key": PUBLISHABLE, "clerk_authorized_parties": ORIGIN}


def agent(*, orgs: tuple[str, ...] = (), actor: str | None = None) -> AgentIdentity:
    return AgentIdentity(
        identity=VerifiedIdentity(external_user_id=ALICE, actor_external_id=actor),
        client_id="client_test",
        scopes=frozenset({"project:read"}),
        granted_org_ids=frozenset(orgs),
    )


@dataclass
class Verifier:
    accepted: dict[str, AgentIdentity] = field(default_factory=dict)
    seen: list[str] = field(default_factory=list)

    def verify(self, token: str) -> AgentIdentity:
        self.seen.append(token)
        if token not in self.accepted:
            raise AuthenticationError()
        return self.accepted[token]


@dataclass
class Resolver:
    """The context resolver's two calls, on tables: Alice is an admin of org_1 only."""

    asked: list[str | None] = field(default_factory=list)

    def personal(self, identity: VerifiedIdentity) -> TenantContext:
        self.asked.append(None)
        return TenantContext(
            uuid5(NAMESPACE_URL, identity.external_user_id), identity.external_user_id, ContextKind.PERSONAL
        )

    def organization(self, identity: VerifiedIdentity, external_org_id: str) -> TenantContext:
        self.asked.append(external_org_id)
        if external_org_id != "org_1":
            raise NotFoundError()
        return TenantContext(
            uuid5(NAMESPACE_URL, identity.external_user_id),
            identity.external_user_id,
            ContextKind.ORGANIZATION,
            org_id=uuid5(NAMESPACE_URL, external_org_id),
            external_org_id=external_org_id,
            role=Role.ADMIN,
        )


def built(verifier: Verifier, resolver: Resolver, **options: Any) -> AgentAuth:
    return build_agent_auth(verifier, resolver, **options)  # type: ignore[arg-type]


def request(authorization: str | None) -> Request:
    headers = [] if authorization is None else [(b"authorization", authorization.encode())]
    return Request({"type": "http", "method": "POST", "path": "/api/v1/mcp", "headers": headers})


@pytest.mark.parametrize("authorization", [None, "", "Basic dXNlcjpwYXNz", "Bearer", "Bearer "])
def test_only_a_bearer_token_is_read(authorization: str | None) -> None:
    verifier = Verifier()
    with pytest.raises(AuthenticationError):
        built(verifier, Resolver()).authenticate(request(authorization), None)
    assert verifier.seen == []


def test_the_sign_in_opens_the_requests_record_as_a_sessions_does() -> None:
    """``authenticate`` depends on ``recording_request`` (TEN-02), so whatever a route resolves after the sign-in is
    recorded, wherever it resolves it. The MCP route's own declaration opens the record before its dispatcher
    resolves anything, so only this pins it."""
    dependant = get_dependant(path="/api/v1/mcp", call=built(Verifier(), Resolver()).authenticate)
    assert [dependency.call for dependency in dependant.dependencies] == [recording_request]


def test_the_bearer_token_is_verified() -> None:
    verifier = Verifier({"token-1": agent()})
    assert built(verifier, Resolver()).authenticate(request("Bearer token-1"), None) == agent()
    assert verifier.seen == ["token-1"]
    with pytest.raises(AuthenticationError):
        built(verifier, Resolver()).authenticate(request("Bearer token-2"), None)


def test_a_session_someone_else_started_is_forbidden_unless_impersonation_is_enabled(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="app.modules.identity.routes")
    acting = agent(actor="user_support")
    verifier = Verifier({"token-1": acting})
    with pytest.raises(ForbiddenError):
        built(verifier, Resolver()).authenticate(request("Bearer token-1"), None)
    assert (
        built(verifier, Resolver(), allow_actor_sessions=True).authenticate(request("Bearer token-1"), None) == acting
    )
    assert [(r.getMessage(), getattr(r, "actor_external_id", None)) for r in caplog.records] == [
        ("actor_session_refused", None),
        ("actor_session", "user_support"),
    ]


def test_an_organization_outside_the_grant_is_not_found_before_the_resolver_is_asked() -> None:
    """The second layer: the dispatcher refuses such an organization first, and this refuses it whatever a caller
    of ``AgentAuth.organization`` checked, so the grant can never be widened by the resolver's membership alone."""
    resolver = Resolver()
    auth = built(Verifier(), resolver)
    with pytest.raises(NotFoundError):
        auth.organization(agent(orgs=("org_2",)), "org_1")  # a member, never granted
    assert resolver.asked == []
    ctx = auth.organization(agent(orgs=("org_1",)), "org_1")
    assert (ctx.kind, ctx.external_org_id, ctx.role) == (ContextKind.ORGANIZATION, "org_1", Role.ADMIN)
    with pytest.raises(NotFoundError):
        auth.organization(agent(orgs=("org_3",)), "org_3")  # granted, not a member: the resolver refuses
    assert resolver.asked == ["org_1", "org_3"]


def test_the_personal_context_is_the_resolvers() -> None:
    resolver = Resolver()
    ctx = built(Verifier(), resolver).personal(agent())
    assert (ctx.kind, ctx.external_user_id) == (ContextKind.PERSONAL, ALICE)
    assert resolver.asked == [None]


@dataclass
class DeletedUserResolver(Resolver):
    """The resolver for a user the identity provider reported deleted: it refuses every context (AUTH-07)."""

    def personal(self, identity: VerifiedIdentity) -> TenantContext:
        self.asked.append(None)
        raise AuthenticationError()

    def organization(self, identity: VerifiedIdentity, external_org_id: str) -> TenantContext:
        self.asked.append(external_org_id)
        raise AuthenticationError()


def test_a_deleted_users_access_token_is_refused_as_the_resolver_refuses_it() -> None:
    """Decided by the owner on 2026-12-16: the resolver refuses a deleted user's identity, and an agent acting for the
    user is refused the same way, a 401, in its own context and in an organization it was granted: never turned into
    a missing organization, and never answered without asking the resolver."""
    resolver = DeletedUserResolver()
    auth = built(Verifier(), resolver)
    with pytest.raises(AuthenticationError):
        auth.personal(agent())
    with pytest.raises(AuthenticationError):
        auth.organization(agent(orgs=("org_1",)), "org_1")
    assert resolver.asked == [None, "org_1"]


def verifier_of(authenticate: Any) -> Any:
    """The token verifier an ``authenticate`` dependency closes over."""
    return inspect.getclosurevars(authenticate).nonlocals["verifier"]


def test_session_and_access_tokens_are_verified_with_one_key_set() -> None:
    """The same issuer signs both kinds, so one cache, one fetch at a time and one set of waiting threads serve them:
    the thread budget keeps CLERK_KEY_SET_THREADS once (identity_reservations), and a second key set could hold as
    many again. Nothing is fetched to build them."""
    settings = make_settings(
        mcp_enabled=True, clerk_publishable_key=PUBLISHABLE, clerk_authorized_parties="http://localhost:3000"
    )
    container = build_container(settings)
    try:
        assert container.mcp.auth is not None
        session = verifier_of(container.identity.auth.authenticate)
        access = verifier_of(container.mcp.auth.authenticate)
        assert isinstance(session, ClerkTokenVerifier)
        assert isinstance(access, ClerkAccessTokenVerifier)
        assert access._key_set is session._key_set
        assert access._resource == container.mcp.resource == "http://localhost:3000/api/v1/mcp"
        assert access._issuer == settings.clerk_issuer
    finally:
        container.close()


@pytest.fixture(scope="module")
def signing_key() -> Any:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def public_pem(private: Any) -> str:
    return (
        private.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )


def session_token(private: Any, issuer: str, *, kid: str | None = None) -> str:
    now = int(time.time())
    claims = {"sub": "user_123", "iss": issuer, "azp": ORIGIN, "iat": now, "nbf": now - 5, "exp": now + 60}
    header = {"cat": "cl_B7d4PD111AAA", **({"kid": kid} if kid else {})}  # Clerk's session category (AUTH-01)
    return jwt.encode({**claims, "sid": "sess_1"}, private, algorithm="RS256", headers=header)


def access_token(private: Any, issuer: str, resource: str, *, kid: str | None = None) -> str:
    now = int(time.time())
    claims = {"sub": "user_123", "iss": issuer, "aud": resource, "client_id": "client_test", "iat": now}
    payload = json.dumps({**claims, "exp": now + 60, "scp": ["project:read"]}).encode()
    return api_jws.encode(
        payload, private, algorithm="RS256", headers={"typ": "at+jwt", **({"kid": kid} if kid else {})}
    )


def jwk(private: Any, kid: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(RSAAlgorithm.to_jwk(private.public_key()))
    return {**data, "kid": kid, "use": "sig", "alg": "RS256"}


class KeySetEndpoint:
    """The issuer's key set endpoint (``clerk.fetch_jwks``), without a network: notes each URL it is asked for."""

    def __init__(self, *keys: dict[str, Any]) -> None:
        self.keys = list(keys)
        self.asked: list[str] = []

    def __call__(self, url: str, **_: Any) -> object:
        self.asked.append(url)
        return {"keys": self.keys}


@pytest.mark.parametrize("written", ["as a PEM", "on one line"])
def test_with_clerk_jwt_key_both_kinds_of_token_are_verified_with_it_and_no_key_set_is_read(
    monkeypatch: pytest.MonkeyPatch, signing_key: Any, written: str
) -> None:
    """CLERK_JWT_KEY reaches the access-token verifier as it reaches the session verifier, also pasted on one line with
    ``\\n`` escapes (``normalize_pem``): an operator who set it to verify without the network gets no key-set read
    for MCP either, which the thread budget would not count (``identity_reservations``)."""
    pem = public_pem(signing_key)
    key = pem if written == "as a PEM" else pem.strip().replace("\n", "\\n")
    endpoint = KeySetEndpoint()
    monkeypatch.setattr(clerk, "fetch_jwks", endpoint)
    container = build_container(make_settings(mcp_enabled=True, clerk_jwt_key=key, **CLERK))
    try:
        assert container.mcp.auth is not None
        assert container.mcp.resource is not None
        issuer = container.settings.clerk_issuer
        assert issuer is not None
        raw = access_token(signing_key, issuer, container.mcp.resource)
        assert container.mcp.auth.authenticate(request(f"Bearer {raw}"), None).identity.external_user_id == "user_123"
        session = container.identity.auth.authenticate(request(f"Bearer {session_token(signing_key, issuer)}"), None)
        assert session.external_user_id == "user_123"
        assert endpoint.asked == []
    finally:
        container.close()


def test_without_clerk_jwt_key_one_read_of_the_issuers_key_set_serves_both_kinds_of_token(
    monkeypatch: pytest.MonkeyPatch, signing_key: Any
) -> None:
    """The one key set the module builds is read from the issuer's well-known URL, once for both verifiers."""
    endpoint = KeySetEndpoint(jwk(signing_key, "kid_1"))
    monkeypatch.setattr(clerk, "fetch_jwks", endpoint)
    container = build_container(make_settings(mcp_enabled=True, **CLERK))
    try:
        assert container.mcp.auth is not None
        assert container.mcp.resource is not None
        issuer = "https://example.clerk.accounts.dev"
        assert container.settings.clerk_issuer == issuer
        session = session_token(signing_key, issuer, kid="kid_1")
        assert container.identity.auth.authenticate(request(f"Bearer {session}"), None).external_user_id == "user_123"
        raw = access_token(signing_key, issuer, container.mcp.resource, kid="kid_1")
        assert container.mcp.auth.authenticate(request(f"Bearer {raw}"), None).identity.external_user_id == "user_123"
        assert endpoint.asked == ["https://example.clerk.accounts.dev/.well-known/jwks.json"]
    finally:
        container.close()


def test_without_clerk_every_access_token_is_refused() -> None:
    """Only with APP_ENV=test: elsewhere the settings refuse MCP_ENABLED without Clerk (mcp_problems)."""
    container = build_container(make_settings(mcp_enabled=True))
    try:
        assert container.mcp.auth is not None
        assert isinstance(verifier_of(container.mcp.auth.authenticate), RejectingAgentVerifier)
        with pytest.raises(AuthenticationError):
            container.mcp.auth.authenticate(request("Bearer any-token"), None)
    finally:
        container.close()


def lasting(private: Any, issuer: str, resource: str, seconds: int) -> str:
    """An access token like ``access_token``'s, issued a minute ago, that lives ``seconds`` in all (exp minus iat)."""
    iat = int(time.time()) - 60
    claims = {"sub": "user_123", "iss": issuer, "aud": resource, "client_id": "client_test", "scp": ["project:read"]}
    payload = json.dumps({**claims, "iat": iat, "exp": iat + seconds}).encode()
    return api_jws.encode(payload, private, algorithm="RS256", headers={"typ": "at+jwt"})


@pytest.mark.parametrize(("ceiling", "longest"), [(None, 86_400), (3_600, 3_600)], ids=["the default", "an hour"])
def test_the_container_refuses_an_access_token_that_lives_longer_than_mcp_allows(
    signing_key: Any, ceiling: int | None, longest: int
) -> None:
    """MCP_ACCESS_TOKEN_MAX_LIFETIME_SECONDS, a day unless set lower, reaches the verifier the identity module builds for
    the MCP endpoint (decided by the owner on 2026-12-12): a token that lives that long is accepted, one second longer
    refused."""
    lifetime = {} if ceiling is None else {"mcp_access_token_max_lifetime_seconds": ceiling}
    settings = make_settings(mcp_enabled=True, clerk_jwt_key=public_pem(signing_key), **lifetime, **CLERK)
    container = build_container(settings)
    try:
        auth, resource, issuer = container.mcp.auth, container.mcp.resource, container.settings.clerk_issuer
        assert auth is not None
        assert resource is not None
        assert issuer is not None
        within = lasting(signing_key, issuer, resource, longest)
        assert auth.authenticate(request(f"Bearer {within}"), None).identity.external_user_id == "user_123"
        with pytest.raises(AuthenticationError):
            auth.authenticate(request(f"Bearer {lasting(signing_key, issuer, resource, longest + 1)}"), None)
    finally:
        container.close()
