"""Verification of Clerk OAuth access tokens, the credential of the MCP endpoint (DEC-016).

Tokens are signed with a throwaway RSA key generated per test module; the verifier is the production
``ClerkAccessTokenVerifier``, configured with that key as a PEM or with a key set that is served without a
network. Each refusal changes one thing in an otherwise valid token, so it is owed to that rule alone, and
every refusal is the same error with the message of a missing token (AUTH-03). Time claims are computed when
a token is made, never when the tests are collected.

Evidence: mocked. No Clerk instance issued these tokens, and the claim shapes (``scp`` or ``scope``,
``org_id``, ``granted_orgs``) follow Clerk's documentation: they are NOT VERIFIED against one.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import math
import time
from collections.abc import Callable
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt import api_jws
from jwt.algorithms import RSAAlgorithm

from app.kernel.errors import AuthenticationError, DependencyUnavailableError
from app.kernel.http.agent_tools import AgentIdentity, AgentTokenVerifier
from app.kernel.tenancy import VerifiedIdentity
from app.modules.identity.adapters import clerk, clerk_access_tokens
from app.modules.identity.adapters.clerk import JwksKeySet
from app.modules.identity.adapters.clerk_access_tokens import ClerkAccessTokenVerifier, _lifetime

ISSUER = "https://example-app.clerk.accounts.dev"
RESOURCE = "https://app.example.com/api/v1/mcp"
JWKS_URL = f"{ISSUER}/.well-known/jwks.json"
OTHER_RESOURCE = "https://other.example/api/v1/mcp"
ABSENT: Any = object()  # as a claim's value: the token has no such claim (None is a JSON null)
# The default ceiling on a token's lifetime (MCP_ACCESS_TOKEN_MAX_LIFETIME_SECONDS): one day, as Clerk documents its own.
DAY = 86_400


def named(cases: dict[str, Any]) -> list[Any]:
    """Parametrization values, each with the name it is given here as its id."""
    return [pytest.param(value, id=name) for name, value in cases.items()]


@pytest.fixture(scope="module")
def keys() -> tuple[Any, str]:
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_pem = (
        private.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )
    return private, public_pem


@pytest.fixture(scope="module")
def other_key() -> Any:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def verifier(keys: tuple[Any, str]) -> ClerkAccessTokenVerifier:
    return ClerkAccessTokenVerifier(issuer=ISSUER, resource=RESOURCE, max_lifetime_seconds=DAY, jwt_public_key=keys[1])


def claims(**overrides: Any) -> dict[str, Any]:
    """The claims of an access token as Clerk issues one; ``ABSENT`` leaves a claim out."""
    now = int(time.time())
    base: dict[str, Any] = {
        "sub": "user_123",
        "iss": ISSUER,
        "aud": RESOURCE,
        "client_id": "client_123",
        "scp": ["project:read"],
        "jti": "jti_123",
        "iat": now,
        "exp": now + 60,
    }
    return {name: value for name, value in (base | overrides).items() if value is not ABSENT}


def token(key: Any, *, alg: str = "RS256", kid: str | None = None, typ: Any = "at+jwt", **overrides: Any) -> str:
    """A valid access token, changed as the overrides say; ``typ=None`` leaves the type out of the header.

    It is signed through PyJWT's JWS layer, which does not vet the claims (``jwt.encode`` refuses an ``iss`` that
    is no string), so a claim in a shape no issuer should send can be signed too."""
    headers: dict[str, Any] = {"typ": typ}
    if kid is not None:
        headers["kid"] = kid
    payload = json.dumps(claims(**overrides), separators=(",", ":")).encode()
    return api_jws.encode(payload, key, algorithm=alg, headers=headers)


def refused(verifier: ClerkAccessTokenVerifier, raw: str) -> None:
    """The verifier refuses ``raw`` with the one error, and the message of a missing token: no reason is given."""
    with pytest.raises(AuthenticationError) as raised:
        verifier.verify(raw)
    with pytest.raises(AuthenticationError) as missing:
        verifier.verify("")
    assert raised.value.public_message == missing.value.public_message == AuthenticationError.default_message


def hmac_signed_with(public_pem: str, algorithm: str, kid: str | None = None) -> str:
    """The token of an algorithm-confusion attack: valid claims, and a MAC keyed with the public key's PEM text,
    which anyone can read. Built by hand, because PyJWT refuses to sign with a PEM as a secret."""

    def part(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

    header = {"alg": algorithm, "typ": "at+jwt", **({"kid": kid} if kid else {})}
    signing_input = f"{part(json.dumps(header).encode())}.{part(json.dumps(claims()).encode())}"
    digest = {"HS256": hashlib.sha256, "HS384": hashlib.sha384, "HS512": hashlib.sha512}[algorithm]
    mac = hmac.new(public_pem.encode(), signing_input.encode(), digest).digest()
    return f"{signing_input}.{part(mac)}"


def jwk(private: Any, kid: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(RSAAlgorithm.to_jwk(private.public_key()))
    return {**data, "kid": kid, "use": "sig", "alg": "RS256"}


class Published:
    """The issuer's key set endpoint, without a network: serves the keys it was given, or fails, and counts fetches."""

    def __init__(self, *jwks: dict[str, Any]) -> None:
        self.document: object = {"keys": list(jwks)}
        self.error: Exception | None = None
        self.fetches = 0

    def __call__(self) -> object:
        self.fetches += 1
        if self.error is not None:
            raise self.error
        return json.loads(json.dumps(self.document))


def key_set_verifier(published: Published) -> ClerkAccessTokenVerifier:
    return ClerkAccessTokenVerifier(
        issuer=ISSUER, resource=RESOURCE, max_lifetime_seconds=DAY, key_set=JwksKeySet(JWKS_URL, fetch=published)
    )


# -- What is accepted ------------------------------------------------------------------------------


def test_a_valid_token_names_the_user_the_client_and_what_was_consented_to(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str]
) -> None:
    agent = verifier.verify(
        token(keys[0], scp=["project:read", "user:org:read"], org_id="org_one", granted_orgs=["org_two"])
    )
    assert agent == AgentIdentity(
        identity=VerifiedIdentity(external_user_id="user_123"),  # no session, no active organization, no actor
        client_id="client_123",
        scopes=frozenset({"project:read", "user:org:read"}),
        granted_org_ids=frozenset({"org_one", "org_two"}),
    )


def test_the_verifier_is_an_agent_token_verifier(verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str]) -> None:
    as_the_contract: AgentTokenVerifier = verifier
    assert as_the_contract.verify(token(keys[0])).client_id == "client_123"


@pytest.mark.parametrize(
    "aud",
    named(
        {
            "a string": RESOURCE,
            "a list of one": [RESOURCE],
            "a list that includes it": [OTHER_RESOURCE, RESOURCE],
            "a list that starts with it": [RESOURCE, OTHER_RESOURCE],
            "a list of ten": [*[OTHER_RESOURCE] * 9, RESOURCE],
        }
    ),
)
def test_a_token_issued_for_the_resource_verifies(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str], aud: Any
) -> None:
    assert verifier.verify(token(keys[0], aud=aud)).identity.external_user_id == "user_123"


@pytest.mark.parametrize(
    "spelling",
    named(
        {
            "an upper-case scheme and host": "HTTPS://App.Example.com/api/v1/mcp",
            "a trailing slash": "https://app.example.com/api/v1/mcp/",
            "the default port": "https://app.example.com:443/api/v1/mcp",
            "all three": "HTTPS://APP.EXAMPLE.COM:443/api/v1/mcp/",
        }
    ),
)
def test_the_resource_matches_however_the_token_or_the_configuration_writes_it(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str], spelling: str
) -> None:
    """RFC 8707 names a URL, not a string: both sides are compared in the canonical form."""
    assert verifier.verify(token(keys[0], aud=spelling)).identity.external_user_id == "user_123"
    configured = ClerkAccessTokenVerifier(
        issuer=ISSUER, resource=spelling, max_lifetime_seconds=DAY, jwt_public_key=keys[1]
    )
    assert configured.verify(token(keys[0], aud=RESOURCE)).identity.external_user_id == "user_123"


def test_a_resource_on_another_port_is_matched_with_its_port(keys: tuple[Any, str]) -> None:
    resource = "http://localhost:3000/api/v1/mcp"
    on_port = ClerkAccessTokenVerifier(
        issuer=ISSUER, resource=resource, max_lifetime_seconds=DAY, jwt_public_key=keys[1]
    )
    assert on_port.verify(token(keys[0], aud=resource)).identity.external_user_id == "user_123"
    for aud in ("http://localhost/api/v1/mcp", "http://localhost:80/api/v1/mcp", "http://localhost:3001/api/v1/mcp"):
        refused(on_port, token(keys[0], aud=aud))


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        pytest.param({"scp": ["project:read", "user:org:read"]}, {"project:read", "user:org:read"}, id="scp, a list"),
        pytest.param(
            {"scp": ABSENT, "scope": "project:read user:org:read"},
            {"project:read", "user:org:read"},
            id="scope, a string",
        ),
        pytest.param({"scp": ["a"], "scope": "b c"}, {"a"}, id="scp when both are present"),
        pytest.param(
            {"scp": ABSENT, "scope": " a   b "}, {"a", "b"}, id="scope with runs of spaces, empty items dropped"
        ),
        pytest.param({"scp": ABSENT, "scope": ""}, set(), id="an empty scope string"),
        pytest.param({"scp": []}, set(), id="an empty scp list"),
        pytest.param({"scp": ABSENT}, set(), id="neither claim"),
        pytest.param({"scp": ["a", "a"]}, {"a"}, id="a repeated scope"),
        pytest.param({"scp": [f"scope{n}" for n in range(64)]}, {f"scope{n}" for n in range(64)}, id="64 scopes"),
        pytest.param({"scp": ["s" * 128]}, {"s" * 128}, id="a 128-character scope"),
        pytest.param(
            {"scp": ["a!b", "a#b", "a[b", "a]b", "a~b", "a:b/c"]},
            {"a!b", "a#b", "a[b", "a]b", "a~b", "a:b/c"},
            id="the ends of RFC 6749's ranges",
        ),
    ],
)
def test_scopes_come_from_scp_or_from_scope(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str], overrides: dict[str, Any], expected: set[str]
) -> None:
    assert verifier.verify(token(keys[0], **overrides)).scopes == expected


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        pytest.param({}, set(), id="none named"),
        pytest.param({"org_id": "org_one"}, {"org_one"}, id="org_id"),
        pytest.param({"granted_orgs": ["org_one", "org_two"]}, {"org_one", "org_two"}, id="granted_orgs, IDs"),
        pytest.param(
            {"granted_orgs": [{"id": "org_one", "name": "Acme"}, {"id": "org_two"}]},
            {"org_one", "org_two"},
            id="granted_orgs, objects with an id",
        ),
        pytest.param(
            {"granted_orgs": ["org_one", {"id": "org_two"}]}, {"org_one", "org_two"}, id="granted_orgs, mixed"
        ),
        pytest.param(
            {"org_id": "org_zero", "granted_orgs": ["org_one"]}, {"org_zero", "org_one"}, id="both, as a union"
        ),
        pytest.param({"org_id": "org_one", "granted_orgs": ["org_one"]}, {"org_one"}, id="the same one twice"),
        pytest.param({"granted_orgs": []}, set(), id="granted_orgs, empty"),
        pytest.param(
            {"granted_orgs": [f"org_{n}" for n in range(20)]}, {f"org_{n}" for n in range(20)}, id="20 organizations"
        ),
        pytest.param({"org_id": "org_" + "a" * 64}, {"org_" + "a" * 64}, id="an ID of 64 characters"),
        pytest.param({"granted_orgs": ["junk"] * 20}, set(), id="20 entries that are no ID"),
    ],
)
def test_organizations_come_from_org_id_and_granted_orgs(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str], overrides: dict[str, Any], expected: set[str]
) -> None:
    assert verifier.verify(token(keys[0], **overrides)).granted_org_ids == expected


@pytest.mark.parametrize(
    "invalid",
    named(
        {
            "empty": "",
            "nothing after the prefix": "org_",
            "a hyphen": "org_a-b",
            "a user ID": "user_123",
            "the prefix in upper case": "ORG_abc",
            "65 characters": "org_" + "a" * 65,
            "a space": "org abc",
            "a trailing newline": "org_abc\n",
            "not ASCII": "org_é",
            "a number": 5,
            "null": None,
            "a boolean": True,
            "an object without an id": {"slug": "org_abc"},
            "an object with a number as id": {"id": 5},
            "an empty object": {},
            "a list": ["org_abc"],
        }
    ),
)
def test_an_organization_that_is_no_organization_id_is_dropped_and_the_token_still_verifies(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str], invalid: Any
) -> None:
    """The ID of an organization the user may not reach grants nothing (membership is read from the mirror), so
    a malformed one is dropped instead of refusing the token."""
    agent = verifier.verify(token(keys[0], org_id=invalid, granted_orgs=[invalid, {"id": invalid}, "org_kept"]))
    assert agent.granted_org_ids == {"org_kept"}


@pytest.mark.parametrize(
    "act",
    [
        {"iss": "https://dashboard.clerk.com", "sid": "sess_imp", "sub": "user_staff"},  # dashboard impersonation
        {"sub": "user_staff"},  # a Backend API actor token
        {"type": "agent", "sub": "agent_1"},  # an agent task
    ],
)
def test_the_act_claim_names_the_actor(verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str], act: Any) -> None:
    agent = verifier.verify(token(keys[0], act=act))
    assert agent.identity.external_user_id == "user_123"
    assert agent.identity.actor_external_id == act["sub"]


@pytest.mark.parametrize("act", [ABSENT, None], ids=["no act claim", "a null act claim"])
def test_a_token_without_an_actor_has_none(verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str], act: Any) -> None:
    assert verifier.verify(token(keys[0], act=act)).identity.actor_external_id is None


def test_a_token_verifies_with_the_key_the_key_set_holds_for_its_key_id(keys: tuple[Any, str]) -> None:
    published = Published(jwk(keys[0], "kid1"))
    verifier = key_set_verifier(published)
    assert verifier.verify(token(keys[0], kid="kid1")).identity.external_user_id == "user_123"
    assert verifier.verify(token(keys[0], kid="kid1")).client_id == "client_123"
    assert published.fetches == 1  # the second token is verified with the cached key


def test_a_configured_key_is_used_whatever_the_key_id(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str]
) -> None:
    assert verifier.verify(token(keys[0], kid="anything")).identity.external_user_id == "user_123"
    assert verifier.verify(token(keys[0])).identity.external_user_id == "user_123"


def test_without_a_key_or_a_key_set_the_issuers_published_keys_are_read(
    keys: tuple[Any, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The default is the issuer's key set, as for session tokens (a key set is shared when the module builds one)."""
    urls: list[str] = []

    def fetch(url: str, **_: Any) -> object:
        urls.append(url)
        return {"keys": [jwk(keys[0], "kid1")]}

    monkeypatch.setattr(clerk, "fetch_jwks", fetch)
    verifier = ClerkAccessTokenVerifier(issuer=ISSUER, resource=RESOURCE, max_lifetime_seconds=DAY)
    assert verifier.verify(token(keys[0], kid="kid1")).identity.external_user_id == "user_123"
    assert urls == [JWKS_URL]


@pytest.mark.parametrize(
    "resource",
    named(
        {
            "empty": "",
            "no scheme": "app.example.com/api/v1/mcp",
            "another scheme": "ftp://app.example.com/mcp",
            "no host": "https://",
            "credentials": "https://user:secret@app.example.com/api/v1/mcp",
            "a bad port": "https://app.example.com:99999/api/v1/mcp",
        }
    ),
)
def test_a_resource_that_is_no_http_url_stops_the_verifier_being_built(keys: tuple[Any, str], resource: str) -> None:
    """A mistake in the configured resource is found when the application starts, not by the first token."""
    with pytest.raises(ValueError, match="resource"):
        ClerkAccessTokenVerifier(issuer=ISSUER, resource=resource, max_lifetime_seconds=DAY, jwt_public_key=keys[1])


# -- The token itself: length, shape, algorithm, type ----------------------------------------------


def test_an_empty_token_is_refused(verifier: ClerkAccessTokenVerifier) -> None:
    refused(verifier, "")


def padded(key: Any, size: int) -> str:
    """A valid token made longer by an unused claim of ``size`` characters."""
    return token(key, padding="p" * size)


def test_a_valid_token_of_8192_characters_verifies_and_a_longer_one_is_refused(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str]
) -> None:
    """The bound is on the characters of the token, so a token that is valid in every other way is refused over it."""
    size = (8_192 - len(padded(keys[0], 0))) * 3 // 4 - 8  # a character of a claim is 4/3 of one in the token
    while len(padded(keys[0], size + 1)) <= 8_192:
        size += 1
    within, over = padded(keys[0], size), padded(keys[0], size + 1)
    assert 8_190 <= len(within) <= 8_192 < len(over)  # one more character adds one or two to the token
    assert verifier.verify(within).identity.external_user_id == "user_123"
    refused(verifier, over)
    refused(verifier, padded(keys[0], 9_000))


@pytest.mark.parametrize(
    "raw",
    named(
        {
            "not a token": "not.a.jwt",
            "one part": "x",
            "four parts": "a.b.c.d",
            "dots only": "..",
            "an empty object as header and as payload": "e30.e30.",
            "a list as header": "W10.e30.",
            "null as header": "bnVsbA.e30.",
            "too long and not a token": "x" * 9_000,
        }
    ),
)
def test_garbage_is_refused(verifier: ClerkAccessTokenVerifier, raw: str) -> None:
    refused(verifier, raw)


@pytest.mark.parametrize(
    ("alg", "secret"),
    [
        pytest.param("HS256", "test_only-shared-secret-of-sufficient-length-0123456789", id="HS256"),
        pytest.param("none", "", id="none"),
    ],
)
def test_an_unsigned_or_mac_signed_token_is_refused(verifier: ClerkAccessTokenVerifier, alg: str, secret: str) -> None:
    refused(verifier, token(secret, alg=alg))


@pytest.mark.parametrize("algorithm", ["HS256", "HS384", "HS512"])
def test_a_token_macd_with_the_configured_public_key_is_refused(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str], algorithm: str
) -> None:
    """AUTH-02: the classic algorithm confusion, against the verifier that holds the key as a PEM."""
    refused(verifier, hmac_signed_with(keys[1], algorithm))


@pytest.mark.parametrize("alg", ["RS384", "RS512", "PS256"])
def test_a_token_signed_with_the_right_key_and_another_algorithm_is_refused(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str], alg: str
) -> None:
    """AUTH-02: the algorithm is pinned to RS256, so a signature that is valid under another one does not pass."""
    refused(verifier, token(keys[0], alg=alg))


@pytest.mark.parametrize("typ", ["at+jwt", "application/at+jwt"])
def test_an_access_token_type_is_accepted_in_either_form(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str], typ: str
) -> None:
    """RFC 9068 §2.1: ``at+jwt``, or the same with ``application/`` before it."""
    assert verifier.verify(token(keys[0], typ=typ)).identity.external_user_id == "user_123"


@pytest.mark.parametrize("typ", ["AT+JWT", "At+Jwt", "at+JWT", "Application/AT+JWT", "APPLICATION/at+jwt"])
def test_an_access_token_type_in_another_case_is_refused(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str], typ: str
) -> None:
    """RFC 7515 §4.1.9 calls a media type case-insensitive, so the RFC would accept these. ``@clerk/backend`` compares
    ``typ`` exactly and Clerk writes it in lower case, so the stricter reading is taken: a token Clerk did not shape is
    refused rather than read."""
    refused(verifier, token(keys[0], typ=typ))


@pytest.mark.parametrize(
    "typ",
    named(
        {
            "missing": None,
            "a session token's JWT": "JWT",
            "jwt in lower case": "jwt",
            "another type that ends alike": "xat+jwt",
            "a longer type": "at+jwt+",
            "a trailing space": "at+jwt ",
            "a leading space": " at+jwt",
            "a parameter": "application/at+jwt; charset=utf-8",
            "only part of the prefix": "application/jwt",
            "another media type": "at+jws",
            "a number": 5,
            "a list": ["at+jwt"],
            "an object": {"typ": "at+jwt"},
            "a boolean": True,
        }
    ),
)
def test_a_token_of_any_other_type_is_refused(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str], typ: Any
) -> None:
    refused(verifier, token(keys[0], typ=typ))


@pytest.mark.parametrize(
    "extra",
    named(
        {
            "alone": {},
            "with the audience and a client_id": {"aud": RESOURCE, "client_id": "client_123"},
        }
    ),
)
def test_a_session_token_is_refused(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str], extra: dict[str, Any]
) -> None:
    """Clerk's session token: ``typ`` JWT, an ``azp`` and a ``sid``, the issuer, and no ``aud``. Even with the claims an
    access token needs, it is not one: no session token may act as an agent."""
    now = int(time.time())
    session = {
        "sub": "user_123",
        "iss": ISSUER,
        "azp": "http://localhost:3000",
        "sid": "sess_1",
        "iat": now,
        "nbf": now - 5,
        "exp": now + 60,
    }
    # PyJWT writes ``typ``: ``JWT``; the header names Clerk's session category, as a session token's does (AUTH-01).
    refused(verifier, jwt.encode(session | extra, keys[0], algorithm="RS256", headers={"cat": "cl_B7d4PD111AAA"}))


# -- The key ---------------------------------------------------------------------------------------


def test_a_token_signed_by_another_key_is_refused(verifier: ClerkAccessTokenVerifier, other_key: Any) -> None:
    refused(verifier, token(other_key))


def test_a_token_signed_by_another_key_is_refused_under_a_published_key_id(
    keys: tuple[Any, str], other_key: Any
) -> None:
    verifier = key_set_verifier(Published(jwk(keys[0], "kid1")))
    refused(verifier, token(other_key, kid="kid1"))


def test_a_payload_swapped_after_signing_is_refused(verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str]) -> None:
    """The signature covers the claims: those of another valid token, under this one's signature, do not verify."""
    header, _, signature = token(keys[0]).split(".")
    escalated = token(keys[0], scp=["project:read", "project:write"]).split(".")[1]
    refused(verifier, f"{header}.{escalated}.{signature}")


@pytest.mark.parametrize("kid", [None, ""], ids=["no key ID", "an empty key ID"])
def test_a_token_without_a_key_id_is_refused_when_the_key_comes_from_a_key_set(keys: tuple[Any, str], kid: Any) -> None:
    published = Published(jwk(keys[0], "kid1"))
    refused(key_set_verifier(published), token(keys[0], kid=kid))
    assert published.fetches == 0


def test_a_key_id_the_key_set_lacks_is_refused(keys: tuple[Any, str]) -> None:
    refused(key_set_verifier(Published(jwk(keys[0], "kid1"))), token(keys[0], kid="unknown"))


def test_a_token_that_fails_the_header_checks_costs_no_key_set_fetch(keys: tuple[Any, str]) -> None:
    """A flood of tokens no key could verify, by type or by algorithm, cannot become a flood of fetches."""
    published = Published(jwk(keys[0], "kid1"))
    verifier = key_set_verifier(published)
    refused(verifier, token(keys[0], kid="kid1", typ=None))
    refused(verifier, token(keys[0], kid="kid1", typ="JWT"))
    refused(verifier, token(keys[0], kid="kid1", alg="RS512"))
    refused(verifier, hmac_signed_with(keys[1], "HS256", kid="kid1"))
    assert published.fetches == 0


def test_an_unreadable_key_set_is_an_outage_and_not_a_refusal(keys: tuple[Any, str]) -> None:
    """As for sessions, a key set that cannot be read is 503, so a client does not take it for a bad token."""
    published = Published(jwk(keys[0], "kid1"))
    published.error = httpx.ConnectError("down")
    with pytest.raises(DependencyUnavailableError):
        key_set_verifier(published).verify(token(keys[0], kid="kid1"))


# -- The standard claims ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "iss",
    named(
        {
            "another issuer": "https://evil.example",
            "the issuer with a trailing slash": ISSUER + "/",
            "the issuer in upper case": ISSUER.upper(),
            "empty": "",
            "a number": 5,
            "a list of the issuer": [ISSUER],
        }
    ),
)
def test_a_token_of_another_issuer_is_refused(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str], iss: Any
) -> None:
    refused(verifier, token(keys[0], iss=iss))


@pytest.mark.parametrize("claim", ["exp", "iat", "sub", "iss", "aud"])
def test_a_token_without_a_required_claim_is_refused(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str], claim: str
) -> None:
    """AUTH-01: a token says when it expires, when it was issued, by whom, for whom, and for what. One that never
    expires, or names no audience, is not accepted; nor is one with a null instead (a time that is null is no number)."""
    refused(verifier, token(keys[0], **{claim: ABSENT}))
    refused(verifier, token(keys[0], **{claim: None}))


@pytest.mark.parametrize(
    "timing",
    [
        # Issued a minute before it expired: an expiry at or before the issue time is refused for that instead.
        pytest.param(lambda now: {"iat": now - 90, "exp": now - 30}, id="expired 30 s ago"),
        pytest.param(lambda now: {"nbf": now + 30}, id="valid from 30 s ahead"),
        pytest.param(lambda now: {"iat": now + 30}, id="issued 30 s ahead"),
    ],
)
def test_a_token_outside_the_clock_skew_is_refused(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str], timing: Callable[[int], dict[str, Any]]
) -> None:
    """AUTH-01: the skew is a few seconds (5), not the half minute a wider tolerance would accept."""
    refused(verifier, token(keys[0], **timing(int(time.time()))))


def test_a_token_a_second_off_is_within_the_clock_skew(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str]
) -> None:
    """A token that expires this second, or starts a second ahead, verifies. Two tokens, each with an expiry after its
    issue time: one with both would expire before it is issued, which is refused for that."""
    now = int(time.time())
    assert verifier.verify(token(keys[0], iat=now - 60, exp=now)).identity.external_user_id == "user_123"
    assert verifier.verify(token(keys[0], nbf=now + 1, iat=now + 1)).identity.external_user_id == "user_123"


# -- The time claims' type and order (AUTH-01, decided by the owner on 2026-12-16) -----------------

# Values of a time claim that are no JSON number, each made from the number it replaces. PyJWT reads a time with
# `int()`, so it would take the string of a time for that time and `true` for a second past 1970; it reads a null
# `exp` or `iat` as a missing claim. Python's JSON reader also takes NaN and Infinity, which are no JSON numbers.
NO_JSON_NUMBER: dict[str, Callable[[int], Any]] = {
    "a numeric string": str,
    "true": lambda _time: True,
    "null": lambda _time: None,
    "NaN": lambda _time: math.nan,
    "Infinity": lambda _time: math.inf,
}


@pytest.mark.parametrize("claim", ["exp", "iat", "nbf"])
@pytest.mark.parametrize("shape", list(NO_JSON_NUMBER))
def test_a_time_claim_that_is_no_json_number_is_refused_and_logged(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str], caplog: pytest.LogCaptureFixture, claim: str, shape: str
) -> None:
    """`exp`, `iat` and `nbf`, where present, are JSON numbers, as @clerk/backend requires them to be, and the verifier
    checks their type before PyJWT reads them. The control, the same times as numbers, verifies; the refusal logs the
    cause, since the issuer signed the token."""
    now = int(time.time())
    times = {"iat": now, "nbf": now - 5, "exp": now + 60}
    assert verifier.verify(token(keys[0], **times)).identity.external_user_id == "user_123"
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        refused(verifier, token(keys[0], **{**times, claim: NO_JSON_NUMBER[shape](times[claim])}))
    assert logged_causes(caplog) == ["time_claim_malformed"]


@pytest.mark.parametrize(
    "times",
    named(
        {
            "expires as it is issued": lambda now: {"iat": now, "exp": now},
            "expires a second before it is issued": lambda now: {"iat": now + 1, "exp": now},
            "expires a fraction of a second before": lambda now: {"iat": now + 0.5, "exp": now + 0.25},
        }
    ),
)
def test_a_token_that_expires_at_or_before_its_issue_time_is_refused_and_logged(
    verifier: ClerkAccessTokenVerifier,
    keys: tuple[Any, str],
    caplog: pytest.LogCaptureFixture,
    times: Callable[[int], dict[str, Any]],
) -> None:
    """A token is valid from its `iat` until its `exp`, so one whose `exp` is not after its `iat` never was, though each
    time on its own is within the skew, and its lifetime (none) is within the ceiling. The times are compared as
    written, fractions included."""
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        refused(verifier, token(keys[0], **times(int(time.time()))))
    assert logged_causes(caplog) == ["lifetime_not_positive"]


@pytest.mark.parametrize(
    "times",
    named(
        {
            "a second after": lambda now: {"iat": now, "exp": now + 1},
            "a fraction of a second after": lambda now: {"iat": now + 0.25, "exp": now + 0.5},
        }
    ),
)
def test_a_token_that_expires_after_its_issue_time_verifies(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str], times: Callable[[int], dict[str, Any]]
) -> None:
    """The control: the shortest lifetimes still verify."""
    assert verifier.verify(token(keys[0], **times(int(time.time())))).identity.external_user_id == "user_123"


@pytest.mark.parametrize(
    ("overrides", "cause"),
    [
        pytest.param({"aud": OTHER_RESOURCE}, "audience_mismatch", id="another audience"),
        pytest.param({"sub": "mch_abc"}, "lifetime_not_positive", id="a machine"),
        pytest.param({"client_id": ABSENT}, "lifetime_not_positive", id="no client_id"),
    ],
)
def test_the_lifetime_is_looked_at_once_the_audience_verifies_and_before_the_other_claims(
    verifier: ClerkAccessTokenVerifier,
    keys: tuple[Any, str],
    caplog: pytest.LogCaptureFixture,
    overrides: dict[str, Any],
    cause: str,
) -> None:
    """Where `exp` after `iat` is checked (adopted by delegation on 2026-12-16): once the audience names this resource,
    and before the lifetime ceiling and the claims after it. A token that expires as it is issued and also names
    another resource is logged for its audience; one that also breaks a later rule is logged for its lifetime. No token
    breaks the ceiling as well: a lifetime that is not positive is within any ceiling."""
    now = int(time.time())
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        refused(verifier, token(keys[0], **{"iat": now, "exp": now, **overrides}))
    assert logged_causes(caplog) == [cause]


# -- The lifetime (decided by the owner on 2026-12-12, DEC-016) ------------------------------------


def lived(key: Any, seconds: int, *, issued_ago: int = 10, **overrides: Any) -> str:
    """A valid token issued ``issued_ago`` seconds ago that lives ``seconds`` in all (``exp`` minus ``iat``)."""
    iat = int(time.time()) - issued_ago
    return token(key, iat=iat, exp=iat + seconds, **overrides)


def test_a_token_that_lives_exactly_the_ceiling_verifies_and_one_second_more_is_refused(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str]
) -> None:
    """A day by default, Clerk's documented lifetime: a revoked grant, or a user deleted or banned since, is refused
    at the latest a day after the token was issued, however late the issuer sets its expiry."""
    assert verifier.verify(lived(keys[0], DAY)).identity.external_user_id == "user_123"
    refused(verifier, lived(keys[0], DAY + 1))
    refused(verifier, lived(keys[0], 365 * DAY))


def test_the_ceiling_is_the_configured_one(keys: tuple[Any, str]) -> None:
    hour = ClerkAccessTokenVerifier(
        issuer=ISSUER, resource=RESOURCE, max_lifetime_seconds=3_600, jwt_public_key=keys[1]
    )
    assert hour.verify(lived(keys[0], 3_600)).identity.external_user_id == "user_123"
    refused(hour, lived(keys[0], 3_601))
    refused(hour, lived(keys[0], DAY))  # a token Clerk issues for a day, under a ceiling of an hour


def test_the_ceiling_bounds_the_whole_lifetime_not_what_is_left_of_it(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str]
) -> None:
    """Issued a day ago and still valid for a minute: it has lived longer than any token may, so it is refused."""
    refused(verifier, lived(keys[0], DAY + 60, issued_ago=DAY))
    assert verifier.verify(lived(keys[0], DAY, issued_ago=DAY - 60)).identity.external_user_id == "user_123"


@pytest.mark.parametrize(
    "iat",
    named({"missing": ABSENT, "null": None, "a boolean, read as 1970": True, "no number": "yesterday"}),
)
def test_a_token_whose_issue_time_is_missing_or_unreadable_is_refused(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str], iat: Any
) -> None:
    """``iat`` is required (AUTH-01), so a lifetime is always known. Without one, the ceiling could not be held."""
    refused(verifier, token(keys[0], iat=iat))


def test_the_lifetime_is_counted_in_the_whole_seconds_the_times_are_checked_in(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str]
) -> None:
    """A NumericDate may carry a fraction (RFC 7519 §2). PyJWT checks ``iat`` and ``exp`` in whole seconds (``int()``),
    so a token is accepted from the second of its ``iat`` to the second of its ``exp``: that span is the one bounded."""
    issued = int(time.time()) - 10
    # 86400.8 s apart, but accepted for a day: from the second it was issued in to the second it expires in.
    within = token(keys[0], iat=issued + 0.1, exp=issued + DAY + 0.9)
    assert verifier.verify(within).identity.external_user_id == "user_123"
    refused(verifier, token(keys[0], iat=issued + 0.9, exp=issued + DAY + 1.1))  # a day and a second, so counted


def test_a_lifetime_that_cannot_be_read_refuses_the_token(
    verifier: ClerkAccessTokenVerifier,
    keys: tuple[Any, str],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """PyJWT has read both times before the ceiling is checked, so with the PyJWT this API locks, every lifetime can
    be read. Should a release let through a time it cannot read, the ceiling refuses the token, never lets it past."""
    assert _lifetime({"iat": 40, "exp": 100}) == 60
    unreadable = [{}, {"exp": 100}, {"iat": 40, "exp": "soon"}, {"iat": [40], "exp": 100}, {"iat": 40, "exp": math.inf}]
    assert [_lifetime(times) for times in unreadable] == [None] * len(unreadable)
    monkeypatch.setattr(clerk_access_tokens, "_lifetime", lambda _claims: None)
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        refused(verifier, token(keys[0]))
    assert logged_causes(caplog) == ["lifetime_exceeded"]


@pytest.mark.parametrize(
    ("audience", "cause"),
    [
        pytest.param(RESOURCE, "lifetime_exceeded", id="for this resource"),
        # The audience is checked first: the operator of a resource configured differently from Clerk's is told so,
        # not that the tokens issued for another resource live too long.
        pytest.param(OTHER_RESOURCE, "audience_mismatch", id="for another resource"),
    ],
)
def test_a_token_that_lives_longer_than_the_ceiling_logs_why(
    verifier: ClerkAccessTokenVerifier,
    keys: tuple[Any, str],
    caplog: pytest.LogCaptureFixture,
    audience: str,
    cause: str,
) -> None:
    """The issuer signed it, so the operator's log says which rule refused it: a lifetime longer than Clerk's own
    means Clerk issues longer tokens than this API accepts (MCP_ACCESS_TOKEN_MAX_LIFETIME_SECONDS)."""
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        refused(verifier, lived(keys[0], DAY + 1, aud=audience))
    [record] = [record for record in caplog.records if record.name == LOGGER]
    assert (record.levelno, record.getMessage(), getattr(record, "cause", None)) == (logging.WARNING, REFUSAL, cause)


# -- The audience ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "aud",
    named(
        {
            "missing": ABSENT,
            "null": None,
            "another path": "https://app.example.com/api/v1/other",
            "a longer path": "https://app.example.com/api/v1/mcp/extra",
            "a shorter path": "https://app.example.com/api/v1",
            "the path in another case": "https://app.example.com/API/V1/MCP",
            "another host": "https://evil.example/api/v1/mcp",
            "a host that only starts with ours": "https://app.example.com.evil.example/api/v1/mcp",
            "a subdomain": "https://sub.app.example.com/api/v1/mcp",
            "another port": "https://app.example.com:8443/api/v1/mcp",
            "another scheme": "http://app.example.com/api/v1/mcp",
            "the issuer": ISSUER,
            "no URL": "app.example.com/api/v1/mcp",
            "a URL with a bad port": "https://app.example.com:99999/api/v1/mcp",
            "a URL with credentials": "https://user:secret@app.example.com/api/v1/mcp",
            "empty": "",
            "another resource in a list": [OTHER_RESOURCE],
            "other resources in a list": [OTHER_RESOURCE, "https://app.example.com/api/v1/other"],
            "an empty list": [],
            "a number": 7,
            "a boolean": True,
            "an object": {"id": RESOURCE},
            "a number in a list": [7],
            "the resource and a number": [RESOURCE, 7],
            "the resource and a null": [RESOURCE, None],
            "the resource and a list": [RESOURCE, [RESOURCE]],
            "the resource among eleven": [*[OTHER_RESOURCE] * 10, RESOURCE],
            "the resource ten times and one more": [RESOURCE] * 11,
            # urlsplit drops or keeps these, so each would read as the resource if it were not refused first (DEC-016:
            # canonical_resource takes only the characters RFC 3986 allows, and no query or fragment).
            "the resource and a newline": RESOURCE + "\n",
            "the resource and a carriage return and a newline": RESOURCE + "\r\n",
            "a space and the resource": " " + RESOURCE,
            "the resource with a tab in its host": RESOURCE.replace("app.example", "app.exa\tmple"),
            "a NUL and the resource": "\x00" + RESOURCE,
            "the resource and a no-break space": RESOURCE + "\u00a0",
            "the resource and a quote": RESOURCE + '"',
            "the resource and an empty query": RESOURCE + "?",
            "the resource and a fragment": RESOURCE + "#top",
            "the resource and a percent sign": RESOURCE + "%",
            "the resource and a newline in a list": [RESOURCE + "\n"],
            # Only a trailing "/" is erased; any other character at the end names another resource.
            "the resource and a tilde": RESOURCE + "~",
            "the resource, a tilde and a slash": RESOURCE + "~/",
            "the resource, a slash and a tilde": RESOURCE + "/~",
            "the resource and a dot": RESOURCE + ".",
            "the resource and an underscore": RESOURCE + "_",
            "the resource and a hyphen": RESOURCE + "-",
        }
    ),
)
def test_a_token_issued_for_another_audience_or_none_is_refused(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str], aud: Any
) -> None:
    """RFC 8707 and the MCP authorization rule: a server accepts only tokens issued for it, and never reads an
    audience it does not understand as its own."""
    refused(verifier, token(keys[0], aud=aud))


# -- The subject -----------------------------------------------------------------------------------


@pytest.mark.parametrize("sub", ["user_1", "user_2Abc9XyZ", "user_" + "a" * 64])
def test_a_clerk_user_id_is_a_subject(verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str], sub: str) -> None:
    assert verifier.verify(token(keys[0], sub=sub)).identity.external_user_id == sub


@pytest.mark.parametrize(
    "sub",
    named(
        {
            "a machine": "mch_abc",
            "empty": "",
            "nothing after the prefix": "user_",
            "65 characters after the prefix": "user_" + "a" * 65,
            "a hyphen": "user_a-b",
            "an underscore": "user_ab_cd",
            "the prefix in upper case": "User_abc",
            "an organization ID": "org_abc",
            "no prefix": "abc",
            "a trailing space": "user_abc ",
            "a leading space": " user_abc",
            "a trailing newline": "user_abc\n",
            "not ASCII letters": "user_é",
            "not ASCII digits": "user_١٢٣",
            "a number": 5,
            "a list": ["user_abc"],
            "an object": {"id": "user_abc"},
        }
    ),
)
def test_a_subject_that_is_no_clerk_user_id_is_refused(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str], sub: Any
) -> None:
    """The identity module provisions a user for any ID it is given, so a machine's subject, or any other string,
    must never reach it."""
    refused(verifier, token(keys[0], sub=sub))


# -- The client ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "client_id", ["c", "c" * 255, "https://client.example/metadata.json", "~!#$%&'()*+,-./:;<=>?@"]
)
def test_a_client_id_of_printable_characters_is_accepted(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str], client_id: str
) -> None:
    assert verifier.verify(token(keys[0], client_id=client_id)).client_id == client_id


@pytest.mark.parametrize(
    "client_id",
    named(
        {
            "missing": ABSENT,
            "null": None,
            "empty": "",
            "256 characters": "c" * 256,
            "a space": "client id",
            "a tab": "client\tid",
            "a newline": "client\nid",
            "a null character": "client\x00id",
            "a delete character": "client\x7fid",
            "not ASCII": "clïent",
            "a number": 5,
            "a list": ["client_123"],
            "a boolean": True,
        }
    ),
)
def test_a_client_id_that_is_missing_unprintable_or_out_of_bounds_is_refused(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str], client_id: Any
) -> None:
    refused(verifier, token(keys[0], client_id=client_id))


# -- The scopes ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "overrides",
    named(
        {
            "scp as a string": {"scp": "project:read"},
            "scp as an object": {"scp": {"project:read": True}},
            "scp as a number": {"scp": 5},
            "scp as a boolean": {"scp": True},
            "scp as null": {"scp": None},
            "scp with a number in it": {"scp": ["project:read", 5]},
            "scp with a null in it": {"scp": ["project:read", None]},
            "scp with a list in it": {"scp": [["project:read"]]},
            "a scope with a space": {"scp": ["project read"]},
            "a scope with a quote": {"scp": ['project"read']},
            "a scope with a backslash": {"scp": ["project\\read"]},
            "a scope with a tab": {"scp": ["project\tread"]},
            "a scope with a delete character": {"scp": ["project\x7fread"]},
            "a scope that is not ASCII": {"scp": ["projét"]},
            "an empty scope": {"scp": [""]},
            "65 scopes": {"scp": [f"scope{n}" for n in range(65)]},
            "65 times the same scope": {"scp": ["scope"] * 65},
            "a scope of 129 characters": {"scp": ["s" * 129]},
            "scp malformed, scope well formed": {"scp": "project:read", "scope": "project:read"},
            "scope as a list": {"scp": ABSENT, "scope": ["project:read"]},
            "scope as a number": {"scp": ABSENT, "scope": 5},
            "scope as null": {"scp": ABSENT, "scope": None},
            "scope with a quote": {"scp": ABSENT, "scope": 'project:read project"write'},
            "scope with a tab as separator": {"scp": ABSENT, "scope": "project:read\tproject:write"},
            "scope with a newline as separator": {"scp": ABSENT, "scope": "project:read\nproject:write"},
            "scope with 65 scopes": {"scp": ABSENT, "scope": " ".join(f"scope{n}" for n in range(65))},
            "scope with a scope of 129 characters": {"scp": ABSENT, "scope": "s" * 129},
        }
    ),
)
def test_scopes_that_are_malformed_or_out_of_bounds_refuse_the_whole_token(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str], overrides: dict[str, Any]
) -> None:
    """RFC 6749 §3.3 and the bounds of the agent tools: a scope dropped quietly would change what a client may do
    with the rest, so the token is refused instead."""
    refused(verifier, token(keys[0], **overrides))


def test_a_null_scp_is_not_read_as_absent_even_beside_a_well_formed_scope(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str]
) -> None:
    """``@clerk/backend`` reads ``scp ?? scope``, so it would take ``scope`` here. A token that says both that it has
    no scope list and that it has one is refused instead: the stricter reading, as for ``typ``."""
    refused(verifier, token(keys[0], scp=None, scope="project:read"))


# -- The organizations -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "granted_orgs",
    named(
        {
            "a string": "org_one",
            "an object": {"id": "org_one"},
            "a number": 5,
            "a boolean": True,
            "null": None,
            "21 IDs": [f"org_{n}" for n in range(21)],
            "21 objects": [{"id": f"org_{n}"} for n in range(21)],
            "21 entries that are no ID": ["junk"] * 21,
        }
    ),
)
def test_granted_orgs_that_are_no_list_or_too_long_refuse_the_token(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str], granted_orgs: Any
) -> None:
    """The bound counts the entries the token names, not the IDs that survive the filter."""
    refused(verifier, token(keys[0], granted_orgs=granted_orgs))


# -- The actor -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "act",
    [
        "garbage",
        7,
        True,
        [],
        ["user_staff"],
        {},
        {"sub": ""},
        {"sub": 5},
        {"sub": None},
        {"sub": "x" * 256},
        {"iss": "x"},
    ],
)
def test_a_malformed_act_claim_refuses_the_token(
    verifier: ClerkAccessTokenVerifier, keys: tuple[Any, str], act: Any
) -> None:
    """A token the verifier cannot interpret is not signed in; the response gives no reason (AUTH-03)."""
    refused(verifier, token(keys[0], act=act))


# -- No reason, and no token, in what comes out ----------------------------------------------------

CANARY = "canary-7f3a9c41d2"
CANARY_TOKENS: dict[str, Callable[[Any], str]] = {
    "garbage": lambda key: f"{CANARY}.{CANARY}.{CANARY}",
    "a wrong issuer": lambda key: token(key, iss=f"https://{CANARY}.example"),
    "another audience": lambda key: token(key, aud=f"https://{CANARY}.example/api/v1/mcp"),
    "a malformed subject": lambda key: token(key, sub=f"user_{CANARY}!"),
    "a malformed client id": lambda key: token(key, client_id=f"{CANARY} with spaces"),
    "a client id of a token that fails later": lambda key: token(key, client_id=CANARY, scp=[f"{CANARY} bad"]),
    "a malformed scope": lambda key: token(key, scp=[f"bad scope {CANARY}"]),
    "a malformed organization list": lambda key: token(key, granted_orgs=CANARY),
    "a malformed actor": lambda key: token(key, act={"sub": 5, "note": CANARY}),
    "a type that is no access token's": lambda key: token(key, typ=CANARY, client_id=CANARY),
}


@pytest.mark.parametrize("make", named(CANARY_TOKENS))
def test_no_part_of_a_refused_token_or_its_client_id_reaches_the_error_or_the_log(
    verifier: ClerkAccessTokenVerifier,
    keys: tuple[Any, str],
    caplog: pytest.LogCaptureFixture,
    make: Callable[[Any], str],
) -> None:
    raw = make(keys[0])
    secrets = [CANARY, *raw.split(".")]
    with caplog.at_level(logging.DEBUG), pytest.raises(AuthenticationError) as raised:
        verifier.verify(raw)
    error: BaseException | None = raised.value
    while error is not None:  # the error, and whatever it was raised from
        said = f"{error!s} {error!r} {getattr(error, 'public_message', '')}"
        assert not [secret for secret in secrets if secret in said]
        error = error.__cause__ or error.__context__
    assert not [secret for secret in secrets if secret in caplog.text]


# -- What the operator's log says ------------------------------------------------------------------

LOGGER = "app.modules.identity.adapters.clerk_access_tokens"
REFUSAL = "clerk_access_token_refused"


def logged_causes(caplog: pytest.LogCaptureFixture) -> list[Any]:
    return [getattr(record, "cause", None) for record in caplog.records if record.getMessage() == REFUSAL]


@pytest.mark.parametrize(
    ("overrides", "cause"),
    [
        pytest.param({"iss": "https://evil.example"}, "issuer_mismatch", id="another issuer"),
        pytest.param({"iss": 5}, "issuer_mismatch", id="an issuer that is no string"),
        pytest.param({"iat": ABSENT}, "claim_missing", id="no iat"),
        pytest.param({"aud": None}, "claim_missing", id="a null aud"),
        pytest.param({"aud": OTHER_RESOURCE}, "audience_mismatch", id="another audience"),
        pytest.param({"aud": [7]}, "audience_mismatch", id="an audience that is no URL"),
        pytest.param({"sub": "mch_abc"}, "subject_malformed", id="a machine"),
        pytest.param({"client_id": ABSENT}, "client_id_malformed", id="no client_id"),
        pytest.param({"scp": None}, "scope_malformed", id="a null scp"),
        pytest.param({"granted_orgs": None}, "organizations_malformed", id="a null granted_orgs"),
        pytest.param({"act": "garbage"}, "actor_malformed", id="a malformed act"),
    ],
)
def test_a_signed_token_that_is_refused_logs_the_rule_it_broke(
    verifier: ClerkAccessTokenVerifier,
    keys: tuple[Any, str],
    caplog: pytest.LogCaptureFixture,
    overrides: dict[str, Any],
    cause: str,
) -> None:
    """The response says nothing (AUTH-03), so the log does: an issuer or a resource that differs from Clerk's would
    otherwise refuse every call without a trace. A warning with the cause and nothing else of the token."""
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        refused(verifier, token(keys[0], **overrides))
    [record] = [record for record in caplog.records if record.name == LOGGER]
    assert (record.levelno, record.getMessage(), getattr(record, "cause", None)) == (logging.WARNING, REFUSAL, cause)


@pytest.mark.parametrize(
    "make",
    named(
        {
            "garbage": lambda keys: "not.a.jwt",
            "another key": lambda keys: rsa_signed_by_another_key(),
            "a MAC with the public key": lambda keys: hmac_signed_with(keys[1], "HS256"),
            "unsigned": lambda keys: token("", alg="none"),
            "another algorithm": lambda keys: token(keys[0], alg="RS512"),
            "a session token's type": lambda keys: token(keys[0], typ="JWT"),
            "no type": lambda keys: token(keys[0], typ=None),
            "expired": lambda keys: token(keys[0], iat=int(time.time()) - 90, exp=int(time.time()) - 30),
            "another key, and an expiry that is no number": lambda keys: token(
                rsa.generate_private_key(public_exponent=65537, key_size=2048), exp="soon"
            ),
            "not yet valid": lambda keys: token(keys[0], nbf=int(time.time()) + 30),
        }
    ),
)
def test_a_token_anyone_could_send_is_refused_without_a_log_line(
    verifier: ClerkAccessTokenVerifier,
    keys: tuple[Any, str],
    caplog: pytest.LogCaptureFixture,
    make: Callable[[tuple[Any, str]], str],
) -> None:
    """Only a token whose signature verified is logged, so an anonymous caller cannot write to the log. An expired
    token is signed, but expiry is routine and says nothing about the configuration."""
    raw = make(keys)
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        refused(verifier, raw)
    assert [record for record in caplog.records if record.name == LOGGER] == []


def rsa_signed_by_another_key() -> str:
    return token(rsa.generate_private_key(public_exponent=65537, key_size=2048))


def test_a_cause_is_logged_at_most_once_a_minute_and_does_not_hide_another(
    keys: tuple[Any, str], caplog: pytest.LogCaptureFixture
) -> None:
    """A client that repeats one mistake cannot flood the log, nor keep another cause out of it. The first refusal is
    logged whatever the clock reads, a monotonic clock that starts near zero included."""
    now = [0.0]
    verifier = ClerkAccessTokenVerifier(
        issuer=ISSUER, resource=RESOURCE, max_lifetime_seconds=DAY, jwt_public_key=keys[1], clock=lambda: now[0]
    )
    wrong_issuer, wrong_audience = token(keys[0], iss="https://evil.example"), token(keys[0], aud=OTHER_RESOURCE)
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        for _ in range(3):
            refused(verifier, wrong_issuer)
        now[0] += 59.9
        refused(verifier, wrong_issuer)
        refused(verifier, wrong_audience)
        now[0] += 0.1
        refused(verifier, wrong_issuer)
        refused(verifier, wrong_audience)
    assert logged_causes(caplog) == ["issuer_mismatch", "audience_mismatch", "issuer_mismatch"]
