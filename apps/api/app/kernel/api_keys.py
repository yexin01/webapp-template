"""Keys that let a program read the app's API (the api-keys pack, KEY-01 to KEY-12): what the sign-in and the pack agree
on.

A route takes a key only when it says so (``requires(PERMISSION, accepts_api_key=True)``, ``app.kernel.http.auth``).
While keys are on, the sign-in asks the kernel's ``ApiKeysOutlet``, which the pack connects to, whether a bearer token
is offered as a key; while they are off there is no outlet. A request that a key signs in is a ``KeyIdentity``: it
holds the context the key was made in, restricted to what the key may read, and it runs in read-only transactions
(``app.kernel.http.api_keys``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from app.kernel.authorization import Permission, note_context
from app.kernel.errors import AuthenticationError
from app.kernel.tenancy import TenantContext, VerifiedIdentity


@dataclass(frozen=True, slots=True, kw_only=True)
class KeyIdentity(VerifiedIdentity):
    """The identity of a request that an API key made: the key's owner, and the context the key was made in,
    restricted to the permissions the key holds (``TenantContext.restricted_to``)."""

    context: TenantContext
    key_id: UUID

    def context_for(self, external_org_id: str | None) -> TenantContext:
        """The key's context, for a route of that context (None: a route without ``{org_id}``). A key answers only the
        paths of its own context: any other is refused as an unknown token."""
        if external_org_id != self.context.external_org_id:
            raise AuthenticationError()
        note_context(self.context)
        return self.context


class ApiKeys(Protocol):
    """The pack's part of the sign-in."""

    def claims(self, token: str) -> bool:
        """Whether ``token`` is offered as a key. Such a token is never checked as a session token."""
        ...

    def admit(self, token: str, accepted: Permission | None) -> Permission:
        """What can be said of a request with ``token`` before anything is read. ``accepted`` is the permission its
        route takes a key for, None for a route that takes none: it is returned, or ``AuthenticationError`` is raised
        for such a route and for a token that has not the form of a key. It never waits."""
        ...

    def authenticate(
        self, token: str, accepted: Permission | None, external_org_id: str | None, request_id: str | None
    ) -> KeyIdentity:
        """The identity of a request made with ``token``, or ``AuthenticationError`` for every refusal but the key's
        own limit (``RateLimitedError``); what ``admit`` refuses, it refuses too. ``external_org_id`` is the
        organization of the request's path, None for none; ``request_id`` names the request in the audit log."""
        ...


class ApiKeysOutlet:
    """What the sign-in asks. No token is a key while nothing is connected to it."""

    def __init__(self) -> None:
        self._keys: ApiKeys | None = None

    def connect(self, keys: ApiKeys) -> None:
        self._keys = keys

    def claims(self, token: str) -> bool:
        return self._keys is not None and self._keys.claims(token)

    def admit(self, token: str, accepted: Permission | None) -> Permission:
        if self._keys is None:
            raise AuthenticationError()
        return self._keys.admit(token, accepted)

    def authenticate(
        self, token: str, accepted: Permission | None, external_org_id: str | None, request_id: str | None
    ) -> KeyIdentity:
        if self._keys is None:
            raise AuthenticationError()
        return self._keys.authenticate(token, accepted, external_org_id, request_id)
