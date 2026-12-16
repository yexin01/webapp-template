"""Diagnostics probe for Clerk."""

from __future__ import annotations

from app.kernel.diagnostics import IntegrationInfo, Outcome, Verdict
from app.kernel.tenancy import TenantContext
from app.modules.identity.ports import InstanceKeys, InstanceKeySource, MembershipDirectory, SigningKey


class IdentityProbe:
    """Checks that the configured keys name one Clerk instance, then reads the caller's memberships.

    A secret key of another instance, or a wrong ``CLERK_API_URL``, reads as a user with no memberships, so the
    membership read alone passes while every organization request is refused. The key sets show it: the instance
    of the secret key (Backend API) and that of the publishable key (Frontend API) sign with the same keys, and
    ``CLERK_JWT_KEY`` is one of them. Keys are matched by key ID or by modulus, and one common key is enough.
    """

    def __init__(
        self, info: IntegrationInfo, directory: MembershipDirectory, keys: InstanceKeySource | None = None
    ) -> None:
        self._info = info
        self._directory = directory
        self._keys = keys

    @property
    def info(self) -> IntegrationInfo:
        return self._info

    def check(self, ctx: TenantContext) -> Verdict:
        if self._keys is not None and (refusal := key_pair_refusal(self._keys.read())) is not None:
            return refusal
        memberships = self._directory.list_user_memberships(ctx.external_user_id)
        count = len(memberships)
        noun = "membership" if count == 1 else "memberships"
        keys = " The configured keys belong to one Clerk instance." if self._keys is not None else ""
        return Verdict(
            Outcome.PASSED,
            f"Session token verified, and the Clerk Backend API returned {count} organization {noun}.{keys}",
        )


def key_pair_refusal(keys: InstanceKeys) -> Verdict | None:
    """Why the keys do not name one Clerk instance, or None when they do."""
    if not keys.backend:
        return Verdict(
            Outcome.FAILED,
            "The Clerk Backend API listed no signing keys for CLERK_SECRET_KEY, so no session token could be checked "
            "against them.",
            error_code="clerk_keys_missing",
        )
    if not _share_a_key(keys.backend, keys.frontend):
        return Verdict(
            Outcome.FAILED,
            "NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY and CLERK_SECRET_KEY belong to two Clerk instances: their key sets "
            "have no key in common. Copy both from the same instance (Clerk Dashboard > API keys).",
            error_code="clerk_instances_differ",
        )
    if keys.configured is not None and not _share_a_key((keys.configured,), keys.backend + keys.frontend):
        return Verdict(
            Outcome.FAILED,
            "CLERK_JWT_KEY is not a key of this Clerk instance: copy the PEM public key from Clerk Dashboard > "
            "API keys > Show JWT public key, or leave CLERK_JWT_KEY empty to fetch the key set.",
            error_code="clerk_jwt_key_foreign",
        )
    return None


def _share_a_key(some: tuple[SigningKey, ...], others: tuple[SigningKey, ...]) -> bool:
    kids = {key.kid for key in others if key.kid}
    moduli = {key.modulus for key in others}
    return any((key.kid and key.kid in kids) or key.modulus in moduli for key in some)
