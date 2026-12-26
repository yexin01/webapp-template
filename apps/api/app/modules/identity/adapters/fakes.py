"""In-process identity adapters for mock mode and tests. Never selected in production."""

from __future__ import annotations

import threading

from app.kernel.errors import AuthenticationError, DependencyUnavailableError
from app.kernel.http.agent_tools import AgentIdentity  # pack:mcp
from app.kernel.tenancy import VerifiedIdentity
from app.modules.identity.domain import ExternalMembership


class StaticMembershipDirectory:
    """Membership directory backed by a dictionary (tests and mock mode)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._memberships: dict[str, list[ExternalMembership]] = {}
        self.available = True
        self.calls = 0
        # pack:api-keys:start
        self.barred: set[str] = set()  # barred: banned, deprovisioned or unknown
        self.account_reads = 0
        # pack:api-keys:end

    def list_user_memberships(self, external_user_id: str) -> list[ExternalMembership]:
        with self._lock:
            self.calls += 1
            if not self.available:
                raise DependencyUnavailableError("Organization directory is unavailable.")
            return list(self._memberships.get(external_user_id, []))

    # pack:api-keys:start
    def user_may_sign_in(self, external_user_id: str) -> bool:
        with self._lock:
            self.account_reads += 1
            if not self.available:
                raise DependencyUnavailableError("Organization directory is unavailable.")
            return external_user_id not in self.barred

    def list_memberships_for_a_key(self, external_user_id: str) -> list[ExternalMembership]:
        return self.list_user_memberships(external_user_id)

    # pack:api-keys:end
    def set(self, external_user_id: str, memberships: list[ExternalMembership]) -> None:
        with self._lock:
            self._memberships[external_user_id] = list(memberships)


# pack:mcp:start
class RejectingAgentVerifier:
    """Used for MCP when Clerk is not configured (APP_ENV=test only): every access token is rejected."""

    def verify(self, token: str) -> AgentIdentity:
        raise AuthenticationError()


# pack:mcp:end
class RejectingVerifier:
    """Used when authentication is not configured: every token is rejected."""

    def verify(self, token: str) -> VerifiedIdentity:
        raise AuthenticationError()
