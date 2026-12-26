"""A key a program sends where a person's browser sends a session token, and who may answer for one.

``AuthDeps.authenticate`` asks here first. Without a module that issues keys nothing is recognized, so every token is
verified as a session token and a key is refused like any other string (401). What a verified key stands for is a
``VerifiedIdentity`` with a ``KeyGrant``: the same user as a session, in one context, with some of the permissions.

Whether a route takes a key follows from what it declares (``app.kernel.http.auth.admit_key``): nothing else decides it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from app.kernel.errors import AuthenticationError
from app.kernel.tenancy import VerifiedIdentity


@dataclass(frozen=True, slots=True)
class VerifiedKey:
    """A key ``verify`` found good, with this request counted against it."""

    identity: VerifiedIdentity  # with its ``KeyGrant``
    # The key has asked too often: the seconds to wait, for the 429 of a route that takes the key.
    retry_after_seconds: int | None = None


class AccessKeys(Protocol):
    def recognizes(self, token: str) -> bool:
        """Whether a bearer token is written as a key is. One that is not goes to the session verifier."""
        ...

    def verify(self, token: str) -> VerifiedKey:
        """The identity the key stands for, with its ``KeyGrant``, after counting the request against the key, whether
        or not its route takes it and whatever the request does afterwards. ``AuthenticationError`` for a key that is
        not good (unknown, expired, revoked), which counts nothing. It does not say whether the user still belongs to
        the key's organization: the context resolver does, as for a session (TEN-07)."""
        ...


class NoAccessKeys:
    """The contract where nothing issues keys: it recognizes none."""

    def recognizes(self, token: str) -> bool:
        return False

    def verify(self, token: str) -> VerifiedKey:
        raise AuthenticationError()


class AccessKeyOutlet:
    """The ``AccessKeys`` the platform is handed: it passes each question to what is connected to it, which recognizes
    nothing until a module that issues keys connects. Identity keeps the outlet when it is built, so that such a module
    may be built after it."""

    def __init__(self) -> None:
        self._keys: AccessKeys = NoAccessKeys()
        self.connected = False

    def connect(self, keys: AccessKeys) -> None:
        self._keys = keys
        self.connected = True

    def recognizes(self, token: str) -> bool:
        return self._keys.recognizes(token)

    def verify(self, token: str) -> VerifiedKey:
        return self._keys.verify(token)
