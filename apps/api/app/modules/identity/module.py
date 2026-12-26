"""Wiring for the identity module."""

from __future__ import annotations

from collections.abc import (
    Callable,  # pack:mcp
    Mapping,
)
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

from app.kernel.diagnostics import IntegrationInfo, IntegrationKey, IntegrationMode
from app.kernel.http.agent_tools import AgentAuth, AgentTokenVerifier  # pack:mcp
from app.kernel.http.api_keys import KeySignIn  # pack:api-keys
from app.kernel.http.auth import AuthDeps
from app.kernel.infrastructure.config import CoreSettings
from app.kernel.jobs import Job
from app.kernel.wiring import Contribution, Kernel, pick
from app.modules.identity.adapters.clerk import (
    ClerkInstanceKeys,
    ClerkMembershipDirectory,
    ClerkTokenVerifier,
    ClerkWebhookVerifier,
    JwksKeySet,
)
from app.modules.identity.adapters.clerk_access_tokens import ClerkAccessTokenVerifier  # pack:mcp
from app.modules.identity.adapters.fakes import (
    RejectingAgentVerifier,  # pack:mcp
    RejectingVerifier,
    StaticMembershipDirectory,
)
from app.modules.identity.adapters.repository import PgIdentityRepository
from app.modules.identity.ports import (
    IdentityVerifier,
    IdentityWebhookVerifier,
    InstanceKeySource,
    MembershipDirectory,
)
from app.modules.identity.probe import IdentityProbe
from app.modules.identity.routes import (
    build_account_router,
    build_agent_auth,  # pack:mcp
    build_auth,
    build_webhook_router,
)
from app.modules.identity.service import ContextResolver, IdentitySyncService, MembershipReconciler
from app.modules.identity.settings import IdentitySettings, normalize_pem

# The placeholders .env.example ships: the current pair, and the older "replace_me" one.
_PLACEHOLDER_MARKERS = ("not_configured", "replace_me")


@dataclass
class IdentityModule:
    auth: AuthDeps
    resolver: ContextResolver
    sync: IdentitySyncService
    reconciler: MembershipReconciler
    contribution: Contribution
    # pack:mcp:start
    # The MCP endpoint's authentication for the resource it is given, refusing an access token that lives longer than
    # the number of seconds it is given (DEC-016); called only while MCP is enabled.
    agent_auth: Callable[[str, int], AgentAuth]
    # pack:mcp:end


def build_identity(
    core: CoreSettings, settings: IdentitySettings, kernel: Kernel, overrides: Mapping[str, Any]
) -> IdentityModule:
    contribution = Contribution()
    tx = kernel.transactions(PgIdentityRepository)
    staleness = timedelta(seconds=settings.membership_max_staleness_seconds)

    # One key set for every kind of token the issuer signs: one cache, one fetch at a time, and one set of waiting
    # threads (CLERK_KEY_SET_THREADS) serve them all. Nothing is fetched before a token needs a key.
    # The access tokens of MCP clients are verified with it too, as the same issuer signs them.  # pack:mcp
    key_set = JwksKeySet(f"{settings.clerk_issuer}/.well-known/jwks.json") if settings.clerk_issuer else None
    verifier: IdentityVerifier = pick(overrides, "verifier", lambda: _verifier(settings, key_set))
    directory: MembershipDirectory = pick(overrides, "directory", lambda: _directory(settings, contribution))
    webhooks: IdentityWebhookVerifier | None = pick(
        overrides,
        "identity_webhook_verifier",
        lambda: (
            # Trimmed as validated: svix would read a leading space into the key.
            ClerkWebhookVerifier(settings.clerk_webhook_signing_secret.get_secret_value().strip())
            if settings.clerk_webhook_signing_secret
            else None
        ),
    )

    resolver = ContextResolver(
        tx, directory, kernel.clock, staleness, kernel.rate_limiter, settings.clerk_max_concurrent_reads
    )
    sync = IdentitySyncService(
        tx,
        webhooks,
        resolver,
        kernel.clock,
        keys_on=kernel.api_keys is not None,  # pack:api-keys
    )
    reconciler = MembershipReconciler(tx, resolver, kernel.clock, staleness, settings.membership_reconcile_batch_size)
    auth = build_auth(
        verifier,
        resolver,
        allow_actor_sessions=settings.clerk_allow_impersonation,
        keys=_key_sign_in(settings, kernel),  # pack:api-keys
    )

    contribution.jobs.append(
        Job(
            "reconcile-memberships",
            "Re-verify stale organization-membership mirrors against Clerk, least recently tried or read first.",
            "30 3 * * *",
            reconciler.run,
        )
    )
    contribution.routers += [build_account_router(auth, kernel.request_transaction), build_webhook_router(sync)]
    contribution.probes.append(IdentityProbe(describe(settings), directory, _instance_keys(settings, directory)))

    # pack:mcp:start
    def agent_auth(resource: str, max_lifetime_seconds: int) -> AgentAuth:
        agent_verifier: AgentTokenVerifier = pick(
            overrides, "agent_verifier", lambda: _agent_verifier(settings, key_set, resource, max_lifetime_seconds)
        )
        return build_agent_auth(agent_verifier, resolver, allow_actor_sessions=settings.clerk_allow_impersonation)

    # pack:mcp:end
    return IdentityModule(
        auth=auth,
        resolver=resolver,
        sync=sync,
        reconciler=reconciler,
        contribution=contribution,
        agent_auth=agent_auth,  # pack:mcp
    )


# pack:api-keys:start
def _key_sign_in(settings: IdentitySettings, kernel: Kernel) -> KeySignIn | None:
    """The sign-in with a key; None while keys are off.

    It has as many places as requests may hold Clerk's reads, and as many more as the worker pool has connections: so
    a Clerk that is slow to say whether some owners are barred never holds back the key of an owner it was asked about
    within the staleness bound.
    """
    if kernel.api_keys is None:
        return None
    return KeySignIn(
        kernel.api_keys,
        places=settings.clerk_max_concurrent_reads + kernel.database.worker_pool_size,
        wait_seconds=kernel.database.connect_timeout,
    )


# pack:api-keys:end
def _verifier(settings: IdentitySettings, key_set: JwksKeySet | None = None) -> IdentityVerifier:
    issuer = settings.clerk_issuer
    if issuer is None or not settings.clerk_authorized_parties:
        # Only reachable with APP_ENV=test, where Settings allows missing Clerk config.
        return RejectingVerifier()
    return ClerkTokenVerifier(
        issuer=issuer,
        authorized_parties=settings.clerk_authorized_parties,
        jwt_public_key=normalize_pem(settings.clerk_jwt_key.get_secret_value()) if settings.clerk_jwt_key else None,
        key_set=key_set,
        audience=settings.clerk_audience,
    )


# pack:mcp:start
def _agent_verifier(
    settings: IdentitySettings, key_set: JwksKeySet | None, resource: str, max_lifetime_seconds: int
) -> AgentTokenVerifier:
    issuer = settings.clerk_issuer
    if issuer is None:
        # Only reachable with APP_ENV=test: elsewhere mcp_problems refuses MCP_ENABLED without Clerk.
        return RejectingAgentVerifier()
    return ClerkAccessTokenVerifier(
        issuer=issuer,
        resource=resource,
        max_lifetime_seconds=max_lifetime_seconds,
        jwt_public_key=normalize_pem(settings.clerk_jwt_key.get_secret_value()) if settings.clerk_jwt_key else None,
        key_set=key_set,
    )


# pack:mcp:end
def _directory(settings: IdentitySettings, contribution: Contribution) -> MembershipDirectory:
    if settings.clerk_secret_key is None:
        return StaticMembershipDirectory()
    directory = ClerkMembershipDirectory(
        secret_key=settings.clerk_secret_key.get_secret_value(), api_url=settings.clerk_api_url
    )
    contribution.closers.append(directory.close)
    return directory


def _instance_keys(settings: IdentitySettings, directory: MembershipDirectory) -> InstanceKeySource | None:
    """The key sets the probe compares, read through the Clerk directory's client: none with a stand-in directory."""
    if not isinstance(directory, ClerkMembershipDirectory) or settings.clerk_issuer is None:
        return None
    pem = normalize_pem(settings.clerk_jwt_key.get_secret_value()) if settings.clerk_jwt_key else None
    return ClerkInstanceKeys(directory, settings.clerk_issuer, pem)


def clerk_not_configured(settings: IdentitySettings) -> bool:
    """True while a key is one of the placeholders .env.example ships: no Clerk instance is configured.

    The shipped publishable key names a host under the reserved ``.invalid`` domain, which nobody can
    register, so a deployment that keeps it cannot accept a token from anyone's Clerk instance.
    """
    issuer = settings.clerk_issuer or ""
    secret = settings.clerk_secret_key.get_secret_value() if settings.clerk_secret_key else ""
    keys = f"{settings.clerk_publishable_key or ''} {secret}".lower()
    return (urlsplit(issuer).hostname or "").endswith(".invalid") or any(
        marker in keys for marker in _PLACEHOLDER_MARKERS
    )


def describe(settings: IdentitySettings) -> IntegrationInfo:
    """Non-secret configuration facts for the diagnostics page."""
    publishable = settings.clerk_publishable_key or ""
    if clerk_not_configured(settings):
        mode, instance = IntegrationMode.MOCK, "Not configured (placeholder keys from .env.example)"
    elif publishable.startswith("pk_live_"):
        mode, instance = IntegrationMode.LIVE, "Production instance"
    elif publishable.startswith("pk_test_"):
        mode, instance = IntegrationMode.SANDBOX, "Development instance"
    else:
        mode, instance = IntegrationMode.MOCK, "Not configured"
    return IntegrationInfo(
        IntegrationKey.IDENTITY,
        "Clerk",
        mode,
        (
            instance,
            "Authorized origins: " + (", ".join(settings.clerk_authorized_parties) or "none"),
            "Token keys: " + ("PEM public key (no network)" if settings.clerk_jwt_key else "instance JWKS"),
            (
                "Membership webhooks: configured"
                if settings.clerk_webhook_signing_secret
                else "Membership webhooks: not configured"
            ),
            f"Membership re-verification after {settings.membership_max_staleness_seconds} s",
        ),
    )
