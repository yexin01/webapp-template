"""Server-side session-token verification (AUTH-01 to AUTH-04, NT-11).

Tokens are signed with a throwaway RSA key generated per test session; the
verifier is the production ``ClerkTokenVerifier`` configured with that key.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import math
import threading
import time
from collections.abc import Callable
from functools import partial
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from jwt.algorithms import ECAlgorithm, RSAAlgorithm

from app.kernel.errors import AuthenticationError, DependencyUnavailableError
from app.kernel.infrastructure.db import REQUEST_THREADS
from app.modules.identity.adapters import clerk
from app.modules.identity.adapters.clerk import ClerkTokenVerifier, JwksKeySet
from app.modules.identity.domain import is_valid_external_user_id
from app.modules.identity.module import _verifier
from tests.conftest import make_settings
from tests.promptness import fastest
from tests.unit.test_config import pk

ISSUER = "https://example-app.clerk.accounts.dev"
ORIGIN = "http://localhost:3000"
JWKS_URL = f"{ISSUER}/.well-known/jwks.json"
# The `cat` header of a Clerk session token: every one carries it (AUTH-01). Written out here, not read from the code
# under test.
SESSION_CATEGORY = "cl_B7d4PD111AAA"


@pytest.fixture(scope="module")
def keys() -> tuple[Any, str]:
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_pem = (
        private.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )
    return private, public_pem


@pytest.fixture
def verifier(keys: tuple[Any, str]) -> ClerkTokenVerifier:
    return ClerkTokenVerifier(issuer=ISSUER, authorized_parties=[ORIGIN], jwt_public_key=keys[1])


def claims_of(**overrides: Any) -> dict[str, Any]:
    """The claims of a session token that verifies; a claim overridden with None is left out."""
    now = int(time.time())
    claims = {
        "sub": "user_123",
        "iss": ISSUER,
        "azp": ORIGIN,
        "iat": now,
        "nbf": now - 5,
        "exp": now + 60,
        "sid": "sess_1",
    }
    claims.update(overrides)
    return {k: v for k, v in claims.items() if v is not None}


def token(private: Any, kid: str | None = None, headers: dict[str, Any] | None = None, **overrides: Any) -> str:
    """A session token, whose header names the session category as Clerk's do. PyJWT writes the header's `typ` (JWT)
    itself: ``headers={"typ": None}`` leaves it out, ``{"cat": None}`` leaves the category out too (PyJWT would write
    a null; ``signed`` writes one), and ``{"cat": ...}`` names another."""
    header = {"cat": SESSION_CATEGORY, **({"kid": kid} if kid else {}), **(headers or {})}
    if header["cat"] is None:
        del header["cat"]
    return jwt.encode(claims_of(**overrides), private, algorithm="RS256", headers=header)


def signed(private: Any, header: dict[str, Any], claims: dict[str, Any]) -> str:
    """A token with exactly this header: for one PyJWT will not write (a `typ` that is null or empty), and for a token
    and its control that differ in one header field and nothing else."""

    def part(data: dict[str, Any]) -> bytes:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=")

    signing_input = part(header) + b"." + part(claims)
    signature = private.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    return (signing_input + b"." + base64.urlsafe_b64encode(signature).rstrip(b"=")).decode()


def test_valid_token(verifier: ClerkTokenVerifier, keys: tuple[Any, str]) -> None:
    identity = verifier.verify(token(keys[0]))
    assert identity.external_user_id == "user_123"
    assert identity.session_id == "sess_1"
    assert identity.active_org_id is None


@pytest.mark.parametrize(
    "overrides",
    [
        lambda now: {"iat": now - 180, "exp": now - 120},  # expired
        lambda now: {"iss": "https://evil.example"},  # wrong issuer
        lambda now: {"azp": "https://evil.example"},  # wrong authorized party
        lambda now: {"azp": None},  # missing authorized party
        lambda now: {"sub": None},  # missing subject
        lambda now: {"nbf": now + 600},  # not yet valid
    ],
    ids=["expired", "wrong issuer", "wrong authorized party", "no authorized party", "no subject", "not yet valid"],
)
def test_rejected_claims(
    verifier: ClerkTokenVerifier, keys: tuple[Any, str], overrides: Callable[[int], dict[str, Any]]
) -> None:
    """The times are taken when the token is made: one fixed at collection would become valid minutes later."""
    with pytest.raises(AuthenticationError):
        verifier.verify(token(keys[0], **overrides(int(time.time()))))


@pytest.mark.parametrize("claim", ["exp", "iat", "iss"])
def test_a_token_without_a_required_claim_is_refused(
    verifier: ClerkTokenVerifier, keys: tuple[Any, str], claim: str
) -> None:
    """AUTH-01: a token says when it expires, when it was issued and by whom. One without an expiry would never end."""
    with pytest.raises(AuthenticationError):
        verifier.verify(token(keys[0], **{claim: None}))


def expired(seconds_ago: int, now: int) -> dict[str, int]:
    """The times of a token that expired ``seconds_ago`` and was issued a minute before that: an expiry after the issue
    time, so the expiry alone refuses it (one at or before it is refused for that, decided by the owner on 2026-12-16)."""
    return {"iat": now - seconds_ago - 60, "nbf": now - seconds_ago - 60, "exp": now - seconds_ago}


@pytest.mark.parametrize(
    "timing",
    [
        pytest.param(partial(expired, 30), id="expired 30 s ago"),
        pytest.param(lambda now: {"nbf": now + 30}, id="valid from 30 s ahead"),
        pytest.param(lambda now: {"iat": now + 30, "nbf": None}, id="issued 30 s ahead"),
        # At and just past the 5 s skew. `now` is in whole seconds, so the wall clock at the check can be up to a second
        # ahead of it, and a token 6 s ahead could then pass: a refusal is asserted from 7 s ahead. One that expired is
        # refused from 5 s past (the library treats `exp` as exclusive): time only makes it more expired.
        pytest.param(partial(expired, 5), id="expired 5 s ago"),
        pytest.param(partial(expired, 6), id="expired 6 s ago"),
        pytest.param(lambda now: {"nbf": now + 7}, id="valid from 7 s ahead"),
        pytest.param(lambda now: {"iat": now + 7, "nbf": None}, id="issued 7 s ahead"),
    ],
)
def test_a_token_outside_the_clock_skew_is_refused(
    verifier: ClerkTokenVerifier, keys: tuple[Any, str], timing: Callable[[int], dict[str, Any]]
) -> None:
    """AUTH-01: the skew is a few seconds (5), not the half minute a wider tolerance would accept."""
    with pytest.raises(AuthenticationError):
        verifier.verify(token(keys[0], **timing(int(time.time()))))


def test_a_token_a_second_off_is_within_the_clock_skew(verifier: ClerkTokenVerifier, keys: tuple[Any, str]) -> None:
    """Instances' clocks differ by a little: a token that expires this second (so it expired up to a second ago), or
    starts a second ahead, still verifies. Little margin is spent on the wall clock: the skew is 5 s. Two tokens, each
    with an expiry after its issue time: one with both would expire before it is issued, which is refused for that."""
    now = int(time.time())
    assert verifier.verify(token(keys[0], **expired(0, now))).external_user_id == "user_123"
    assert verifier.verify(token(keys[0], iat=now + 1, nbf=now + 1, exp=now + 60)).external_user_id == "user_123"


@pytest.mark.parametrize(
    "timing",
    [
        pytest.param(lambda now: {"nbf": now + 5}, id="valid from 5 s ahead"),
        pytest.param(lambda now: {"iat": now + 5, "nbf": None}, id="issued 5 s ahead"),
        pytest.param(partial(expired, 3), id="expired 3 s ago"),
    ],
)
def test_a_token_a_few_seconds_off_is_within_the_clock_skew(
    verifier: ClerkTokenVerifier, keys: tuple[Any, str], timing: Callable[[int], dict[str, Any]]
) -> None:
    """The skew is 5 s, so a token that starts or was issued up to 5 s ahead verifies. Time only passes between making
    the token and checking it, so one that is ahead of the clock only gets more valid, and one that expired is given
    a second to spare (3 s past, not 4): none of these depends on where in the second the test runs."""
    assert verifier.verify(token(keys[0], **timing(int(time.time())))).external_user_id == "user_123"


# -- The time claims' type and order (AUTH-01, decided by the owner on 2026-12-16) -------------------------------

SESSION_HEADER = {"alg": "RS256", "typ": "JWT", "cat": SESSION_CATEGORY}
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
def test_a_time_claim_that_is_no_json_number_is_refused(
    verifier: ClerkTokenVerifier, keys: tuple[Any, str], caplog: pytest.LogCaptureFixture, claim: str, shape: str
) -> None:
    """`exp`, `iat` and `nbf`, where present, are JSON numbers, as @clerk/backend requires them to be, and the verifier
    checks their type before PyJWT reads them. The control, the same claims with the number, verifies. The refusal is
    the one error (AUTH-03), and the log names the cause, since the issuer signed the token."""
    claims = claims_of()
    assert verifier.verify(signed(keys[0], SESSION_HEADER, claims)).external_user_id == "user_123"
    malformed = {**claims, claim: NO_JSON_NUMBER[shape](claims[claim])}
    with caplog.at_level(logging.WARNING, logger=clerk.logger.name), pytest.raises(AuthenticationError) as raised:
        verifier.verify(signed(keys[0], SESSION_HEADER, malformed))
    assert raised.value.public_message == AuthenticationError.default_message
    assert refusal_causes(caplog) == ["time_claim_malformed"]


def test_a_time_claim_with_a_fraction_is_a_number(verifier: ClerkTokenVerifier, keys: tuple[Any, str]) -> None:
    """A NumericDate may carry a fraction (RFC 7519 §2): a JSON number, whole or not, is a time."""
    now = time.time()
    assert verifier.verify(token(keys[0], iat=now - 0.5, nbf=now - 5.5, exp=now + 59.5)).external_user_id == "user_123"


def test_the_type_of_a_time_claim_is_looked_at_only_once_the_signature_verifies(
    verifier: ClerkTokenVerifier, keys: tuple[Any, str], caplog: pytest.LogCaptureFixture
) -> None:
    """No one without a key can make the API log: a token another key signed, whose expiry is no number, is refused as
    any such token is, without a line."""
    another_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with caplog.at_level(logging.WARNING, logger=clerk.logger.name), pytest.raises(AuthenticationError):
        verifier.verify(signed(another_key, SESSION_HEADER, {**claims_of(), "exp": "soon"}))
    assert class_records(caplog) == []


@pytest.mark.parametrize(
    "times",
    [
        pytest.param(lambda now: {"iat": now, "nbf": now, "exp": now}, id="expires as it is issued"),
        pytest.param(lambda now: {"iat": now + 1, "exp": now}, id="expires a second before it is issued"),
        pytest.param(lambda now: {"iat": now + 0.5, "exp": now + 0.25}, id="expires a fraction of a second before"),
    ],
)
def test_a_token_that_expires_at_or_before_its_issue_time_is_refused(
    verifier: ClerkTokenVerifier,
    keys: tuple[Any, str],
    caplog: pytest.LogCaptureFixture,
    times: Callable[[int], dict[str, Any]],
) -> None:
    """A token is valid from its `iat` until its `exp`, so one whose `exp` is not after its `iat` never was, though each
    time on its own is within the skew. The times are compared as written, fractions included. The refusal is the one
    error (AUTH-03), and the log names the cause."""
    with caplog.at_level(logging.WARNING, logger=clerk.logger.name), pytest.raises(AuthenticationError) as raised:
        verifier.verify(token(keys[0], **times(int(time.time()))))
    assert raised.value.public_message == AuthenticationError.default_message
    assert refusal_causes(caplog) == ["lifetime_not_positive"]


@pytest.mark.parametrize(
    "times",
    [
        pytest.param(lambda now: {"iat": now, "exp": now + 1}, id="a second after"),
        pytest.param(lambda now: {"iat": now + 0.25, "exp": now + 0.5}, id="a fraction of a second after"),
    ],
)
def test_a_token_that_expires_after_its_issue_time_verifies(
    verifier: ClerkTokenVerifier, keys: tuple[Any, str], times: Callable[[int], dict[str, Any]]
) -> None:
    """The control: the shortest lifetimes still verify."""
    assert verifier.verify(token(keys[0], **times(int(time.time())))).external_user_id == "user_123"


@pytest.mark.parametrize(
    ("change", "logged"),
    [
        pytest.param({"azp": "https://evil.example"}, ("clerk_azp_refused", "azp_not_authorized"), id="an origin"),
        pytest.param({"headers": {"cat": None}}, ("clerk_token_refused", "lifetime_not_positive"), id="no category"),
        pytest.param({"sid": None}, ("clerk_token_refused", "lifetime_not_positive"), id="no session"),
    ],
)
def test_the_lifetime_is_looked_at_once_the_origin_is_listed_and_before_the_class(
    keys: tuple[Any, str], caplog: pytest.LogCaptureFixture, change: dict[str, Any], logged: tuple[str, str]
) -> None:
    """Where `exp` after `iat` is checked (adopted by delegation on 2026-12-16): once the origin is listed, and before
    the token's class. A token that expires as it is issued and also comes from an origin not listed is logged for its
    origin; one that also breaks a class rule is logged for its lifetime. A verifier of its own, so no timer hides a
    line."""
    now = int(time.time())
    verifier = ClerkTokenVerifier(issuer=ISSUER, authorized_parties=[ORIGIN], jwt_public_key=keys[1])
    with caplog.at_level(logging.WARNING, logger=clerk.logger.name), pytest.raises(AuthenticationError):
        verifier.verify(token(keys[0], **{"iat": now, "nbf": now - 5, "exp": now, **change}))
    refusals = ("clerk_azp_refused", "clerk_token_refused")
    assert [(r.message, vars(r)["cause"]) for r in caplog.records if r.message in refusals] == [logged]


AUDIENCE = "https://api.example.com"


@pytest.fixture
def audience_verifier(keys: tuple[Any, str]) -> ClerkTokenVerifier:
    return ClerkTokenVerifier(issuer=ISSUER, authorized_parties=[ORIGIN], jwt_public_key=keys[1], audience=AUDIENCE)


@pytest.mark.parametrize(
    "aud",
    [AUDIENCE, [AUDIENCE], ["https://other.example", AUDIENCE]],
    ids=["a string", "a list of one", "a list that includes it"],
)
def test_a_token_for_the_configured_audience_verifies(
    audience_verifier: ClerkTokenVerifier, keys: tuple[Any, str], aud: Any
) -> None:
    """AUTH-01: `aud` matches where configured, as a string or as a member of a list."""
    assert audience_verifier.verify(token(keys[0], aud=aud)).external_user_id == "user_123"


@pytest.mark.parametrize(
    "aud",
    [
        None,  # no aud claim at all
        "https://other.example",
        ["https://other.example"],
        [],
        "",
        AUDIENCE + "/",  # an exact match, not a prefix or a normalized form
        7,
        {"id": AUDIENCE},
        [7, None],
    ],
    ids=[
        "missing",
        "another",
        "another in a list",
        "empty list",
        "empty",
        "with a slash",
        "a number",
        "an object",
        "junk",
    ],
)
def test_a_token_for_another_audience_or_none_is_refused_when_one_is_configured(
    audience_verifier: ClerkTokenVerifier, keys: tuple[Any, str], aud: Any
) -> None:
    with pytest.raises(AuthenticationError) as raised:
        audience_verifier.verify(token(keys[0], aud=aud))
    assert raised.value.public_message == AuthenticationError.default_message  # the reason is not revealed (AUTH-03)


@pytest.mark.parametrize(
    "aud", [None, "https://anything.example", ["a", "b"], []], ids=["none", "string", "list", "empty"]
)
def test_without_a_configured_audience_the_aud_claim_is_not_checked(
    verifier: ClerkTokenVerifier, keys: tuple[Any, str], aud: Any
) -> None:
    """Unset (the default) changes nothing: tokens of a JWT template that carry an `aud` are as welcome as before."""
    assert verifier.verify(token(keys[0], aud=aud)).external_user_id == "user_123"


def test_the_configured_audience_reaches_the_verifier(keys: tuple[Any, str]) -> None:
    """CLERK_AUDIENCE, through the settings and the module's wiring, is what the verifier enforces."""
    settings = make_settings(
        clerk_publishable_key=pk("example-app.clerk.accounts.dev"),
        clerk_authorized_parties=ORIGIN,
        clerk_jwt_key=keys[1],
        clerk_audience=AUDIENCE,
    )
    configured = _verifier(settings)
    assert configured.verify(token(keys[0], aud=AUDIENCE)).external_user_id == "user_123"
    for aud in (None, "https://other.example"):
        with pytest.raises(AuthenticationError):
            configured.verify(token(keys[0], aud=aud))
    unset = _verifier(settings.model_copy(update={"clerk_audience": None}))
    assert unset.verify(token(keys[0], aud="https://other.example")).external_user_id == "user_123"


def azp_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.message == "clerk_azp_refused"]


def test_a_refused_origin_is_logged_with_its_cause_and_never_the_token(
    verifier: ClerkTokenVerifier, keys: tuple[Any, str], caplog: pytest.LogCaptureFixture
) -> None:
    """A preview's origin that CLERK_AUTHORIZED_PARTIES does not list is otherwise an anonymous 401."""
    jwt_value = token(keys[0], azp="https://my-app-git-feature-team.vercel.app")
    with caplog.at_level(logging.WARNING, logger=clerk.logger.name), pytest.raises(AuthenticationError):
        verifier.verify(jwt_value)
    [record] = azp_records(caplog)
    assert record.levelno == logging.WARNING
    assert record.cause == "azp_not_authorized"  # type: ignore[attr-defined]
    assert record.azp == "https://my-app-git-feature-team.vercel.app"  # type: ignore[attr-defined]
    for part in jwt_value.split("."):
        assert part not in caplog.text


def test_a_missing_origin_is_logged_with_its_cause(
    verifier: ClerkTokenVerifier, keys: tuple[Any, str], caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger=clerk.logger.name), pytest.raises(AuthenticationError):
        verifier.verify(token(keys[0], azp=None))
    [record] = azp_records(caplog)
    assert record.cause == "azp_missing"  # type: ignore[attr-defined]
    assert record.azp is None  # type: ignore[attr-defined]


def test_a_claim_that_is_no_origin_is_not_echoed(
    verifier: ClerkTokenVerifier, keys: tuple[Any, str], caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger=clerk.logger.name), pytest.raises(AuthenticationError):
        verifier.verify(token(keys[0], azp="https://x.example/\nforged log line"))
    [record] = azp_records(caplog)
    assert record.cause == "azp_not_authorized"  # type: ignore[attr-defined]
    assert record.azp is None  # type: ignore[attr-defined]


def test_refused_origins_are_logged_at_most_once_a_minute(
    verifier: ClerkTokenVerifier,
    keys: tuple[Any, str],
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [1_000.0]
    monkeypatch.setattr(clerk, "time", type("T", (), {"monotonic": staticmethod(lambda: now[0])}))
    with caplog.at_level(logging.WARNING, logger=clerk.logger.name):
        for _ in range(3):
            with pytest.raises(AuthenticationError):
                verifier.verify(token(keys[0], azp="https://evil.example"))
        assert len(azp_records(caplog)) == 1
        now[0] += 61
        with pytest.raises(AuthenticationError):
            verifier.verify(token(keys[0], azp="https://evil.example"))
        assert len(azp_records(caplog)) == 2


def test_an_accepted_origin_logs_nothing(
    verifier: ClerkTokenVerifier, keys: tuple[Any, str], caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger=clerk.logger.name):
        verifier.verify(token(keys[0]))
    assert azp_records(caplog) == []


@pytest.mark.parametrize(
    ("configured", "claimed"),
    [(ORIGIN, ORIGIN + "/"), (ORIGIN + "/", ORIGIN), (ORIGIN + "/", ORIGIN + "/")],
    ids=["a slash on the claim", "a slash on the configured origin", "a slash on both"],
)
def test_a_trailing_slash_on_an_origin_is_ignored(keys: tuple[Any, str], configured: str, claimed: str) -> None:
    """An origin is the same with or without a trailing slash, in CLERK_AUTHORIZED_PARTIES and in `azp`."""
    verifier = ClerkTokenVerifier(issuer=ISSUER, authorized_parties=[configured], jwt_public_key=keys[1])
    assert verifier.verify(token(keys[0], azp=claimed)).external_user_id == "user_123"


# -- Only a session token signs a user in (AUTH-01) ---------------------------------------------------------------
#
# The keys that sign a session token also sign a JWT template's tokens, machine (M2M) tokens and OAuth access tokens,
# and `azp` and `sub` can be set on any of them. In the header the rules are those of @clerk/backend 3.28's session
# path: `typ` is absent or JWT, and `cat` is the session category, so a token without one is refused (owner decision,
# 2026-12-12). In the claims there must be a `sid`, and a `sub` in the format of a user ID.


def class_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.message == "clerk_token_refused"]


def refusal_causes(caplog: pytest.LogCaptureFixture) -> list[object]:
    return [vars(r)["cause"] for r in class_records(caplog)]


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({"cat": SESSION_CATEGORY}, id="the session category"),
        pytest.param({"typ": None, "cat": SESSION_CATEGORY}, id="no type, the session category"),
        pytest.param({"typ": "JWT", "cat": SESSION_CATEGORY}, id="type JWT, the session category"),
    ],
)
def test_a_session_token_verifies_with_or_without_a_type(
    verifier: ClerkTokenVerifier, keys: tuple[Any, str], caplog: pytest.LogCaptureFixture, headers: dict[str, Any]
) -> None:
    """The session category is required; `typ` may be left out, as @clerk/backend allows."""
    with caplog.at_level(logging.WARNING, logger=clerk.logger.name):
        identity = verifier.verify(token(keys[0], headers=headers))
    assert (identity.external_user_id, identity.session_id) == ("user_123", "sess_1")
    assert class_records(caplog) == []


@pytest.mark.parametrize(
    "header",
    [
        pytest.param({"alg": "RS256", "typ": "JWT"}, id="type JWT"),
        pytest.param({"alg": "RS256"}, id="no type"),
        pytest.param({"alg": "RS256", "typ": "JWT", "kid": "ins_1"}, id="type JWT and a key ID"),
    ],
)
def test_a_session_token_without_a_category_is_refused(
    verifier: ClerkTokenVerifier, keys: tuple[Any, str], caplog: pytest.LogCaptureFixture, header: dict[str, Any]
) -> None:
    """AUTH-01, decided by the owner on 2026-12-12: a token whose header has no `cat` is no session token, as the web
    proxy's @clerk/backend 3.28 decides. Signed by the right key, with the right issuer, origin, user and session, it
    is refused like an invalid token, and the log names the missing category. The headers are written by hand, so
    nothing but the category differs from the control, which names it."""
    claims = claims_of()
    assert verifier.verify(signed(keys[0], {**header, "cat": SESSION_CATEGORY}, claims)).external_user_id == "user_123"
    with caplog.at_level(logging.WARNING, logger=clerk.logger.name), pytest.raises(AuthenticationError) as raised:
        verifier.verify(signed(keys[0], header, claims))
    assert raised.value.public_message == AuthenticationError.default_message  # the reason is not revealed (AUTH-03)
    assert refusal_causes(caplog) == ["token_category_missing"]


@pytest.mark.parametrize(
    ("headers", "cause"),
    [
        pytest.param({"cat": None}, "token_category_missing", id="no category"),
        pytest.param({"typ": None, "cat": None}, "token_category_missing", id="no type and no category"),
        pytest.param({"cat": "cl_B7d4PD333AAA"}, "token_category", id="a machine token's category"),
        pytest.param({"cat": "cl_B7d4PD222AAA"}, "token_category", id="a JWT template's category"),
        pytest.param({"cat": "cl_B7d4PD999AAA"}, "token_category", id="an unknown category"),
        pytest.param({"cat": SESSION_CATEGORY.lower()}, "token_category", id="the session category in lowercase"),
        pytest.param({"cat": SESSION_CATEGORY + " "}, "token_category", id="the session category and a space"),
        pytest.param({"cat": ""}, "token_category", id="an empty category"),
        pytest.param({"cat": 111}, "token_category", id="a category that is a number"),
        pytest.param({"cat": [SESSION_CATEGORY]}, "token_category", id="a category that is a list"),
        pytest.param({"typ": "at+jwt"}, "token_type", id="an OAuth access token's type"),
        pytest.param({"typ": "application/at+jwt"}, "token_type", id="an OAuth access token's full type"),
        pytest.param({"typ": "jwt"}, "token_type", id="the type in lowercase"),
        pytest.param({"typ": "JWT "}, "token_type", id="the type and a space"),
        pytest.param({"typ": 1}, "token_type", id="a type that is a number"),
        pytest.param({"typ": ["JWT"]}, "token_type", id="a type that is a list"),
        pytest.param({"typ": "at+jwt", "cat": "cl_B7d4PD333AAA"}, "token_type", id="both wrong: the type is named"),
        pytest.param({"typ": "at+jwt", "cat": None}, "token_type", id="an access token's type, no category: the type"),
    ],
)
def test_a_token_whose_header_is_no_session_tokens_is_refused(
    verifier: ClerkTokenVerifier,
    keys: tuple[Any, str],
    caplog: pytest.LogCaptureFixture,
    headers: dict[str, Any],
    cause: str,
) -> None:
    """AUTH-01: signed by the right key, with the right issuer, origin, user and session, and still not a session token."""
    with caplog.at_level(logging.WARNING, logger=clerk.logger.name), pytest.raises(AuthenticationError) as raised:
        verifier.verify(token(keys[0], headers=headers))
    assert raised.value.public_message == AuthenticationError.default_message  # the reason is not revealed (AUTH-03)
    assert refusal_causes(caplog) == [cause]


@pytest.mark.parametrize("header", [{"typ": None}, {"typ": ""}, {"cat": None}, {"cat": ""}], ids=str)
def test_a_header_that_names_a_null_or_empty_type_or_category_is_refused(
    verifier: ClerkTokenVerifier, keys: tuple[Any, str], caplog: pytest.LogCaptureFixture, header: dict[str, Any]
) -> None:
    """A `typ` may be absent, as in @clerk/backend, but one that is there must be the right one; a `cat` must be there
    and be the session category, so a null or empty one is refused as a wrong one. PyJWT leaves a null or empty `typ`
    out of the header it writes, so these tokens are written by hand, and a control with the same hand-written header
    and the session category alone verifies."""
    session_header = {"alg": "RS256", "cat": SESSION_CATEGORY}
    assert verifier.verify(signed(keys[0], session_header, claims_of())).external_user_id == "user_123"
    with caplog.at_level(logging.WARNING, logger=clerk.logger.name), pytest.raises(AuthenticationError):
        verifier.verify(signed(keys[0], {**session_header, **header}, claims_of()))
    assert refusal_causes(caplog) == ["token_type" if "typ" in header else "token_category"]


@pytest.mark.parametrize(
    "sid",
    [None, "", 5, True, ["sess_1"], {"id": "sess_1"}],
    ids=["missing", "empty", "a number", "true", "a list", "an object"],
)
def test_a_token_without_a_session_id_is_refused(
    verifier: ClerkTokenVerifier, keys: tuple[Any, str], caplog: pytest.LogCaptureFixture, sid: Any
) -> None:
    """A JWT template's token has no `sid`, and may last for years: it is no session."""
    with caplog.at_level(logging.WARNING, logger=clerk.logger.name), pytest.raises(AuthenticationError):
        verifier.verify(token(keys[0], sid=sid))
    assert refusal_causes(caplog) == ["session_missing"]


@pytest.mark.parametrize(
    "sub",
    [
        "mch_abc",  # a machine's
        "",
        "user_",
        "user",
        "abc",
        "user_a-b",
        "user_a_b",
        "user_" + "a" * 65,
        "USER_abc",
        " user_abc",
        "user_abc ",
        "user_abc\n",
        "user_" + chr(0xFF11),  # a full-width digit
    ],
    ids=repr,
)
def test_a_subject_that_is_no_user_id_is_refused(
    verifier: ClerkTokenVerifier, keys: tuple[Any, str], caplog: pytest.LogCaptureFixture, sub: str
) -> None:
    with caplog.at_level(logging.WARNING, logger=clerk.logger.name), pytest.raises(AuthenticationError):
        verifier.verify(token(keys[0], sub=sub))
    assert refusal_causes(caplog) == ["subject_malformed"]


@pytest.mark.parametrize(
    "sub", ["user_1", "user_2NxAbCdEfGh", "user_" + "a" * 64], ids=["short", "Clerk's form", "long"]
)
def test_a_subject_that_is_a_user_id_verifies(verifier: ClerkTokenVerifier, keys: tuple[Any, str], sub: str) -> None:
    assert verifier.verify(token(keys[0], sub=sub)).external_user_id == sub


@pytest.mark.parametrize("sub", [5, True, ["user_123"]], ids=["a number", "true", "a list"])
def test_a_subject_that_is_no_string_is_refused(verifier: ClerkTokenVerifier, keys: tuple[Any, str], sub: Any) -> None:
    with pytest.raises(AuthenticationError):
        verifier.verify(token(keys[0], sub=sub))


@pytest.mark.parametrize("sub", [5, True, ["user_123"], None], ids=["a number", "true", "a list", "null"])
def test_the_verifier_checks_that_the_subject_is_a_string_itself(
    verifier: ClerkTokenVerifier, keys: tuple[Any, str], monkeypatch: pytest.MonkeyPatch, sub: Any
) -> None:
    """PyJWT refuses a `sub` that is no string before the verifier sees the claims, so a real token cannot show the
    verifier's own check. It does not rely on the library: given the claims of a library that let this pass, it refuses."""
    monkeypatch.setattr(clerk._strict_jwt, "decode", lambda *args, **kwargs: {**claims_of(), "sub": sub})
    with pytest.raises(AuthenticationError):
        verifier.verify(token(keys[0]))


@pytest.mark.parametrize(
    ("headers", "claims", "cause"),
    [
        pytest.param(
            {"cat": "cl_B7d4PD333AAA"}, {"sub": "mch_abc", "sid": None}, "token_category", id="a machine token"
        ),
        pytest.param({"typ": "at+jwt", "cat": None}, {"sid": None}, "token_type", id="an OAuth access token"),
        pytest.param({"cat": "cl_B7d4PD222AAA"}, {"sid": None}, "token_category", id="a JWT template's token"),
        pytest.param(
            {"cat": None},
            {"sid": None},
            "token_category_missing",
            id="a JWT template's token of an instance that omits the category",
        ),
        pytest.param(
            {"cat": None},
            {"sid": None, "sub": "mch_abc"},
            "token_category_missing",
            id="a machine token that omits the category",
        ),
        pytest.param({}, {"sid": None}, "session_missing", id="a token with the session category and no session"),
        pytest.param({}, {"sub": "mch_abc"}, "subject_malformed", id="a machine token with a session"),
    ],
)
def test_the_tokens_of_the_other_classes_clerk_signs_are_refused(
    verifier: ClerkTokenVerifier,
    keys: tuple[Any, str],
    caplog: pytest.LogCaptureFixture,
    headers: dict[str, Any],
    claims: dict[str, Any],
    cause: str,
) -> None:
    with caplog.at_level(logging.WARNING, logger=clerk.logger.name), pytest.raises(AuthenticationError):
        verifier.verify(token(keys[0], headers=headers, **claims))
    assert refusal_causes(caplog) == [cause]


def test_a_refused_token_class_is_logged_with_its_cause_and_never_the_token(
    verifier: ClerkTokenVerifier, keys: tuple[Any, str], caplog: pytest.LogCaptureFixture
) -> None:
    """A JWT template's token sent where a session token belongs is otherwise an anonymous 401."""
    jwt_value = token(keys[0], headers={"cat": "cl_B7d4PD222AAA"}, sub="mch_secretsubject", sid="sess_secretsession")
    with caplog.at_level(logging.WARNING, logger=clerk.logger.name), pytest.raises(AuthenticationError):
        verifier.verify(jwt_value)
    [record] = class_records(caplog)
    assert record.levelno == logging.WARNING
    standard = set(vars(logging.makeLogRecord({}))) | {"message", "asctime"}
    assert set(vars(record)) - standard == {"cause"}  # nothing but the cause
    assert vars(record)["cause"] == "token_category"
    for secret in (*jwt_value.split("."), "mch_secretsubject", "sess_secretsession"):
        assert secret not in caplog.text
        assert all(secret not in str(value) for value in vars(record).values())


@pytest.mark.parametrize(
    "headers",
    [{"cat": "cl_B7d4PD333AAA"}, {"cat": None}],
    ids=["a machine token's category", "no category"],
)
@pytest.mark.parametrize(
    ("overrides", "signed_by_another_key"),
    [
        pytest.param(lambda now: {}, True, id="signed by another key"),
        pytest.param(lambda now: {"iss": "https://x.example"}, False, id="another issuer"),
        pytest.param(partial(expired, 600), False, id="expired"),
    ],
)
def test_the_class_of_a_token_is_looked_at_only_once_it_verifies(
    verifier: ClerkTokenVerifier,
    keys: tuple[Any, str],
    caplog: pytest.LogCaptureFixture,
    overrides: Callable[[int], dict[str, Any]],
    signed_by_another_key: bool,
    headers: dict[str, Any],
) -> None:
    """A machine token that no key signed (or that is expired, or from another issuer) is refused as any such token is,
    and the refusal says nothing: no one without a key can make the API log, or learn what it looks at."""
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048) if signed_by_another_key else keys[0]
    forged = token(private, headers=headers, sub="mch_abc", sid=None, **overrides(int(time.time())))
    with caplog.at_level(logging.WARNING, logger=clerk.logger.name), pytest.raises(AuthenticationError):
        verifier.verify(forged)
    assert class_records(caplog) == []


@pytest.mark.parametrize(
    ("headers", "claims", "cause"),
    [
        pytest.param({"cat": None}, {}, "token_category_missing", id="no category"),
        pytest.param(
            {"cat": "cl_B7d4PD333AAA"}, {"sub": "mch_abc", "sid": None}, "token_category", id="a machine token"
        ),
        pytest.param({}, {"sid": None}, "session_missing", id="no session"),
    ],
)
def test_the_class_of_a_token_is_looked_at_only_once_its_origin_is_listed(
    keys: tuple[Any, str],
    caplog: pytest.LogCaptureFixture,
    headers: dict[str, Any],
    claims: dict[str, Any],
    cause: str,
) -> None:
    """The origin is checked before the token's class (AUTH-01): a validly signed token from an origin that
    CLERK_AUTHORIZED_PARTIES does not list is refused for its origin, and logged as that alone. The control, the same
    token from the listed origin, is refused for its class. Each on a verifier of its own, so no timer hides a line."""

    def refusals(azp: str) -> list[tuple[str, object]]:
        caplog.clear()
        verifier = ClerkTokenVerifier(issuer=ISSUER, authorized_parties=[ORIGIN], jwt_public_key=keys[1])
        with caplog.at_level(logging.WARNING, logger=clerk.logger.name), pytest.raises(AuthenticationError):
            verifier.verify(token(keys[0], headers=headers, azp=azp, **claims))
        logged = ("clerk_azp_refused", "clerk_token_refused")
        return [(r.message, vars(r)["cause"]) for r in caplog.records if r.message in logged]

    assert refusals(ORIGIN) == [("clerk_token_refused", cause)]
    assert refusals("https://evil.example") == [("clerk_azp_refused", "azp_not_authorized")]


def test_refused_token_classes_are_logged_at_most_once_a_minute(
    verifier: ClerkTokenVerifier,
    keys: tuple[Any, str],
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [1_000.0]
    monkeypatch.setattr(clerk, "time", type("T", (), {"monotonic": staticmethod(lambda: now[0])}))
    with caplog.at_level(logging.WARNING, logger=clerk.logger.name):
        for sub in ("mch_a", "mch_b", "mch_c"):
            with pytest.raises(AuthenticationError):
                verifier.verify(token(keys[0], sub=sub))
        assert refusal_causes(caplog) == ["subject_malformed"]
        now[0] += 59
        with pytest.raises(AuthenticationError):
            verifier.verify(token(keys[0], sid=None))
        assert len(class_records(caplog)) == 1
        now[0] += 2
        with pytest.raises(AuthenticationError):
            verifier.verify(token(keys[0], sid=None))
        assert refusal_causes(caplog) == ["subject_malformed", "session_missing"]


@pytest.mark.parametrize("origin_first", [True, False], ids=["a refused origin first", "a refused token class first"])
def test_a_refused_origin_and_a_refused_token_class_are_logged_on_timers_of_their_own(
    verifier: ClerkTokenVerifier,
    keys: tuple[Any, str],
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    origin_first: bool,
) -> None:
    """Each line names another fix (the origin to list, the token to send), so one never silences the other."""
    now = [1_000.0]
    monkeypatch.setattr(clerk, "time", type("T", (), {"monotonic": staticmethod(lambda: now[0])}))
    refusals = {
        "clerk_azp_refused": token(keys[0], azp="https://evil.example"),
        "clerk_token_refused": token(keys[0], sid=None),
    }
    order = (
        ["clerk_azp_refused", "clerk_token_refused"] if origin_first else ["clerk_token_refused", "clerk_azp_refused"]
    )
    with caplog.at_level(logging.WARNING, logger=clerk.logger.name):
        for message in order:
            now[0] += 1
            with pytest.raises(AuthenticationError):
                verifier.verify(refusals[message])
    assert [r.message for r in caplog.records if r.message in refusals] == order


@pytest.mark.parametrize("value", ["user_1", "user_A1", "user_2NxAbCdEfGh", "user_" + "a" * 64])
def test_a_user_id_is_user_and_up_to_64_letters_and_digits(value: str) -> None:
    assert is_valid_external_user_id(value)


@pytest.mark.parametrize(
    "value",
    [
        "",
        "user_",
        "user",
        "mch_abc",
        "org_abc",
        "USER_abc",
        "user_a-b",
        "user_a_b",
        "user_../x",
        "user_abc'--",
        " user_abc",
        "user_abc ",
        "user_abc\n",  # `$` would let a trailing newline through
        "user_" + chr(0xFF11),  # a full-width digit
        "user_" + "a" * 65,
    ],
    ids=repr,
)
def test_anything_else_is_no_user_id(value: str) -> None:
    assert not is_valid_external_user_id(value)


def test_wrong_signing_key(verifier: ClerkTokenVerifier) -> None:
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(AuthenticationError):
        verifier.verify(token(other))


def test_alg_none_rejected(verifier: ClerkTokenVerifier) -> None:
    unsigned = jwt.encode(claims_of(), None, algorithm="none", headers={"cat": SESSION_CATEGORY})  # type: ignore[arg-type]
    with pytest.raises(AuthenticationError):
        verifier.verify(unsigned)


def test_hmac_confusion_rejected(verifier: ClerkTokenVerifier, keys: tuple[Any, str]) -> None:
    forged = jwt.encode(
        claims_of(),
        "attacker-chosen-secret-of-sufficient-length-0123456789",
        algorithm="HS256",
        headers={"cat": SESSION_CATEGORY},
    )
    with pytest.raises(AuthenticationError):
        verifier.verify(forged)


def hmac_signed_with(public_pem: str, algorithm: str, kid: str | None = None) -> str:
    """The token of an algorithm-confusion attack: valid claims, and a MAC keyed with the public key's PEM text, which
    anyone can read. Built by hand, because PyJWT refuses to sign with a PEM as a secret."""

    def part(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

    header = {"alg": algorithm, "typ": "JWT", "cat": SESSION_CATEGORY, **({"kid": kid} if kid else {})}
    signing_input = f"{part(json.dumps(header).encode())}.{part(json.dumps(claims_of()).encode())}"
    digest = {"HS256": hashlib.sha256, "HS384": hashlib.sha384, "HS512": hashlib.sha512}[algorithm]
    mac = hmac.new(public_pem.encode(), signing_input.encode(), digest).digest()
    return f"{signing_input}.{part(mac)}"


@pytest.mark.parametrize("algorithm", ["HS256", "HS384", "HS512"])
def test_a_token_macd_with_the_configured_public_key_is_refused(
    verifier: ClerkTokenVerifier, keys: tuple[Any, str], algorithm: str
) -> None:
    """AUTH-02: the classic algorithm confusion, against the verifier that holds the key as a PEM."""
    with pytest.raises(AuthenticationError):
        verifier.verify(hmac_signed_with(keys[1], algorithm))


@pytest.mark.parametrize("raw", ["", "not.a.jwt", "x" * 9000])
def test_malformed_tokens(verifier: ClerkTokenVerifier, raw: str) -> None:
    with pytest.raises(AuthenticationError):
        verifier.verify(raw)


def token_of_length(private: Any, length: int) -> str:
    """A session token of exactly ``length`` characters, made so by padding a claim, and the key ID where that is not
    enough: base64 grows in steps of three bytes, so the padding alone does not reach every length."""
    for kid in ("", "k", "kk", "kkk"):
        shortfall = length - len(token(private, kid=kid, pad=""))
        for padding_length in range(shortfall * 3 // 4 - 3, shortfall * 3 // 4 + 4):
            candidate = token(private, kid=kid, pad="p" * padding_length)
            if len(candidate) == length:
                return candidate
    raise AssertionError(f"no token of {length} characters")


@pytest.mark.parametrize(
    ("length", "verifies"), [(8_192, True), (8_193, False)], ids=["the longest accepted", "one character over"]
)
def test_a_token_is_read_up_to_8192_characters_and_no_further(
    verifier: ClerkTokenVerifier, keys: tuple[Any, str], length: int, verifies: bool
) -> None:
    """A token over the cap is refused unread. The two are valid tokens in every other respect (signed, in time, with
    the claims of a session token): the length alone decides. The cap is written out here, not read from the code."""
    padded = token_of_length(keys[0], length)
    assert len(padded) == length
    if verifies:
        assert verifier.verify(padded).external_user_id == "user_123"
    else:
        with pytest.raises(AuthenticationError):
            verifier.verify(padded)


@pytest.mark.parametrize("raw", ["", "x" * 8_193], ids=["empty", "over the cap"])
def test_a_token_that_is_empty_or_over_the_cap_is_never_handed_to_the_jwt_library(
    verifier: ClerkTokenVerifier, monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    """The first guards of `verify` keep what no token can be (nothing, or more than any is) away from the library,
    which refuses both as well: the outcome cannot tell the guard from the library, so the library is made to fail the
    test if it is asked."""

    def reached(_: str) -> dict[str, Any]:
        raise AssertionError("the token reached the JWT library")

    monkeypatch.setattr(jwt, "get_unverified_header", reached)
    with pytest.raises(AuthenticationError):
        verifier.verify(raw)


def test_pending_sessions_are_signed_out(verifier: ClerkTokenVerifier, keys: tuple[Any, str]) -> None:
    """A pending session (a required step such as choosing an organization is
    unfinished) is treated as signed out, as Clerk's SDKs do by default."""
    with pytest.raises(AuthenticationError):
        verifier.verify(token(keys[0], v=2, sts="pending"))
    assert verifier.verify(token(keys[0], v=2, sts="active")).external_user_id == "user_123"


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"v": 2, "o": {"id": "org_v2", "rol": "admin", "slg": "acme"}}, "org_v2"),  # session token v2
        ({"org_id": "org_v1", "org_role": "org:admin"}, "org_v1"),  # session token v1
        ({"v": 2, "o": "org_not_an_object"}, None),
        ({"v": 2, "o": {"id": 42}}, None),
        ({"v": 2, "o": {"id": ""}}, None),  # no organization is active: v2 says so with an empty ID
        ({"org_id": ""}, None),  # and v1
        ({}, None),
    ],
)
def test_active_organization_claim(
    verifier: ClerkTokenVerifier, keys: tuple[Any, str], overrides: dict[str, Any], expected: str | None
) -> None:
    assert verifier.verify(token(keys[0], **overrides)).active_org_id == expected


# -- JWKS key set (AUTH-04, §16.4) ------------------------------------------------


def jwk(private: Any, kid: str, **extra: Any) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(RSAAlgorithm.to_jwk(private.public_key()))
    return {**data, "kid": kid, "use": "sig", "alg": "RS256", **extra}


class FakeMonotonic:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


class Published:
    """The issuer's JWKS endpoint: serves ``document``, or fails, and counts fetches."""

    def __init__(self, *jwks: dict[str, Any]) -> None:
        self.document: object = {"keys": list(jwks)}
        self.error: Exception | None = None
        self.fetches = 0
        self.gate: threading.Event | None = None  # when set, a fetch waits for it (a slow endpoint)

    def __call__(self) -> object:
        self.fetches += 1
        if self.gate is not None:
            self.gate.wait(10)
        if self.error is not None:
            raise self.error
        return json.loads(json.dumps(self.document))


def run_now(work: Callable[[], None]) -> None:
    work()


def jwks_verifier(
    fetch: Callable[[], object],
    clock: FakeMonotonic,
    in_background: Callable[[Callable[[], None]], None] = run_now,  # deterministic unless a test needs a thread
) -> ClerkTokenVerifier:
    key_set = JwksKeySet(JWKS_URL, fetch=fetch, clock=clock, in_background=in_background)
    return ClerkTokenVerifier(issuer=ISSUER, authorized_parties=[ORIGIN], key_set=key_set)


def refused_wait_limits(caplog: pytest.LogCaptureFixture) -> list[Any]:
    """The logged bound of each request refused a wait for a key-set fetch in flight."""
    return [vars(r)["limit"] for r in caplog.records if r.getMessage() == "clerk_jwks_waiters_exhausted"]


def outcome_of(verifier: ClerkTokenVerifier, session_token: str) -> str:
    """How verifying a token ended: "verified", or the name of what it raised."""
    try:
        verifier.verify(session_token)
    except (AuthenticationError, DependencyUnavailableError) as exc:
        return type(exc).__name__
    return "verified"


def seconds_to_verify(verifier: ClerkTokenVerifier, session_token: str) -> float:
    """What a token that verifies takes at its fastest, of a few times one after the other (tests.promptness)."""

    def verify() -> None:
        assert verifier.verify(session_token).external_user_id == "user_123"

    return fastest(verify, limit=0.5)


def test_jwks_unreachable_fails_closed(keys: tuple[Any, str]) -> None:
    published = Published(jwk(keys[0], "kid1"))
    published.error = httpx.ConnectError("down")
    verifier = jwks_verifier(published, FakeMonotonic())
    with pytest.raises(DependencyUnavailableError):
        verifier.verify(token(keys[0], kid="kid1"))


@pytest.mark.parametrize("kid", [None, ""])
def test_a_token_without_a_key_id_is_rejected(keys: tuple[Any, str], kid: Any) -> None:
    published = Published(jwk(keys[0], "kid1"))
    verifier = jwks_verifier(published, FakeMonotonic())
    named = {"kid": kid} if kid is not None else {}
    forged = jwt.encode(claims_of(), keys[0], algorithm="RS256", headers={"cat": SESSION_CATEGORY, **named})
    with pytest.raises(AuthenticationError):
        verifier.verify(forged)
    assert published.fetches == 0


def test_a_key_removed_from_the_key_set_stops_verifying(keys: tuple[Any, str]) -> None:
    """AUTH-04: rotating or revoking a key takes effect once the cached key set expires."""
    replacement = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    published = Published(jwk(keys[0], "kid1"))
    clock = FakeMonotonic()
    verifier = jwks_verifier(published, clock)
    old = token(keys[0], kid="kid1")
    assert verifier.verify(old).external_user_id == "user_123"

    published.document = {"keys": [jwk(replacement, "kid2")]}
    clock.now += clerk._JWKS_LIFESPAN_SECONDS
    with pytest.raises(AuthenticationError):
        verifier.verify(old)
    assert verifier.verify(token(replacement, kid="kid2")).external_user_id == "user_123"


def test_an_unknown_key_id_refreshes_the_key_set_at_most_once_per_interval(keys: tuple[Any, str]) -> None:
    """A new key is picked up at once; a flood of unknown key IDs fetches at most once per interval."""
    added = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    published = Published(jwk(keys[0], "kid1"))
    clock = FakeMonotonic()
    verifier = jwks_verifier(published, clock)
    verifier.verify(token(keys[0], kid="kid1"))
    assert published.fetches == 1

    clock.now += clerk._JWKS_MIN_REFRESH_INTERVAL_SECONDS
    published.document = {"keys": [jwk(keys[0], "kid1"), jwk(added, "kid2")]}
    assert verifier.verify(token(added, kid="kid2")).external_user_id == "user_123"
    assert published.fetches == 2

    for n in range(20):
        with pytest.raises(AuthenticationError):
            verifier.verify(token(keys[0], kid=f"unknown-{n}"))
    assert published.fetches == 2  # within the interval: answered from the cached set, no fetch
    clock.now += clerk._JWKS_MIN_REFRESH_INTERVAL_SECONDS
    with pytest.raises(AuthenticationError):
        verifier.verify(token(keys[0], kid="unknown-late"))
    assert published.fetches == 3


def test_a_jwks_brownout_never_blocks_a_cached_key(keys: tuple[Any, str]) -> None:
    """While a fetch hangs, verification with a cached key does not wait, and
    tokens with unknown key IDs cause no further fetches (§16.4)."""
    published = Published(jwk(keys[0], "kid1"))
    clock = FakeMonotonic()
    verifier = jwks_verifier(published, clock)
    good = token(keys[0], kid="kid1")
    verifier.verify(good)

    clock.now += clerk._JWKS_MIN_REFRESH_INTERVAL_SECONDS
    published.gate = threading.Event()  # the endpoint hangs ...
    published.error = httpx.ReadTimeout("timed out")  # ... and then times out
    outcomes: list[str] = []

    def unknown_kid(n: int) -> None:
        try:
            verifier.verify(token(keys[0], kid=f"unknown-{n}"))
            outcomes.append("verified")
        except (AuthenticationError, DependencyUnavailableError) as exc:
            outcomes.append(type(exc).__name__)

    attackers = [threading.Thread(target=unknown_kid, args=(n,)) for n in range(5)]
    for attacker in attackers:
        attacker.start()
    deadline = time.monotonic() + 5
    while published.fetches < 1 + 1 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert published.fetches == 2  # one fetch in flight

    assert seconds_to_verify(verifier, good) < 0.5  # not queued behind the hanging fetch

    published.gate.set()
    for attacker in attackers:
        attacker.join(10)
    assert published.fetches == 2  # the waiters re-read the snapshot instead of fetching again
    # The key set could not be read, so an unknown key ID may be a key Clerk just
    # rotated in: the outage is reported (503), not a signed-out session (401).
    assert outcomes == ["DependencyUnavailableError"] * 5


@pytest.mark.parametrize("last_attempt", ["succeeded", "failed"])
def test_only_a_few_requests_wait_for_a_key_set_fetch_in_flight(
    keys: tuple[Any, str], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, last_attempt: str
) -> None:
    """Tokens with made-up key IDs cannot park request threads behind a slow fetch (§16.4).

    While the key set is usable, a few wait for the fetch in flight, even if the
    last attempt failed; the rest get the answer for a key set that cannot be
    read (503) at once, and each refusal is logged. A cached key is never delayed.
    """
    monkeypatch.setattr(clerk, "_JWKS_TIMEOUT_SECONDS", 30.0)  # the waiters stay parked until the fetch ends
    caplog.set_level(logging.WARNING, logger=clerk.__name__)
    published = Published(jwk(keys[0], "kid1"))
    clock = FakeMonotonic()
    verifier = jwks_verifier(published, clock)
    good = token(keys[0], kid="kid1")
    verifier.verify(good)
    if last_attempt == "failed":
        clock.now += clerk._JWKS_MIN_REFRESH_INTERVAL_SECONDS
        published.error = httpx.ConnectError("down")
        with pytest.raises(DependencyUnavailableError):
            verifier.verify(token(keys[0], kid="unknown-before"))
        published.error = None

    clock.now += clerk._JWKS_MIN_REFRESH_INTERVAL_SECONDS
    fetches = published.fetches
    published.gate = threading.Event()  # the endpoint hangs
    outcomes: list[str] = []
    again: list[str] = []

    def unknown_kid(n: int) -> None:
        outcomes.append(outcome_of(verifier, token(keys[0], kid=f"unknown-{n}")))

    def refused_again() -> None:  # one more, while the fetch is in flight and every place to wait is taken
        again.append(outcome_of(verifier, token(keys[0], kid=f"unknown-again-{len(again)}")))
        assert again[-1] == "DependencyUnavailableError"

    fetcher = threading.Thread(target=unknown_kid, args=(0,))
    callers = [threading.Thread(target=unknown_kid, args=(n,)) for n in range(1, 13)]
    waiters = 4  # the documented bound, not read from the code under test
    refused = len(callers) - waiters
    try:
        fetcher.start()
        deadline = time.monotonic() + 5
        while published.fetches == fetches and time.monotonic() < deadline:
            time.sleep(0.01)
        assert published.fetches == fetches + 1  # one fetch in flight
        for caller in callers:
            caller.start()
        deadline = time.monotonic() + 5
        while len(outcomes) < refused and time.monotonic() < deadline:
            time.sleep(0.01)
        assert outcomes == ["DependencyUnavailableError"] * refused  # while the fetch is in flight
        # At once, not after a wait: one at a time, and the fastest of a few is what is measured (tests.promptness).
        assert fastest(refused_again, limit=0.5) < 0.5
        deadline = time.monotonic() + 5
        while sum(caller.is_alive() for caller in callers) > waiters and time.monotonic() < deadline:
            time.sleep(0.01)  # a refused caller may not have exited yet
        assert sum(caller.is_alive() for caller in callers) == waiters

        assert seconds_to_verify(verifier, good) < 0.5
    finally:
        published.gate.set()
        for thread in (fetcher, *callers):
            thread.join(10)
    assert published.fetches == fetches + 1
    assert verifier._key_set._waiting == 0  # every waiter gave its place back
    # The fetch succeeded without the made-up keys: the fetcher and the waiters are signed out.
    assert sorted(outcomes) == ["AuthenticationError"] * (1 + waiters) + ["DependencyUnavailableError"] * refused
    assert refused_wait_limits(caplog) == [waiters] * (refused + len(again))  # each refusal is logged


@pytest.mark.parametrize("key_set", ["none yet", "expired"])
def test_a_flood_without_a_usable_key_set_parks_only_a_few_request_threads(
    keys: tuple[Any, str], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, key_set: str
) -> None:
    """A fresh instance, or one whose key set expired while Clerk was answering, can verify no
    token without the fetch in flight, so valid tokens wait for it instead of getting 503. Only a
    bounded number wait: a flood as large as the request threadpool, made-up key IDs or not,
    cannot park every request thread (§16.4). The rest get 503 at once, each refusal logged."""
    monkeypatch.setattr(clerk, "_JWKS_TIMEOUT_SECONDS", 30.0)  # the waiters stay parked until the fetch ends
    caplog.set_level(logging.WARNING, logger=clerk.__name__)
    published = Published(jwk(keys[0], "kid1"))
    clock = FakeMonotonic()
    verifier = jwks_verifier(published, clock)
    good = token(keys[0], kid="kid1")
    if key_set == "expired":
        verifier.verify(good)
        clock.now += clerk._JWKS_LIFESPAN_SECONDS
    fetches = published.fetches
    published.gate = threading.Event()  # the fetch takes a moment, as a network round trip does
    outcomes: list[str] = []
    again: list[str] = []
    lock = threading.Lock()

    def request() -> None:
        outcome = outcome_of(verifier, good)
        with lock:
            outcomes.append(outcome)

    def refused_again() -> None:  # one more, while the fetch is in flight and every place to wait is taken
        again.append(outcome_of(verifier, good))
        assert again[-1] == "DependencyUnavailableError"

    requests = [threading.Thread(target=request) for _ in range(REQUEST_THREADS)]
    waiters = 16  # the documented bound, not read from the code under test
    refused = len(requests) - 1 - waiters
    assert 1 + waiters <= REQUEST_THREADS // 2  # a cold fetch holds at most half the request threads
    try:
        for thread in requests:
            thread.start()
        deadline = time.monotonic() + 5
        # One request fetches; each of the others waits for that fetch, or was refused at once.
        while (
            published.fetches == fetches or verifier._key_set._waiting + len(outcomes) < len(requests) - 1
        ) and time.monotonic() < deadline:
            time.sleep(0.01)
        assert published.fetches == fetches + 1  # one fetch in flight
        assert verifier._key_set._waiting == waiters
        assert outcomes == ["DependencyUnavailableError"] * refused  # while the fetch is in flight
        # At once, not after a wait: one at a time, and the fastest of a few is what is measured (tests.promptness).
        assert fastest(refused_again, limit=0.5) < 0.5
        deadline = time.monotonic() + 5
        while sum(thread.is_alive() for thread in requests) > 1 + waiters and time.monotonic() < deadline:
            time.sleep(0.01)  # a refused request may not have exited yet
        assert sum(thread.is_alive() for thread in requests) == 1 + waiters  # the fetcher and its waiters
    finally:
        published.gate.set()
        for thread in requests:
            thread.join(10)
    assert published.fetches == fetches + 1  # the waiters use its result instead of fetching again
    assert verifier._key_set._waiting == 0  # every waiter gave its place back
    assert sorted(outcomes) == ["DependencyUnavailableError"] * refused + ["verified"] * (1 + waiters)
    assert refused_wait_limits(caplog) == [waiters] * (refused + len(again))  # each refusal is logged


@pytest.mark.parametrize("key_set", ["none yet", "expired"])
@pytest.mark.parametrize("since_failure", [clerk._JWKS_MIN_REFRESH_INTERVAL_SECONDS, 29.0])  # the next retry; 29 s on
def test_during_an_outage_no_request_waits_for_a_key_set_fetch_in_flight(
    keys: tuple[Any, str],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    key_set: str,
    since_failure: float,
) -> None:
    """With no usable key set and an attempt failed in the last 30 s, a request arriving while the
    next attempt is in flight gets 503 at once instead of parking a request thread for it, on every
    throttled retry of a Clerk outage (§16.4). The refusal is logged."""
    monkeypatch.setattr(clerk, "_JWKS_TIMEOUT_SECONDS", 30.0)  # a waiter would stay parked until the fetch ends
    caplog.set_level(logging.WARNING, logger=clerk.__name__)
    published = Published(jwk(keys[0], "kid1"))
    clock = FakeMonotonic()
    verifier = jwks_verifier(published, clock)
    good = token(keys[0], kid="kid1")
    if key_set == "expired":
        verifier.verify(good)
        clock.now += clerk._JWKS_LIFESPAN_SECONDS
    published.error = httpx.ConnectError("down")
    with pytest.raises(DependencyUnavailableError):
        verifier.verify(good)  # the last attempt failed

    clock.now += since_failure
    published.error = None  # the retry succeeds ...
    published.gate = threading.Event()  # ... once its round trip ends
    fetches = published.fetches
    outcomes: dict[str, str] = {}
    again: list[str] = []

    def request(name: str) -> None:
        outcomes[name] = outcome_of(verifier, good)

    def refused_again() -> None:  # one more arrival, while the retry is still in flight
        again.append(outcome_of(verifier, good))
        assert again[-1] == "DependencyUnavailableError"

    retry = threading.Thread(target=request, args=("retry",))
    arrival = threading.Thread(target=request, args=("arrival",))
    try:
        retry.start()
        deadline = time.monotonic() + 5
        while published.fetches == fetches and time.monotonic() < deadline:
            time.sleep(0.01)
        assert published.fetches == fetches + 1  # the retry is in flight
        arrival.start()
        arrival.join(5)
        assert not arrival.is_alive()  # answered while the retry is still in flight
        assert outcomes == {"arrival": "DependencyUnavailableError"}
        # At once, not after a wait: one at a time, and the fastest of a few is what is measured (tests.promptness).
        assert fastest(refused_again, limit=0.5) < 0.5
    finally:
        published.gate.set()
        for thread in (retry, arrival):
            thread.join(10)
    assert outcomes == {"arrival": "DependencyUnavailableError", "retry": "verified"}
    assert published.fetches == fetches + 1
    assert verifier._key_set._waiting == 0
    assert refused_wait_limits(caplog) == [0] * (1 + len(again))  # each refusal is logged


@pytest.mark.parametrize("idle", [30.0, 600.0])
def test_a_failed_attempt_30_s_old_is_not_an_outage(
    keys: tuple[Any, str], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, idle: float
) -> None:
    """Only a failure in the last 30 s means an outage. When a refresh ahead of expiry fails once and
    nothing arrives until the key set has expired, the next requests wait for the fetch in flight, as
    on a fresh instance, instead of getting 503 while Clerk answers (§16.4)."""
    monkeypatch.setattr(clerk, "_JWKS_TIMEOUT_SECONDS", 30.0)  # the waiters stay parked until the fetch ends
    caplog.set_level(logging.WARNING, logger=clerk.__name__)
    published = Published(jwk(keys[0], "kid1"))
    clock = FakeMonotonic()
    verifier = jwks_verifier(published, clock)
    good = token(keys[0], kid="kid1")
    verifier.verify(good)
    clock.now += clerk._JWKS_LIFESPAN_SECONDS - idle
    published.error = httpx.ConnectError("a blip")
    assert verifier.verify(good).external_user_id == "user_123"  # its refresh ahead of expiry fails
    assert published.fetches == 2
    published.error = None
    clock.now += idle  # nothing arrives until the key set has expired
    published.gate = threading.Event()  # the fetch takes a moment, as a network round trip does
    outcomes: list[str] = []
    lock = threading.Lock()

    def request() -> None:
        outcome = outcome_of(verifier, good)
        with lock:
            outcomes.append(outcome)

    waiters = 16  # the documented bound with no usable set
    fetcher = threading.Thread(target=request)
    callers = [threading.Thread(target=request) for _ in range(waiters)]
    try:
        fetcher.start()
        deadline = time.monotonic() + 5
        while published.fetches == 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert published.fetches == 3  # one fetch in flight
        for caller in callers:
            caller.start()
        deadline = time.monotonic() + 5
        while verifier._key_set._waiting + len(outcomes) < waiters and time.monotonic() < deadline:
            time.sleep(0.01)
        assert verifier._key_set._waiting == waiters  # each waits for the fetch; none is refused
    finally:
        published.gate.set()
        for thread in (fetcher, *callers):
            thread.join(10)
    assert outcomes == ["verified"] * (1 + waiters)
    assert published.fetches == 3
    assert verifier._key_set._waiting == 0
    assert refused_wait_limits(caplog) == []


def test_a_slow_failed_attempt_counts_from_when_it_ended(
    keys: tuple[Any, str], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The 30 s run from when a failed attempt ends, so an attempt that hangs before it fails (a
    brownout) is still an outage to the requests arriving during the next one."""
    monkeypatch.setattr(clerk, "_JWKS_TIMEOUT_SECONDS", 0.05)  # a wait, if any, ends quickly
    caplog.set_level(logging.WARNING, logger=clerk.__name__)
    clock = FakeMonotonic()
    published = Published(jwk(keys[0], "kid1"))
    published.error = httpx.ReadTimeout("timed out")

    def slow_fetch() -> object:
        clock.now += 20.0  # the attempt hangs this long before it fails
        return published()

    verifier = jwks_verifier(slow_fetch, clock)
    good = token(keys[0], kid="kid1")
    with pytest.raises(DependencyUnavailableError):
        verifier.verify(good)
    clock.now += 15.0  # 35 s after that attempt started, 15 s after it failed
    with verifier._key_set._lock, pytest.raises(DependencyUnavailableError):  # the next attempt is in flight
        verifier.verify(good)
    assert refused_wait_limits(caplog) == [0]  # refused at once, not let wait


def test_a_wait_that_times_out_gives_its_place_back(
    keys: tuple[Any, str], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A request that waits out the timeout for a fetch that hangs (a brownout) gets 503 and gives
    its place back, so a slow fetch never shrinks the bound for the requests after it (§16.4)."""
    monkeypatch.setattr(clerk, "_JWKS_TIMEOUT_SECONDS", 0.3)  # each wait ends while the fetch still hangs
    caplog.set_level(logging.WARNING, logger=clerk.__name__)
    published = Published(jwk(keys[0], "kid1"))
    verifier = jwks_verifier(published, FakeMonotonic())
    good = token(keys[0], kid="kid1")
    published.gate = threading.Event()  # the endpoint hangs
    outcomes: list[str] = []
    lock = threading.Lock()

    def request() -> None:
        try:
            verifier.verify(good)
            outcome = "verified"
        except (AuthenticationError, DependencyUnavailableError) as exc:
            outcome = type(exc).__name__
        with lock:
            outcomes.append(outcome)

    fetcher = threading.Thread(target=request)
    waiters = [threading.Thread(target=request) for _ in range(16)]  # the documented bound with no usable set
    try:
        fetcher.start()
        deadline = time.monotonic() + 5
        while published.fetches == 0 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert published.fetches == 1  # one fetch in flight
        for waiter in waiters:
            waiter.start()
        for waiter in waiters:
            waiter.join(10)
        assert outcomes == ["DependencyUnavailableError"] * len(waiters)  # each waited out the timeout ...
        assert verifier._key_set._waiting == 0  # ... and gave its place back while the fetch still hangs
    finally:
        published.gate.set()
        fetcher.join(10)
    assert sorted(outcomes) == ["DependencyUnavailableError"] * len(waiters) + ["verified"]
    assert refused_wait_limits(caplog) == []  # every one of them was let wait


def test_a_failed_refresh_keeps_the_previous_key_set(keys: tuple[Any, str]) -> None:
    """Past three quarters of its lifespan, one request refreshes the set; a
    failed or unusable answer never replaces it."""
    published = Published(jwk(keys[0], "kid1"))
    clock = FakeMonotonic()
    verifier = jwks_verifier(published, clock)
    good = token(keys[0], kid="kid1")
    verifier.verify(good)

    clock.now += clerk._JWKS_REFRESH_AHEAD_SECONDS
    published.error = httpx.ConnectError("down")
    assert verifier.verify(good).external_user_id == "user_123"  # served while the refresh fails
    assert published.fetches == 2
    assert verifier.verify(good).external_user_id == "user_123"
    assert published.fetches == 2  # throttled

    published.error = None
    unusable_answers: list[object] = [
        {"keys": []},
        {"keys": [jwk(keys[0], "kid1", use="enc")]},
        ["not", "an", "object"],
    ]
    for unusable in unusable_answers:
        clock.now += clerk._JWKS_MIN_REFRESH_INTERVAL_SECONDS
        published.document = unusable
        assert verifier.verify(good).external_user_id == "user_123"
    assert published.fetches == 5


def test_the_refresh_ahead_of_expiry_never_makes_a_request_wait(keys: tuple[Any, str]) -> None:
    """The refresh past three quarters of the lifespan runs on its own thread (§16.4)."""
    added = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    published = Published(jwk(keys[0], "kid1"))
    clock = FakeMonotonic()
    verifier = jwks_verifier(published, clock, in_background=clerk._start_daemon_thread)
    good = token(keys[0], kid="kid1")
    verifier.verify(good)

    clock.now += clerk._JWKS_REFRESH_AHEAD_SECONDS
    published.document = {"keys": [jwk(keys[0], "kid1"), jwk(added, "kid2")]}
    published.gate = threading.Event()  # the endpoint is slow
    assert seconds_to_verify(verifier, good) < 0.5  # served from the cached set while the refresh runs
    deadline = time.monotonic() + 5
    while published.fetches < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert published.fetches == 2

    published.gate.set()
    deadline = time.monotonic() + 5
    while verifier._key_set._lock.locked() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert verifier.verify(token(added, kid="kid2")).external_user_id == "user_123"  # the refreshed set
    assert published.fetches == 2


def test_a_key_that_cannot_verify_rs256_is_ignored(keys: tuple[Any, str]) -> None:
    """Only RSA keys can verify RS256 (AUTH-02); another key type is never handed to the decoder."""
    ec_key = json.loads(ECAlgorithm.to_jwk(ec.generate_private_key(ec.SECP256R1()).public_key()))
    published = Published(jwk(keys[0], "kid1"), {**ec_key, "kid": "ec1", "use": "sig"})
    verifier = jwks_verifier(published, FakeMonotonic())
    with pytest.raises(AuthenticationError):
        verifier.verify(token(keys[0], kid="ec1"))
    assert verifier.verify(token(keys[0], kid="kid1")).external_user_id == "user_123"


def test_a_key_without_a_use_can_verify(keys: tuple[Any, str]) -> None:
    """`use` is optional in a JWK (RFC 7517): a key that names none is as good as one that names `sig`. A key that names
    another use is not (test_a_failed_refresh_keeps_the_previous_key_set)."""
    bare = {k: v for k, v in jwk(keys[0], "kid1").items() if k != "use"}
    verifier = jwks_verifier(Published(bare), FakeMonotonic())
    assert verifier.verify(token(keys[0], kid="kid1")).external_user_id == "user_123"


def test_only_a_key_with_an_id_a_token_can_name_is_kept(keys: tuple[Any, str]) -> None:
    """A token names its key by a non-empty string. An entry of the key set with no ID, an empty one, or one that is no
    string can never be named, so it is not kept: an ID that is a list or an object could not even be a cache key."""
    unusable = [{**jwk(keys[0], "x"), "kid": kid} for kid in ("", None, 5, True, ["kid1"], {"id": "kid1"})]
    without_id = {k: v for k, v in jwk(keys[0], "x").items() if k != "kid"}
    key_set = JwksKeySet(
        JWKS_URL,
        fetch=Published(*unusable, without_id, jwk(keys[0], "kid1")),
        clock=FakeMonotonic(),
        in_background=run_now,
    )
    key_set.signing_key("kid1")
    assert key_set._snapshot is not None
    assert list(key_set._snapshot.keys) == ["kid1"]


@pytest.mark.parametrize("kid", [5, True, ["kid1"], {"id": "kid1"}], ids=["a number", "true", "a list", "an object"])
def test_a_key_id_that_is_no_string_never_reaches_the_key_set(
    keys: tuple[Any, str], monkeypatch: pytest.MonkeyPatch, kid: Any
) -> None:
    """PyJWT refuses a header whose `kid` is no string, so a real token cannot show the verifier's own check. It does
    not rely on the library: given the header of one that let this pass, it fetches no key set for it."""
    published = Published(jwk(keys[0], "kid1"))
    verifier = jwks_verifier(published, FakeMonotonic())
    monkeypatch.setattr(jwt, "get_unverified_header", lambda _: {"alg": "RS256", "cat": SESSION_CATEGORY, "kid": kid})
    with pytest.raises(AuthenticationError):
        verifier.verify(token(keys[0], kid="kid1"))
    assert published.fetches == 0


@pytest.mark.parametrize("algorithm", ["HS256", "HS384", "HS512"])
def test_a_token_macd_with_a_published_key_is_refused_before_any_key_is_looked_up(
    keys: tuple[Any, str], algorithm: str
) -> None:
    """AUTH-02: the pinned algorithm decides, not the JWT library's own guards. With a key set, an HMAC algorithm
    that got past the pin would reach the library with the key as an object: a TypeError, so a 500."""
    published = Published(jwk(keys[0], "kid1"))
    verifier = jwks_verifier(published, FakeMonotonic())
    with pytest.raises(AuthenticationError):
        verifier.verify(hmac_signed_with(keys[1], algorithm, kid="kid1"))
    assert published.fetches == 0  # no fetch for a token no key can verify


@pytest.mark.parametrize(("age", "verifies"), [(3_599, True), (3_600, False)])
def test_a_cached_key_set_is_trusted_for_an_hour_and_not_a_second_longer(
    keys: tuple[Any, str], age: int, verifies: bool
) -> None:
    """AUTH-04: the documented bound (docs/operations.md: "up to an hour"). The seconds are written out here, not
    read from the code, so lengthening the lifetime fails this test instead of passing every other one."""
    published = Published(jwk(keys[0], "kid1"))
    clock = FakeMonotonic()
    verifier = jwks_verifier(published, clock)
    good = token(keys[0], kid="kid1")
    verifier.verify(good)

    published.error = httpx.ConnectError("down")  # only the cached key set can verify now
    clock.now += age
    if verifies:
        assert verifier.verify(good).external_user_id == "user_123"
    else:
        with pytest.raises(DependencyUnavailableError):
            verifier.verify(good)


def test_an_expired_key_set_fails_closed_when_it_cannot_be_refreshed(keys: tuple[Any, str]) -> None:
    published = Published(jwk(keys[0], "kid1"))
    clock = FakeMonotonic()
    verifier = jwks_verifier(published, clock)
    good = token(keys[0], kid="kid1")
    verifier.verify(good)

    published.error = httpx.ConnectError("down")
    clock.now += clerk._JWKS_LIFESPAN_SECONDS - 1
    assert verifier.verify(good).external_user_id == "user_123"  # still within the lifespan
    clock.now += 1
    with pytest.raises(DependencyUnavailableError):
        verifier.verify(good)
    fetches = published.fetches
    with pytest.raises(DependencyUnavailableError):
        verifier.verify(good)
    assert published.fetches == fetches  # fails fast within the interval

    published.error = None
    clock.now += clerk._JWKS_MIN_REFRESH_INTERVAL_SECONDS
    assert verifier.verify(good).external_user_id == "user_123"  # recovers with the next fetch


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="<html>maintenance</html>"),  # not JSON
        httpx.Response(200, json=["not", "an", "object"]),
        httpx.Response(200, json={"keys": "not-a-list"}),
        httpx.Response(200, json={"keys": [{"kty": "RSA", "n": "AQAB", "e": "AQAB"}]}),  # no usable key
        httpx.Response(302, headers={"location": "https://elsewhere.example/jwks.json"}),  # never followed
        httpx.Response(503, text="unavailable"),
    ],
)
def test_a_bad_key_set_answer_is_a_failed_refresh(keys: tuple[Any, str], response: httpx.Response) -> None:
    """Whatever the endpoint answers, verification fails closed with a 503, never a 500."""
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return response

    fetch = partial(clerk.fetch_jwks, JWKS_URL, transport=httpx.MockTransport(handler))
    verifier = jwks_verifier(fetch, FakeMonotonic())
    with pytest.raises(DependencyUnavailableError):
        verifier.verify(token(keys[0], kid="kid1"))
    assert [str(r.url) for r in requests] == [JWKS_URL]


def test_the_default_fetch_reads_the_key_set(keys: tuple[Any, str]) -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"keys": [jwk(keys[0], "kid1")]}))
    verifier = jwks_verifier(partial(clerk.fetch_jwks, JWKS_URL, transport=transport), FakeMonotonic())
    assert verifier.verify(token(keys[0], kid="kid1")).external_user_id == "user_123"


def test_an_own_session_has_no_actor(verifier: ClerkTokenVerifier, keys: tuple[Any, str]) -> None:
    assert verifier.verify(token(keys[0])).actor_external_id is None
    assert verifier.verify(token(keys[0], act=None)).actor_external_id is None


@pytest.mark.parametrize(
    "act",
    [
        {"iss": "https://dashboard.clerk.com", "sid": "sess_imp", "sub": "user_staff"},  # dashboard impersonation
        {"sub": "user_staff"},  # a Backend API actor token
        {"type": "agent", "sub": "agent_1"},  # an agent task
        {"sub": "x" * 255},  # the longest ID accepted
    ],
    ids=["dashboard impersonation", "actor token", "agent task", "255 characters"],
)
def test_the_act_claim_names_the_actor(
    verifier: ClerkTokenVerifier, keys: tuple[Any, str], act: dict[str, str]
) -> None:
    identity = verifier.verify(token(keys[0], act=act))
    assert identity.external_user_id == "user_123"
    assert identity.actor_external_id == act["sub"]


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
def test_a_malformed_act_claim_is_an_invalid_token(
    verifier: ClerkTokenVerifier, keys: tuple[Any, str], act: Any
) -> None:
    """A token the verifier cannot interpret is not signed in; the response gives no reason (AUTH-03)."""
    with pytest.raises(AuthenticationError) as raised:
        verifier.verify(token(keys[0], act=act))
    assert raised.value.public_message == AuthenticationError.default_message
