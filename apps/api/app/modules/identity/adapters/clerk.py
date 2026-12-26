"""Clerk adapters: session-token verification, membership directory, webhooks.

Clerk authenticates users; authorization stays in this application (spec §7).
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import math
import re
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, TypeGuard

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt import PyJWKSet

from app.kernel.errors import (
    AuthenticationError,
    DependencyUnavailableError,
    ProviderRejectedError,
    WebhookSignatureError,
)
from app.kernel.infrastructure.provider_address import trust_env_for
from app.kernel.infrastructure.provider_http import UnreadAnswerError, parsed, read_bounded  # pack:api-keys
from app.kernel.tenancy import VerifiedIdentity
from app.modules.identity.domain import ExternalMembership, is_valid_external_user_id, role_from_external
from app.modules.identity.ports import (
    IdentityWebhookEvent,
    InstanceKeys,
    MembershipListTooLargeError,
    SigningKey,
)

logger = logging.getLogger(__name__)

_ALGORITHMS = ["RS256"]  # AUTH-02: pinned; "none" and HMAC algorithms are rejected.
_CLOCK_SKEW_SECONDS = 5
# The time claims, which must be JSON numbers where present (AUTH-01, decided by the owner on 2026-12-16).
_TIME_CLAIMS = ("exp", "nbf", "iat")
_MAX_TOKEN_LENGTH = 8_192
_MAX_ACTOR_ID_LENGTH = 255
# What makes a token a session token in its header (AUTH-01), as `@clerk/backend` 3.28, the version the web proxy runs,
# decides on its session path: `typ` absent or exactly this, and `cat` exactly the session category, so a token without
# a `cat` is refused (decided by the owner on 2026-12-12). A JWT template's tokens and machine (M2M) tokens name another
# category, and OAuth access tokens another type, though the same keys sign them. The SDK's `verifyToken` also lets a
# JWT template's category through; this verifier does not, since a template's token has no session.
_JWT_TYPE = "JWT"
_SESSION_CATEGORY = "cl_B7d4PD111AAA"
# A refused origin, and a refused token (its class or its times), are each logged at most this often per verifier, so
# a flood of tokens cannot flood the log.
_REFUSAL_LOG_INTERVAL_SECONDS = 60.0
_ORIGIN_LIKE = re.compile(r"https?://[A-Za-z0-9.-]{1,253}(:[0-9]{1,5})?")
# How long a fetched key set is trusted. A key Clerk removes (rotation or
# revocation) stops verifying within this time (AUTH-04); verification also
# keeps working this long through a Clerk outage (§16.4).
_JWKS_LIFESPAN_SECONDS = 3_600.0
# Past this age, one request refreshes the key set while every request keeps
# using it, so a healthy instance never reaches the hard expiry.
_JWKS_REFRESH_AHEAD_SECONDS = _JWKS_LIFESPAN_SECONDS * 3 / 4
# At most one fetch per interval, successful or not: neither a flood of tokens
# with unknown key IDs nor a Clerk outage turns into one fetch per request.
_JWKS_MIN_REFRESH_INTERVAL_SECONDS = 5.0
_JWKS_TIMEOUT_SECONDS = 3.0
# While a usable key set is cached, the requests with an unknown key ID that may
# wait for a fetch in flight. The rest get 503 at once, so made-up key IDs cannot
# park request threads (§16.4).
_JWKS_MAX_WAITERS = 4
# With no usable key set, every request needs the fetch in flight, so more may
# wait for it, still well under the 40 request threads (db.REQUEST_THREADS). After
# a recent failed attempt (an outage), none wait.
_JWKS_MAX_COLD_WAITERS = 16
# A failed attempt this recent means an outage is ongoing: while requests keep
# coming, attempts are _JWKS_MIN_REFRESH_INTERVAL_SECONDS apart. An older one,
# followed by a quiet spell, is not taken for an outage.
_JWKS_RECENT_FAILURE_SECONDS = 30.0
_AUTH_UNAVAILABLE = "Authentication service is unavailable."

_DIRECTORY_UNAVAILABLE = "Organization directory is unavailable."
# After a failed directory read, reads fail fast for this long instead of each
# one waiting out the timeout during an outage (§16.4).
_DIRECTORY_COOLDOWN_SECONDS = 5.0
# Clerk's largest page for this endpoint. The page bound keeps one read bounded,
# and a read whose every page is full may go on, so it is refused: a user's
# memberships are read only if there are at most 4,999.
_MEMBERSHIP_PAGE_SIZE = 500
_MEMBERSHIP_MAX_PAGES = 10
# The most one user's record may weigh before the answer is taken for something else. Clerk caps each of a user's
# metadata at kilobytes.  # pack:api-keys
_USER_MAX_BYTES = 1_048_576  # pack:api-keys


def fetch_jwks(url: str, *, transport: httpx.BaseTransport | None = None) -> object:
    """GET the key set document: short timeout, no redirects."""
    with httpx.Client(timeout=_JWKS_TIMEOUT_SECONDS, follow_redirects=False, transport=transport) as client:
        response = client.get(url)
        response.raise_for_status()
        return response.json()


@dataclass(frozen=True, slots=True)
class _KeySnapshot:
    keys: Mapping[str, Any]  # key ID -> public key
    fetched_at: float  # monotonic; taken before the fetch, so a slow fetch never looks fresher


class JwksKeySet:
    """The issuer's signing keys, cached with a bounded lifetime (AUTH-04).

    The cache is one immutable snapshot, read without a lock: a request whose
    key is cached never waits on Clerk (§16.4). Fetches are single-flight and
    throttled, and a failed or unusable fetch never replaces a good snapshot.
    Waiting for a fetch in flight is bounded, so no flood of tokens can park
    every request thread: while a usable snapshot exists, a few requests wait;
    without one, more may wait, since every request needs the fetch, unless
    an attempt failed in the last 30 s (an outage), when none wait. Past the
    bound, a request gets 503 at once, and the refusal is logged. The refresh
    ahead of expiry runs on its own thread. Once the snapshot expires without
    a successful refresh, verification fails closed.
    """

    def __init__(
        self,
        url: str,
        *,
        fetch: Callable[[], object] | None = None,
        clock: Callable[[], float] = time.monotonic,
        in_background: Callable[[Callable[[], None]], None] | None = None,
    ) -> None:
        self._fetch = fetch or (lambda: fetch_jwks(url))
        self._clock = clock
        self._in_background = in_background or _start_daemon_thread
        self._lock = threading.Lock()
        self._snapshot: _KeySnapshot | None = None
        self._last_attempt: float | None = None  # guarded by _lock
        self._last_attempt_failed = False  # written under _lock
        self._last_failure = float("-inf")  # monotonic, when a failed attempt last ended; written under _lock
        self._waiting = 0  # guarded by _waiting_lock
        self._waiting_lock = threading.Lock()

    def signing_key(self, kid: str) -> Any:
        snapshot = self._snapshot
        if snapshot is not None and self._usable(snapshot):
            key = snapshot.keys.get(kid)
            if key is not None:
                if self._age(snapshot) >= _JWKS_REFRESH_AHEAD_SECONDS:
                    self._refresh_in_background()
                return key
        # An unknown key ID (Clerk may have rotated its keys), or no valid set.
        if self._acquire_for_refresh():
            self._refresh_holding_lock()
        snapshot = self._snapshot
        if snapshot is None or not self._usable(snapshot):
            raise DependencyUnavailableError(_AUTH_UNAVAILABLE)
        key = snapshot.keys.get(kid)
        if key is None:
            if self._last_attempt_failed:
                # The key may be one Clerk rotated in while its key set cannot
                # be read: an outage, not proof that the token is bad.
                raise DependencyUnavailableError(_AUTH_UNAVAILABLE)
            raise AuthenticationError()
        return key

    def _acquire_for_refresh(self) -> bool:
        """Take the fetch lock, or wait for the fetch holding it if fewer than the bound already do."""
        if self._lock.acquire(blocking=False):
            return True
        bound = self._waiter_bound()
        with self._waiting_lock:
            admitted = self._waiting < bound
            if admitted:
                self._waiting += 1
        if not admitted:  # logged outside the lock, so a slow log write never holds up the waiters
            logger.warning("clerk_jwks_waiters_exhausted", extra={"limit": bound})
            raise DependencyUnavailableError(_AUTH_UNAVAILABLE)
        try:
            return self._lock.acquire(timeout=_JWKS_TIMEOUT_SECONDS)
        finally:
            with self._waiting_lock:
                self._waiting -= 1

    def _waiter_bound(self) -> int:
        """How many requests may wait for the fetch in flight."""
        if self._usable(self._snapshot):
            return _JWKS_MAX_WAITERS
        if self._clock() - self._last_failure < _JWKS_RECENT_FAILURE_SECONDS:
            return 0  # an outage: the attempt in flight most likely fails too
        return _JWKS_MAX_COLD_WAITERS

    def _usable(self, snapshot: _KeySnapshot | None) -> bool:
        return snapshot is not None and self._age(snapshot) < _JWKS_LIFESPAN_SECONDS

    def _age(self, snapshot: _KeySnapshot) -> float:
        return self._clock() - snapshot.fetched_at

    def _throttled(self, now: float) -> bool:
        return self._last_attempt is not None and now - self._last_attempt < _JWKS_MIN_REFRESH_INTERVAL_SECONDS

    def _refresh_in_background(self) -> None:
        """Start a refresh on its own thread, unless one is running or was attempted just now."""
        if not self._lock.acquire(blocking=False):
            return
        if self._throttled(self._clock()):
            self._lock.release()
            return
        handed_off = False

        def refresh() -> None:
            nonlocal handed_off
            handed_off = True  # from here on, the refresh releases the lock
            self._refresh_holding_lock()

        try:
            self._in_background(refresh)
        except BaseException:
            if not handed_off:  # the thread never started
                self._lock.release()
            raise

    def _refresh_holding_lock(self) -> None:
        """Fetch the key set unless a fetch was attempted just now, then release the lock.

        A thread that waited for the lock while another fetched finds that
        attempt within the interval, and uses its result instead of fetching.
        """
        try:
            started = self._clock()
            if self._throttled(started):
                return
            self._last_attempt = started
            keys = self._load()
            self._last_attempt_failed = not keys
            if keys:
                self._snapshot = _KeySnapshot(keys, started)
            else:
                self._last_failure = self._clock()
        finally:
            self._lock.release()

    def _load(self) -> dict[str, Any]:
        try:
            document = self._fetch()
            if not isinstance(document, dict):
                raise TypeError("the key set is not a JSON object")
            jwk_set = PyJWKSet.from_dict(document)
        except (httpx.HTTPError, ValueError, TypeError, jwt.PyJWTError) as exc:
            logger.warning("clerk_jwks_refresh_failed", extra={"error": type(exc).__name__})
            return {}
        keys = {
            jwk.key_id: jwk.key
            for jwk in jwk_set.keys
            # RS256 is the only accepted algorithm (AUTH-02), so only RSA keys can verify.
            if isinstance(jwk.key_id, str)
            and jwk.key_id
            and jwk.key_type == "RSA"
            and jwk.public_key_use in ("sig", None)
        }
        if not keys:
            logger.warning("clerk_jwks_refresh_failed", extra={"error": "no signing keys"})
        return keys


def _start_daemon_thread(work: Callable[[], None]) -> None:
    threading.Thread(target=work, name="jwks-refresh", daemon=True).start()


class _TimeClaimMalformedError(jwt.DecodeError):
    """A time claim (``exp``, ``nbf``, ``iat``) that is present and no JSON number, in a token the issuer signed."""


class _StrictTimesJWT(jwt.PyJWT):
    """PyJWT, but a token whose time claims are not all JSON numbers is refused before PyJWT reads them (AUTH-01).

    PyJWT reads a time with ``int()``, so it takes ``"1700000000"`` for that time and ``true`` for a second past 1970,
    and it reads a null ``exp`` or ``iat`` as a missing claim; ``@clerk/backend`` requires numbers. The check is made
    where PyJWT decodes the payload, a step it documents for subclasses to replace: after the signature verified, so
    only a token the issuer signed is looked at, and before any claim is validated.
    """

    def _decode_payload(self, decoded: dict[str, Any]) -> dict[str, Any]:
        payload = super()._decode_payload(decoded)
        if any(claim in payload and not _is_json_number(payload[claim]) for claim in _TIME_CLAIMS):
            raise _TimeClaimMalformedError("a time claim is no JSON number")
        return payload


# Both verifiers decode with this instead of ``jwt.decode``.
_strict_jwt = _StrictTimesJWT()


def _is_json_number(value: object) -> TypeGuard[int | float]:
    """A JSON number: an int or a finite float, never a boolean (an int in Python), a string or a null. Python's JSON
    reader also yields NaN and the infinities, which are no JSON numbers."""
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    return isinstance(value, float) and math.isfinite(value)


def _expires_after_issue(claims: Mapping[str, Any]) -> bool:
    """Whether ``exp`` is after ``iat``, compared as written (fractions included): a token that expires at or before
    the time it was issued was never valid (AUTH-01, decided by the owner on 2026-12-16). Both are required, and
    numbers once they decode; anything else is refused all the same."""
    exp, iat = claims.get("exp"), claims.get("iat")
    return _is_json_number(exp) and _is_json_number(iat) and exp > iat


class ClerkTokenVerifier:
    """Verifies Clerk session tokens server-side (AUTH-01 to AUTH-04)."""

    def __init__(
        self,
        *,
        issuer: str,
        authorized_parties: Sequence[str],
        jwt_public_key: str | None = None,
        key_set: JwksKeySet | None = None,
        audience: str | None = None,
    ) -> None:
        if not authorized_parties:
            raise ValueError("at least one authorized party is required")
        self._issuer = issuer
        self._audience = audience
        self._authorized_parties = frozenset(p.rstrip("/") for p in authorized_parties)
        self._public_key = jwt_public_key
        self._key_set = key_set or JwksKeySet(f"{issuer}/.well-known/jwks.json")
        self._azp_logged_at = -_REFUSAL_LOG_INTERVAL_SECONDS
        self._token_logged_at = -_REFUSAL_LOG_INTERVAL_SECONDS

    def verify(self, token: str) -> VerifiedIdentity:
        if not token or len(token) > _MAX_TOKEN_LENGTH:
            raise AuthenticationError()
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise AuthenticationError() from exc
        if header.get("alg") not in _ALGORITHMS:
            raise AuthenticationError()

        key = self._signing_key(header)
        try:
            claims = _strict_jwt.decode(
                token,
                key=key,
                algorithms=_ALGORITHMS,
                issuer=self._issuer,
                audience=self._audience,
                leeway=_CLOCK_SKEW_SECONDS,
                # Clerk's default session token has no `aud`, and PyJWT refuses one it was not asked to check.
                options={"require": ["exp", "iat", "sub", "iss"], "verify_aud": self._audience is not None},
            )
        except _TimeClaimMalformedError as exc:
            self._log_token_refused("time_claim_malformed")
            raise AuthenticationError() from exc
        except jwt.PyJWTError as exc:
            raise AuthenticationError() from exc

        azp = claims.get("azp")
        if not isinstance(azp, str) or azp.rstrip("/") not in self._authorized_parties:
            self._log_azp_refused(azp)
            raise AuthenticationError()
        if not _expires_after_issue(claims):
            self._log_token_refused("lifetime_not_positive")
            raise AuthenticationError()
        sub, sid = self._session_token_ids(header, claims)
        if claims.get("sts") == "pending":
            # A session with an unfinished required step (for example, choosing
            # an organization). Clerk's SDKs treat it as signed out by default.
            raise AuthenticationError()
        return VerifiedIdentity(
            external_user_id=sub,
            session_id=sid,
            active_org_id=_active_org_id(claims),
            actor_external_id=_actor_id(claims),
        )

    def _session_token_ids(self, header: Mapping[str, Any], claims: Mapping[str, Any]) -> tuple[str, str]:
        """The user ID and the session ID of a session token; any other token Clerk signs is refused (AUTH-01).

        The keys that sign session tokens also sign a JWT template's tokens (any claims, often long-lived, with no
        session), machine tokens and OAuth access tokens, and ``azp`` and ``sub`` can be set on any of them. A session
        token has what they lack. In the header, as ``@clerk/backend`` 3.28 decides on its session path: ``typ`` absent
        or ``JWT``, and ``cat`` the session category (a ``cat`` that is absent, ``null`` or any other is refused). In
        the claims: a ``sid`` and a ``sub`` in the format of a user ID.
        """
        sub, sid = claims.get("sub"), claims.get("sid")
        if "typ" in header and header["typ"] != _JWT_TYPE:
            cause = "token_type"
        elif "cat" not in header:
            cause = "token_category_missing"
        elif header["cat"] != _SESSION_CATEGORY:
            cause = "token_category"
        elif not isinstance(sid, str) or not sid:
            cause = "session_missing"
        elif not isinstance(sub, str) or not is_valid_external_user_id(sub):
            cause = "subject_malformed"
        else:
            return sub, sid
        self._log_token_refused(cause)
        raise AuthenticationError()

    def _log_azp_refused(self, azp: object) -> None:
        """Say why a validly signed token was refused, which is otherwise an anonymous 401: for example
        the origin of a preview deployment that CLERK_AUTHORIZED_PARTIES does not list. The cause class
        and, if it looks like an origin, the claim's origin; never the token."""
        now = time.monotonic()
        if now - self._azp_logged_at < _REFUSAL_LOG_INTERVAL_SECONDS:
            return
        self._azp_logged_at = now
        logger.warning(
            "clerk_azp_refused",
            extra={
                "cause": "azp_not_authorized" if isinstance(azp, str) else "azp_missing",
                "azp": azp if isinstance(azp, str) and _ORIGIN_LIKE.fullmatch(azp) else None,
            },
        )

    def _log_token_refused(self, cause: str) -> None:
        """Say why a validly signed token was refused as no session token, or for its times, which is otherwise an
        anonymous 401: for example a JWT template's token sent where a session token belongs, or an expiry that is a
        string. The cause only; never the token or a claim."""
        now = time.monotonic()
        if now - self._token_logged_at < _REFUSAL_LOG_INTERVAL_SECONDS:
            return
        self._token_logged_at = now
        logger.warning("clerk_token_refused", extra={"cause": cause})

    def _signing_key(self, header: Mapping[str, Any]) -> Any:
        if self._public_key:
            return self._public_key
        kid = header.get("kid")
        if not isinstance(kid, str) or not kid:
            raise AuthenticationError()
        return self._key_set.signing_key(kid)


def _actor_id(claims: Mapping[str, Any]) -> str | None:
    """Who acts as the user, from the ``act`` claim of an impersonation or an actor token.

    Clerk adds it when the session was started by someone else: a dashboard
    impersonation, a Backend API actor token, or an agent task. Its ``sub`` is
    the actor. A claim in any other shape is a token this verifier does not
    understand, so it is refused as an invalid token.
    """
    act = claims.get("act")
    if act is None:
        return None
    actor = act.get("sub") if isinstance(act, dict) else None
    if not isinstance(actor, str) or not 0 < len(actor) <= _MAX_ACTOR_ID_LENGTH:
        raise AuthenticationError()
    return actor


def _active_org_id(claims: Mapping[str, Any]) -> str | None:
    """The session's active organization: ``o.id`` in Clerk's v2 session token, ``org_id`` in v1."""
    org = claims.get("o")
    value = org.get("id") if isinstance(org, dict) else claims.get("org_id")
    return value if isinstance(value, str) and value else None


class ClerkRejected(Exception):  # noqa: N818 -- a cause, not an error a caller handles
    """The Clerk Backend API refused the secret key (401, 403) or has no such path (404): the cause of the error the
    caller sees, so the log says which."""

    def __init__(self, status: int) -> None:
        super().__init__(f"the Clerk Backend API answered {status}")
        self.status = status


class ClerkMembershipDirectory:
    """Reads a user's organization memberships from the Clerk Backend API."""

    def __init__(
        self,
        *,
        secret_key: str,
        api_url: str,
        timeout_seconds: float = 5.0,
        clock: Callable[[], float] = time.monotonic,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        # An http address is this machine's (the settings see to it): a proxy the environment names would be sent the
        # secret key in clear text.
        self._client = httpx.Client(
            base_url=api_url.rstrip("/"),
            headers={"Authorization": f"Bearer {secret_key}"},
            timeout=timeout_seconds,
            transport=transport,
            trust_env=trust_env_for(api_url),
        )
        self._clock = clock
        self._unavailable_until = float("-inf")
        self._unavailable_for_keys_until = float("-inf")  # pack:api-keys
        self._timeout_seconds = timeout_seconds  # pack:api-keys

    def list_user_memberships(self, external_user_id: str) -> list[ExternalMembership]:
        if self._clock() < self._unavailable_until:
            raise DependencyUnavailableError(_DIRECTORY_UNAVAILABLE)
        try:
            return self._read(external_user_id)
        except MembershipListTooLargeError:
            raise  # one user's list, not an outage: every other read goes on
        except DependencyUnavailableError:
            self._unavailable_until = self._clock() + _DIRECTORY_COOLDOWN_SECONDS
            raise

    def _read(self, external_user_id: str) -> list[ExternalMembership]:
        memberships: list[ExternalMembership] = []
        offset = 0
        limit = _MEMBERSHIP_PAGE_SIZE
        for _ in range(_MEMBERSHIP_MAX_PAGES):
            try:
                response = self._client.get(
                    f"/v1/users/{external_user_id}/organization_memberships",
                    params={"limit": limit, "offset": offset},
                )
            except httpx.HTTPError as exc:
                raise DependencyUnavailableError(_DIRECTORY_UNAVAILABLE) from exc
            if response.status_code == 404 and _is_clerk_error(response):
                return []  # Clerk knows no such user
            if response.status_code >= 400:
                logger.warning("clerk_directory_error", extra={"status_code": response.status_code})
                # A refused secret key, or an address that is not the Backend API, fails every request alike: an outage
                # here, named by the probe's key check.
                cause = ClerkRejected(response.status_code) if response.status_code in (401, 403, 404) else None
                raise DependencyUnavailableError(_DIRECTORY_UNAVAILABLE) from cause
            try:
                body = response.json()
                items: Any = body.get("data") if isinstance(body, dict) else body
                if not isinstance(items, list):  # "" and {} iterate as "no memberships", and every row would go
                    raise ValueError("no list of memberships")
                page = [_membership(item) for item in items]
            except (ValueError, TypeError, AttributeError) as exc:
                # A malformed answer is an outage: never a 500, and never a
                # partial read that would remove the memberships it lacks.
                logger.warning("clerk_directory_malformed", extra={"status_code": response.status_code})
                raise DependencyUnavailableError(_DIRECTORY_UNAVAILABLE) from exc
            memberships += page
            if len(page) < limit:
                return memberships
            offset += limit
        # Every page was full, so the list may go on. Applying it would remove the memberships it lacks.
        logger.warning("clerk_directory_truncated", extra={"pages": _MEMBERSHIP_MAX_PAGES})
        raise MembershipListTooLargeError()

    # pack:api-keys:start
    def user_may_sign_in(self, external_user_id: str) -> bool:
        """``GET /v1/users/{user_id}``: False for a user Clerk marks ``banned`` or ``deprovisioned``, or does not know
        (a 404 with its error document): those whose sessions Clerk ends. ``locked`` is not read: a lock only stops new
        sign-ins, and anyone who knows a sign-in identifier can cause one. An answer that does not say clearly is an
        outage, never a yes.

        Built from Clerk's Backend User object (https://clerk.com/docs/reference/backend/types/backend-user), its
        Backend API specification, operation ``GetUser``
        (https://github.com/clerk/openapi-specs/blob/main/bapi/2026-11-18.yml), and its pages on banning and locking a
        user (https://clerk.com/docs/reference/backend/user/ban-user and .../lock-user), all read 2026-12-25; never
        observed against a real instance.
        """
        return self._read_for_a_key(lambda: self._read_user(external_user_id))

    def list_memberships_for_a_key(self, external_user_id: str) -> list[ExternalMembership]:
        return self._read_for_a_key(lambda: self._read(external_user_id))

    def _read_for_a_key[T](self, read: Callable[[], T]) -> T:
        """What only a request with a key asks. Its failures open a breaker of their own, so that no key makes the
        membership read of a session fail; the breaker of those holds it back too, as a provider that is down does."""
        if self._clock() < max(self._unavailable_until, self._unavailable_for_keys_until):
            raise DependencyUnavailableError(_DIRECTORY_UNAVAILABLE)
        try:
            return read()
        except MembershipListTooLargeError:
            raise  # one user's list, not an outage
        except DependencyUnavailableError:
            self._unavailable_for_keys_until = self._clock() + _DIRECTORY_COOLDOWN_SECONDS
            raise

    def _read_user(self, external_user_id: str) -> bool:
        # The whole answer within one timeout, as it was sent: a read that drips holds a provider read in flight.
        deadline = self._clock() + self._timeout_seconds
        try:
            with self._client.stream(
                "GET", f"/v1/users/{external_user_id}", headers={"Accept-Encoding": "identity"}
            ) as response:
                try:
                    content = b"".join(read_bounded(response, deadline, _USER_MAX_BYTES, clock=self._clock))
                except UnreadAnswerError as exc:  # compressed although not asked, or past the bound
                    logger.warning("clerk_directory_malformed", extra={"status_code": response.status_code})
                    raise DependencyUnavailableError(_DIRECTORY_UNAVAILABLE) from exc
        except httpx.HTTPError as exc:
            raise DependencyUnavailableError(_DIRECTORY_UNAVAILABLE) from exc
        status = response.status_code
        if status == 404 and _is_clerk_error(httpx.Response(status, content=content)):
            return False  # Clerk knows no such user
        if status != 200:
            logger.warning("clerk_directory_error", extra={"status_code": status})
            cause = ClerkRejected(status) if status in (401, 403, 404) else None
            raise DependencyUnavailableError(_DIRECTORY_UNAVAILABLE) from cause
        body = parsed(content)
        try:
            if not isinstance(body, dict) or body.get("id") != external_user_id:
                raise ValueError("not the user asked for")
            flags = (body["banned"], body.get("deprovisioned", False))
            if not all(isinstance(flag, bool) for flag in flags):
                raise ValueError("a restriction that is not true or false")
        except (ValueError, KeyError) as exc:
            logger.warning("clerk_directory_malformed", extra={"status_code": status})
            raise DependencyUnavailableError(_DIRECTORY_UNAVAILABLE) from exc
        return not any(flags)

    # pack:api-keys:end
    def signing_keys(self) -> tuple[SigningKey, ...]:
        """The keys the secret key's instance signs session tokens with (``GET /v1/jwks``), for the probe."""
        try:
            response = self._client.get("/v1/jwks")
        except httpx.HTTPError as exc:
            raise DependencyUnavailableError(_DIRECTORY_UNAVAILABLE) from exc
        status = response.status_code
        if status in (401, 403):
            raise ProviderRejectedError(
                f"The Clerk Backend API refused CLERK_SECRET_KEY ({status}): set the secret key of the instance the "
                "publishable key names (Clerk Dashboard > API keys)."
            ) from ClerkRejected(status)
        if status == 404:
            raise ProviderRejectedError(
                "CLERK_API_URL does not lead to the Clerk Backend API (it has no /v1/jwks): leave CLERK_API_URL "
                "unset, or set it to https://api.clerk.com."
            ) from ClerkRejected(status)
        if status >= 400:
            logger.warning("clerk_directory_error", extra={"status_code": status})
            raise DependencyUnavailableError(_DIRECTORY_UNAVAILABLE)
        try:
            return signing_keys_of(response.json())
        except ValueError as exc:
            logger.warning("clerk_directory_malformed", extra={"status_code": status})
            raise DependencyUnavailableError(_DIRECTORY_UNAVAILABLE) from exc

    def close(self) -> None:
        self._client.close()


class ClerkInstanceKeys:
    """The key sets the probe compares: the Backend API's for the secret key (through the directory's client), the
    Frontend API's for the publishable key (where the verifier fetches it), and ``CLERK_JWT_KEY``."""

    def __init__(
        self,
        directory: ClerkMembershipDirectory,
        issuer: str,
        jwt_public_key: str | None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._directory = directory
        self._jwks_url = f"{issuer}/.well-known/jwks.json"
        self._jwt_public_key = jwt_public_key
        self._transport = transport

    def read(self) -> InstanceKeys:
        backend = self._directory.signing_keys()
        try:
            frontend = signing_keys_of(fetch_jwks(self._jwks_url, transport=self._transport))
        except (httpx.HTTPError, ValueError) as exc:
            raise DependencyUnavailableError(_AUTH_UNAVAILABLE) from exc
        configured = None
        if self._jwt_public_key:
            key = serialization.load_pem_public_key(self._jwt_public_key.encode())  # validated at startup
            if isinstance(key, rsa.RSAPublicKey):
                configured = SigningKey(None, key.public_numbers().n)
        return InstanceKeys(backend, frontend, configured)


def signing_keys_of(document: object) -> tuple[SigningKey, ...]:
    """The RSA keys of a JWKS document. Raises ``ValueError`` for a document that is not one."""
    keys = document.get("keys") if isinstance(document, dict) else None
    if not isinstance(keys, list):
        raise ValueError("not a key set")
    found = []
    for key in keys:
        if not isinstance(key, dict) or key.get("kty") != "RSA" or not isinstance(key.get("n"), str):
            continue  # another kind of key: not one Clerk signs session tokens with
        encoded = key["n"] + "=" * (-len(key["n"]) % 4)
        try:
            modulus = int.from_bytes(base64.b64decode(encoded, altchars=b"-_", validate=True), "big")
        except (binascii.Error, ValueError) as exc:
            raise ValueError("a malformed modulus") from exc
        if not modulus:
            raise ValueError("an empty modulus")
        kid = key.get("kid")
        found.append(SigningKey(kid if isinstance(kid, str) and kid else None, modulus))
    return tuple(found)


def _is_clerk_error(response: httpx.Response) -> bool:
    """Whether the answer is the Backend API's error document (``{"errors": [...]}``). A 404 without one comes from a
    wrong address or something in between, which would answer it for every user."""
    try:
        body = response.json()
    except ValueError:
        return False
    return isinstance(body, dict) and isinstance(body.get("errors"), list)


def _membership(item: Any) -> ExternalMembership:
    org_id = (
        item["organization"]["id"] if isinstance(item, dict) and isinstance(item.get("organization"), dict) else None
    )
    if not isinstance(org_id, str) or not org_id:
        raise ValueError("a membership without an organization ID")
    return ExternalMembership(org_id, role_from_external(str(item.get("role", ""))))


class ClerkWebhookVerifier:
    """Verifies Svix-signed Clerk webhooks on the raw body (SEC-13)."""

    def __init__(self, signing_secret: str) -> None:
        self._signing_secret = signing_secret

    def verify(self, payload: bytes, headers: Mapping[str, str]) -> IdentityWebhookEvent:
        lowered = {k.lower(): v for k, v in headers.items()}
        svix_headers: dict[str, str] = {
            k: lowered[k] for k in ("svix-id", "svix-timestamp", "svix-signature") if k in lowered
        }
        if len(svix_headers) != 3:
            raise WebhookSignatureError()
        # Imported here, not at the top: ``import svix`` loads the package's whole API client (about 300 modules), a
        # sixth of a cold start, for the one route that verifies a delivery (tests/unit/test_startup_imports.py).
        from svix.webhooks import Webhook, WebhookVerificationError

        webhook = Webhook(self._signing_secret)
        try:
            webhook.verify(payload, svix_headers)
        except (WebhookVerificationError, ValueError) as exc:
            # Malformed signature headers and non-UTF-8 bodies raise ValueError
            # (UnicodeDecodeError is one); unauthenticated input is never a 500.
            raise WebhookSignatureError() from exc
        try:
            body = json.loads(payload)
        except json.JSONDecodeError as exc:
            raise WebhookSignatureError() from exc
        data = body.get("data") if isinstance(body, dict) else None
        event_type = body.get("type") if isinstance(body, dict) else None
        if not isinstance(data, dict) or not isinstance(event_type, str):
            raise WebhookSignatureError()
        return IdentityWebhookEvent(event_id=svix_headers["svix-id"], event_type=event_type, data=data)
