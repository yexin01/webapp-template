"""The lookup's own refusals, each with nothing else in the way (KEY-05).

The app refuses a deleted user and a deleted organization twice over: by the key's row, and by the resolution of the
owner's context (AUTH-07, TEN-07). Here the resolution says yes, so that each of the lookup's own checks is the only
one that can refuse.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.kernel.api_keys import KeyIdentity
from app.kernel.authorization import Permission
from app.kernel.errors import AuthenticationError
from app.kernel.tenancy import ContextKind, Role, TenantContext
from app.modules.api_keys import domain
from app.modules.api_keys.service import ApiKeyService

NOW = datetime(2026, 6, 1, tzinfo=UTC)
PREFIX = "yourapp_apikey_"
TOKEN = domain.new_key(PREFIX, choose=lambda _: "7")
USER, ORG = uuid4(), uuid4()
READ = Permission("note:read", personal=True, org_roles=(Role.MEMBER,))


def key_of_an_organization() -> domain.SignInKey:
    return domain.SignInKey(
        id=uuid4(),
        name="ci",
        hint="0000",
        org_id=ORG,
        permissions=(READ.name,),
        created_at=NOW,
        expires_at=NOW + timedelta(days=1),
        last_used_at=NOW,
        user_id=USER,
        external_user_id="user_a",
        external_org_id="org_a",
        owner_deleted=False,
        organization_deleted=False,
    )


def signed_in(key: domain.SignInKey, resolved_user=USER, resolved_org=ORG, *, token=TOKEN, accepted=READ) -> None:
    """Sign ``key`` in with a service whose database, limit, provider and membership all say yes."""

    @contextmanager
    def as_system() -> Iterator[SimpleNamespace]:
        yield SimpleNamespace(repo=SimpleNamespace(find_by_hash=lambda _: key))

    context = TenantContext(resolved_user, "user_a", ContextKind.ORGANIZATION, resolved_org, "org_a", Role.MEMBER)
    service = ApiKeyService(
        SimpleNamespace(as_system=as_system),
        SimpleNamespace(now=lambda: NOW),
        SimpleNamespace(hit=lambda *_: None),
        SimpleNamespace(notify=lambda _: None),
        prefix=PREFIX,
        requests_per_minute=60,
        enabled=True,
        personal=lambda _: context,
        organization=lambda *_: context,
        may_sign_in=lambda *_: True,
    )
    service.authenticate(token, accepted, "org_a", None)


def test_a_key_with_nothing_against_it_is_taken() -> None:
    signed_in(key_of_an_organization())


@pytest.mark.parametrize(
    ("token", "accepted"),
    [(TOKEN, None), (TOKEN[:-1] + ("1" if TOKEN[-1] == "0" else "0"), READ)],
    ids=["a route that takes none", "a mistyped key"],
)
def test_what_is_refused_before_a_turn_is_refused_without_one_too(token: str, accepted: Permission | None) -> None:
    """The sign-in asks ``admit`` first, to refuse without a wait. ``authenticate`` alone, as whoever copies the pack may
    call it, refuses the same."""
    with pytest.raises(AuthenticationError):
        signed_in(key_of_an_organization(), token=token, accepted=accepted)


@pytest.mark.parametrize("mark", ["owner_deleted", "organization_deleted"])
def test_a_key_of_a_deleted_owner_or_organization_is_refused_by_its_row(mark: str) -> None:
    with pytest.raises(AuthenticationError):
        signed_in(replace(key_of_an_organization(), **{mark: True}))


@pytest.mark.parametrize(
    ("resolved_user", "resolved_org"), [(uuid4(), ORG), (USER, uuid4())], ids=["another user", "another organization"]
)
def test_a_context_that_is_not_the_keys_is_refused(resolved_user, resolved_org) -> None:
    with pytest.raises(AuthenticationError):
        signed_in(key_of_an_organization(), resolved_user, resolved_org)


def test_a_key_answers_the_resolution_of_its_own_context_alone() -> None:
    """A route that names an organization in its path and resolves another context gets no context from a key."""
    context = TenantContext(USER, "user_a", ContextKind.ORGANIZATION, ORG, "org_a", Role.MEMBER)
    identity = KeyIdentity(external_user_id="user_a", context=context, key_id=uuid4())

    assert identity.context_for("org_a") is context
    for other in (None, "org_b"):
        with pytest.raises(AuthenticationError):
            identity.context_for(other)


def test_a_new_key_is_offered_only_what_its_maker_holds() -> None:
    admins_only = Permission("report:read", personal=False, org_roles=(Role.ADMIN,))
    service = ApiKeyService(
        *[SimpleNamespace()] * 4,
        prefix=PREFIX,
        requests_per_minute=60,
        enabled=True,
        personal=lambda _: None,
        organization=lambda *_: None,
        may_sign_in=lambda *_: True,
    )
    service.offer([READ, admins_only])
    member = TenantContext(USER, "user_a", ContextKind.ORGANIZATION, ORG, "org_a", Role.MEMBER)

    assert service.grantable(member) == ["note:read"]
