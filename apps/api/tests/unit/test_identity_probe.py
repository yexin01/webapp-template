"""The Clerk probe checks that the configured keys name one instance before it reads memberships.

A secret key of another instance, or a wrong ``CLERK_API_URL``, reads as a user with no memberships: the membership
read alone would pass while every organization request is refused. The adapters are tested on mock transports in
test_clerk_directory.py; this file tests the comparison, on fakes.
"""

from __future__ import annotations

import uuid

import pytest

from app.kernel.diagnostics import IntegrationInfo, IntegrationKey, IntegrationMode, Outcome
from app.kernel.errors import ProviderRejectedError
from app.kernel.tenancy import ContextKind, Role, TenantContext
from app.modules.identity.adapters.fakes import StaticMembershipDirectory
from app.modules.identity.domain import ExternalMembership
from app.modules.identity.ports import InstanceKeys, SigningKey
from app.modules.identity.probe import IdentityProbe

CALLER = TenantContext(uuid.uuid4(), "user_1", ContextKind.PERSONAL)
INFO = IntegrationInfo(IntegrationKey.IDENTITY, "Clerk", IntegrationMode.SANDBOX)
A, B, C = SigningKey("ins_a", 0xA1), SigningKey("ins_b", 0xB1), SigningKey("ins_c", 0xC1)


class Keys:
    def __init__(self, keys: InstanceKeys | Exception) -> None:
        self.keys = keys

    def read(self) -> InstanceKeys:
        if isinstance(self.keys, Exception):
            raise self.keys
        return self.keys


def probe(keys: InstanceKeys | Exception | None) -> tuple[IdentityProbe, StaticMembershipDirectory]:
    directory = StaticMembershipDirectory()
    directory.set("user_1", [ExternalMembership("org_1", Role.MEMBER)])
    return IdentityProbe(INFO, directory, None if keys is None else Keys(keys)), directory


@pytest.mark.parametrize(
    "keys",
    [
        pytest.param(InstanceKeys((A,), (A,), None), id="the same key"),
        pytest.param(InstanceKeys((A, B), (B, C), None), id="one key in common, during a rotation"),
        pytest.param(InstanceKeys((A,), (SigningKey("other_kid", A.modulus),), None), id="the same modulus"),
        pytest.param(InstanceKeys((A,), (SigningKey("ins_a", 0xFF),), None), id="the same key ID"),
        pytest.param(InstanceKeys((A, B), (B,), SigningKey(None, A.modulus)), id="the PEM of the backend's key"),
        pytest.param(InstanceKeys((B,), (B, C), SigningKey(None, C.modulus)), id="the PEM of the frontend's key"),
    ],
)
def test_keys_of_one_instance_pass_and_the_memberships_are_read(keys: InstanceKeys) -> None:
    clerk, directory = probe(keys)
    verdict = clerk.check(CALLER)
    assert verdict.outcome is Outcome.PASSED
    assert verdict.summary == (
        "Session token verified, and the Clerk Backend API returned 1 organization membership. "
        "The configured keys belong to one Clerk instance."
    )
    assert directory.calls == 1


@pytest.mark.parametrize(
    ("keys", "error_code", "names"),
    [
        pytest.param(
            InstanceKeys((A,), (B,), None),
            "clerk_instances_differ",
            ("NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY and CLERK_SECRET_KEY belong to two Clerk instances", "API keys"),
            id="no key in common",
        ),
        pytest.param(
            InstanceKeys((A,), (), None),
            "clerk_instances_differ",
            ("two Clerk instances",),
            id="the Frontend API lists none",
        ),
        pytest.param(
            InstanceKeys((), (A,), None),
            "clerk_keys_missing",
            ("listed no signing keys for CLERK_SECRET_KEY",),
            id="the Backend API lists none",
        ),
        pytest.param(
            InstanceKeys((A,), (A,), SigningKey(None, C.modulus)),
            "clerk_jwt_key_foreign",
            ("CLERK_JWT_KEY is not a key of this Clerk instance", "Show JWT public key", "leave CLERK_JWT_KEY empty"),
            id="a PEM of another instance",
        ),
    ],
)
def test_keys_of_two_instances_fail_with_what_to_fix_and_read_no_memberships(
    keys: InstanceKeys, error_code: str, names: tuple[str, ...]
) -> None:
    clerk, directory = probe(keys)
    verdict = clerk.check(CALLER)
    assert (verdict.outcome, verdict.error_code) == (Outcome.FAILED, error_code)
    for name in names:
        assert name in verdict.summary
    assert directory.calls == 0


def test_a_refused_secret_key_is_raised_for_the_check_to_report() -> None:
    clerk, directory = probe(ProviderRejectedError("The Clerk Backend API refused CLERK_SECRET_KEY (401)."))
    with pytest.raises(ProviderRejectedError):
        clerk.check(CALLER)
    assert directory.calls == 0


def test_without_key_sets_the_probe_reads_memberships_as_before() -> None:
    """A stand-in directory (tests, and APP_ENV=test without Clerk keys) has no key sets to compare."""
    clerk, directory = probe(None)
    assert clerk.check(CALLER).summary == (
        "Session token verified, and the Clerk Backend API returned 1 organization membership."
    )
    assert directory.calls == 1
