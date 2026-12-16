"""Clerk OAuth access-token verification: the credential of the MCP endpoint (DEC-016).

An access token is not a session token. Besides the signature, the issuer and the times that sessions
get, it must say it is an access token (RFC 9068), be issued for this server's resource (RFC 8707; the
MCP authorization rule of 2026-07-28: a server accepts only tokens issued for it), and belong to a Clerk
user. Authorization stays in this application (spec §7): the scopes and the organizations in a token
only narrow what a tool may reach, and never grant anything.

The claim shapes read here (``client_id``, ``scp`` or ``scope``, ``org_id``, ``granted_orgs``) follow
Clerk's documentation and the source of ``@clerk/backend``, read on 2026-12-07. They are NOT VERIFIED
against a real Clerk instance, so a token in any other shape is refused rather than interpreted. So is the
``iss`` of an OAuth token: it must equal the issuer the API derives for sessions, and if Clerk's differs,
every token is refused, and the log says so (``clerk_access_token_refused``, cause ``issuer_mismatch``).

An access token is verified offline, so revoking a client's consent, or banning or locking the user, takes effect
for a token only when it expires; deleting the user takes effect once Clerk's ``user.deleted`` is processed, where
the user's context is resolved (AUTH-07). Its lifetime (``exp`` minus ``iat``) is therefore held to a ceiling,
``MCP_ACCESS_TOKEN_MAX_LIFETIME_SECONDS`` (a day by default and at most, the lifetime Clerk documents; decided by the
owner on 2026-12-12, DEC-016): a longer-lived token is refused, cause ``lifetime_exceeded``.

Where the SDK and the RFCs differ, this verifier takes the stricter reading:

- ``typ`` is compared exactly, as ``@clerk/backend`` compares it. RFC 7515 §4.1.9 calls a media type
  case-insensitive, so ``AT+JWT`` would pass under the RFC; Clerk writes it in lower case.
- ``scp`` that is present and ``null`` refuses the token. ``@clerk/backend`` reads ``scp ?? scope``, so it
  would fall back to ``scope``; a token that says both that it has no scope list and that it has one is
  not read either way. The same goes for a ``null`` ``scope`` or ``granted_orgs``.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Mapping
from typing import Any, Literal

import jwt

from app.kernel.errors import AuthenticationError
from app.kernel.http.agent_tools import AgentIdentity, canonical_resource, is_scope_token
from app.kernel.tenancy import VerifiedIdentity
from app.modules.identity.adapters.clerk import (
    _ALGORITHMS,
    _CLOCK_SKEW_SECONDS,
    _MAX_TOKEN_LENGTH,
    JwksKeySet,
    _actor_id,
    _expires_after_issue,
    _strict_jwt,
    _TimeClaimMalformedError,
)
from app.modules.identity.domain import is_valid_external_org_id, is_valid_external_user_id

logger = logging.getLogger(__name__)

# RFC 9068 §2.1, in either form, in the case Clerk writes and ``@clerk/backend`` accepts. A session token says
# ``JWT`` or nothing, so it can never pass as an access token.
_ACCESS_TOKEN_TYPES = frozenset({"at+jwt", "application/at+jwt"})
_MAX_AUDIENCES = 10
_MAX_SCOPES = 64
_MAX_GRANTED_ORGS = 20
# Printable ASCII, so no space and no control character.
_CLIENT_ID = re.compile(r"^[\x21-\x7e]{1,255}$")
# A refusal of a token the issuer signed is logged at most once per cause per interval, per verifier.
_REFUSAL_LOG_INTERVAL_SECONDS = 60.0

# Why a token the issuer signed was refused: the only text a refusal logs. A token that fails before its signature
# verifies (garbage, another algorithm or type, another key, expired) is refused without a word: anyone can send one.
RefusalCause = Literal[
    "issuer_mismatch",
    "claim_missing",
    "time_claim_malformed",
    "audience_mismatch",
    "lifetime_not_positive",
    "lifetime_exceeded",
    "subject_malformed",
    "client_id_malformed",
    "scope_malformed",
    "organizations_malformed",
    "actor_malformed",
]


class ClerkAccessTokenVerifier:
    """Verifies the OAuth access tokens Clerk issues to MCP clients, for one resource (DEC-016).

    On top of what sessions get (AUTH-01 to AUTH-04: the pinned algorithm, the key set, the issuer, the
    times) it requires:

    - ``typ`` ``at+jwt`` or ``application/at+jwt`` exactly (RFC 9068), which no session token carries;
    - ``exp``, ``iat`` and ``nbf``, where present, that are JSON numbers, checked before PyJWT reads them, as for
      sessions (decided by the owner on 2026-12-16);
    - an ``aud`` entry that names this resource, once both are in canonical form (RFC 8707);
    - an ``exp`` after the ``iat``, as for sessions (decided by the owner on 2026-12-16);
    - a lifetime, ``exp`` minus ``iat``, of at most ``max_lifetime_seconds``, both read as PyJWT reads them to check
      the times (``iat`` is required, so the lifetime is always known). The ceiling is taken as given: its bounds,
      60 to 86400 s, are those of the setting it comes from (``MCP_ACCESS_TOKEN_MAX_LIFETIME_SECONDS``);
    - a ``sub`` that is a Clerk user ID, so a machine (``mch_...``) is never provisioned as a user;
    - a bounded ``client_id``, a bounded number of scopes, each an RFC 6749 scope token, and well-formed
      organization IDs.

    A token in a shape this does not understand is refused as an invalid token. Every refusal is the same
    ``AuthenticationError`` and says nothing about why (AUTH-03); the operator's log does, for a token whose
    signature verified (``clerk_access_token_refused``, with the cause only). An organization the token names
    is checked against the membership mirror before it is used (DEC-009), so a wrong one grants nothing.
    """

    def __init__(
        self,
        *,
        issuer: str,
        resource: str,
        max_lifetime_seconds: int,
        jwt_public_key: str | None = None,
        key_set: JwksKeySet | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._issuer = issuer
        self._resource = canonical_resource(resource)  # a ValueError for a URL that is no resource stops startup
        self._max_lifetime_seconds = max_lifetime_seconds  # bounded where it is set (McpSettings)
        self._public_key = jwt_public_key
        self._key_set = key_set or JwksKeySet(f"{issuer}/.well-known/jwks.json")
        self._clock = clock
        self._logged_at: dict[RefusalCause, float] = {}  # bounded: one entry per cause

    def verify(self, token: str) -> AgentIdentity:
        if not token or len(token) > _MAX_TOKEN_LENGTH:
            raise AuthenticationError()
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise AuthenticationError() from exc
        # Before any key is looked up, so a token of another algorithm or type costs no key-set fetch.
        if header.get("alg") not in _ALGORITHMS or not _is_access_token_type(header.get("typ")):
            raise AuthenticationError()

        claims = self._signed_claims(token, header)
        # The issuer signed what follows, so a refusal from here on may log which rule the token broke.
        if not self._audience_names_resource(claims["aud"]):
            raise self._refused("audience_mismatch")
        if not _expires_after_issue(claims):
            raise self._refused("lifetime_not_positive")
        lifetime = _lifetime(claims)
        if lifetime is None or lifetime > self._max_lifetime_seconds:
            raise self._refused("lifetime_exceeded")
        sub = claims["sub"]
        if not isinstance(sub, str) or not is_valid_external_user_id(sub):
            raise self._refused("subject_malformed")
        client_id = claims.get("client_id")
        if not isinstance(client_id, str) or not _CLIENT_ID.fullmatch(client_id):
            raise self._refused("client_id_malformed")
        scopes = _scopes(claims)
        if scopes is None:
            raise self._refused("scope_malformed")
        organizations = _organizations(claims)
        if organizations is None:
            raise self._refused("organizations_malformed")
        try:
            actor = _actor_id(claims)
        except AuthenticationError as exc:
            raise self._refused("actor_malformed") from exc
        return AgentIdentity(
            identity=VerifiedIdentity(external_user_id=sub, actor_external_id=actor),
            client_id=client_id,
            scopes=scopes,
            granted_org_ids=organizations,
        )

    def _signed_claims(self, token: str, header: Mapping[str, Any]) -> dict[str, Any]:
        """The claims of a token whose signature, times and issuer verify. PyJWT checks the claims only after the
        signature, and the time claims' type is checked there too, so the causes logged here come from tokens the
        issuer signed."""
        key = self._signing_key(header)
        try:
            return _strict_jwt.decode(
                token,
                key=key,
                algorithms=_ALGORITHMS,
                issuer=self._issuer,
                leeway=_CLOCK_SKEW_SECONDS,
                # The audience is compared below, in canonical form, not by PyJWT's exact string comparison.
                options={"require": ["exp", "iat", "sub", "iss", "aud"], "verify_aud": False},
            )
        except _TimeClaimMalformedError as exc:
            raise self._refused("time_claim_malformed") from exc
        except jwt.InvalidIssuerError as exc:
            raise self._refused("issuer_mismatch") from exc
        except jwt.MissingRequiredClaimError as exc:
            raise self._refused("claim_missing") from exc
        except jwt.PyJWTError as exc:
            raise AuthenticationError() from exc

    def _refused(self, cause: RefusalCause) -> AuthenticationError:
        """The error for a token the issuer signed and this verifier refuses, after logging the cause.

        A refusal is otherwise an anonymous 401: an issuer or a resource that differs from Clerk's makes every
        call fail with nothing in the log. The cause only, never the token or a claim, and at most once per cause
        per interval, so a client that repeats one mistake cannot flood the log or hide another cause."""
        now = self._clock()
        last = self._logged_at.get(cause)
        if last is None or now - last >= _REFUSAL_LOG_INTERVAL_SECONDS:
            self._logged_at[cause] = now
            logger.warning("clerk_access_token_refused", extra={"cause": cause})
        return AuthenticationError()

    def _audience_names_resource(self, aud: object) -> bool:
        """Whether the token was issued for this resource: ``aud`` is one URL or a short list of them, and one is it."""
        entries = [aud] if isinstance(aud, str) else aud
        if not isinstance(entries, list) or not 0 < len(entries) <= _MAX_AUDIENCES:
            return False
        if not all(isinstance(entry, str) for entry in entries):
            return False
        return any(_canonical(entry) == self._resource for entry in entries)

    def _signing_key(self, header: Mapping[str, Any]) -> Any:
        if self._public_key:
            return self._public_key
        kid = header.get("kid")
        if not isinstance(kid, str) or not kid:
            raise AuthenticationError()
        return self._key_set.signing_key(kid)


def _is_access_token_type(typ: object) -> bool:
    """``at+jwt`` or ``application/at+jwt``, exactly: the comparison ``@clerk/backend`` makes (see the module)."""
    return isinstance(typ, str) and typ in _ACCESS_TOKEN_TYPES


def _lifetime(claims: Mapping[str, Any]) -> int | None:
    """``exp`` minus ``iat`` in whole seconds, each read as PyJWT read it to check the times (``int()``); ``None``
    when either cannot be read, which PyJWT has refused already, so the ceiling never meets an unknown lifetime."""
    try:
        return int(claims["exp"]) - int(claims["iat"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def _canonical(url: str) -> str | None:
    """The canonical form of an audience entry; ``None`` for one that is no resource URL, so it matches nothing."""
    try:
        return canonical_resource(url)
    except ValueError:
        return None


def _scopes(claims: Mapping[str, Any]) -> frozenset[str] | None:
    """What the user consented to: ``scp`` (a list) when the token has it, else ``scope`` (a string).

    A token with neither has no scopes. ``None`` for scopes that are malformed (a ``null`` included), too
    many, or not each a scope token (RFC 6749 §3.3), which refuses the whole token: a scope that is dropped
    quietly would change what the client may ask for. A ``scope`` string may separate its tokens with runs of
    spaces, which RFC 6749 does not: the separators carry nothing, and every token is still held to the grammar.
    """
    if "scp" in claims:
        scopes = claims["scp"]
        if not isinstance(scopes, list):
            return None
    elif "scope" in claims:
        scope = claims["scope"]
        if not isinstance(scope, str):
            return None
        scopes = [item for item in scope.split(" ") if item]
    else:
        return frozenset()
    if len(scopes) > _MAX_SCOPES or not all(is_scope_token(item) for item in scopes):
        return None
    return frozenset(scopes)


def _organizations(claims: Mapping[str, Any]) -> frozenset[str] | None:
    """The organizations the user chose at consent: ``org_id`` and ``granted_orgs``, which may list IDs or objects.

    Only well-formed IDs are kept, and the rest are dropped without a word: an ID names an organization
    and carries no role, and it is checked against the membership mirror before it is used. ``None`` for a
    ``granted_orgs`` that is no list or too long, which refuses the whole token.
    """
    named: list[Any] = [claims.get("org_id")]
    if "granted_orgs" in claims:
        granted = claims["granted_orgs"]
        if not isinstance(granted, list) or len(granted) > _MAX_GRANTED_ORGS:
            return None
        named += [entry.get("id") if isinstance(entry, dict) else entry for entry in granted]
    return frozenset(org for org in named if isinstance(org, str) and is_valid_external_org_id(org))
