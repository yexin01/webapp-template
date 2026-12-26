"""What an API key is written as, what it may name, and the names it may have (KEY-02, KEY-03, KEY-06)."""

from __future__ import annotations

import hashlib
import re
import zlib
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.kernel.authorization import ADMIN_ONLY, ALL_ROLES, Permission
from app.kernel.errors import InvalidRequestError
from app.kernel.tenancy import ContextKind, Role, TenantContext
from app.modules.api_keys import domain
from app.modules.api_keys.domain import (
    API_KEY_CREATE,
    API_KEY_MANAGE_ALL,
    KEY_LENGTH,
    PREFIX,
    ApiKeyCreated,
    chosen_scopes,
    clean_name,
    created_notice,
    key_digest,
    new_key,
    offered_scopes,
    well_formed,
)
from app.modules.api_keys.settings import ApiKeySettings
from tests.cpu_budget import within


def a_key(seed: int = 0) -> str:
    return new_key(lambda n: bytes([seed]) * n)


# -- The format ------------------------------------------------------------------------------------------------------


def test_a_new_key_is_the_prefix_32_random_bytes_and_a_checksum() -> None:
    keys = {new_key() for _ in range(50)}
    assert len(keys) == 50
    for key in keys:
        assert len(key) == KEY_LENGTH == 53
        assert re.fullmatch(r"uak_[0-9A-Za-z]{49}", key)
        assert well_formed(key)


def test_the_checksum_is_the_crc32_of_the_prefix_and_the_secret_in_base62() -> None:
    key = new_key(lambda n: bytes(range(n)))
    body, check = key[:-6], key[-6:]
    alphabet = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
    number = sum(alphabet.index(c) * 62 ** (5 - i) for i, c in enumerate(check))
    assert number == zlib.crc32(body.encode())
    # All 256 bits of the secret are in the key: the body decodes back to them.
    secret = sum(alphabet.index(c) * 62 ** (42 - i) for i, c in enumerate(body[len(PREFIX) :]))
    assert secret.to_bytes(32, "big") == bytes(range(32))


def test_the_largest_secret_fits() -> None:
    assert well_formed(new_key(lambda n: b"\xff" * n))


@pytest.mark.parametrize(
    "spoil",
    [
        lambda k: k[:-1],
        lambda k: k + "0",
        lambda k: k.upper(),
        lambda k: "uax_" + k[4:],
        lambda k: k[:10] + ("A" if k[10] != "A" else "B") + k[11:],  # one character of the secret
        lambda k: k[:-1] + ("0" if k[-1] != "0" else "1"),  # one of the checksum
        lambda k: k[:-7] + "é" + k[-6:],
        lambda k: k + "\n",
        lambda k: " " + k,
        lambda _: "",
        lambda _: PREFIX,
    ],
)
def test_what_is_not_written_as_a_key_is_refused(spoil: Any) -> None:
    assert not well_formed(spoil(a_key(7)))


def test_a_long_token_costs_no_more_than_a_short_one() -> None:
    long = PREFIX + "A" * 1_000_000
    assert within(0.01, lambda: well_formed(long)) is False


def test_what_is_stored_of_a_key_is_its_sha256() -> None:
    key = a_key(3)
    assert key_digest(key) == hashlib.sha256(key.encode()).digest()


# -- Scopes ------------------------------------------------------------------------------------------------------------

READ = Permission("widget:read", personal=True, org_roles=ALL_ROLES)
ADMIN = Permission("widget:admin", personal=True, org_roles=ADMIN_ONLY)
PERSONAL_ONLY = Permission("widget:own", personal=True)
REGISTERED = (READ, ADMIN, PERSONAL_ONLY, API_KEY_CREATE, API_KEY_MANAGE_ALL)


def context(role: Role | None) -> TenantContext:
    if role is None:
        return TenantContext(uuid4(), "user_1", ContextKind.PERSONAL)
    return TenantContext(uuid4(), "user_1", ContextKind.ORGANIZATION, uuid4(), "org_1", role)


@pytest.mark.parametrize(
    ("role", "offered"),
    [
        (None, ("widget:admin", "widget:own", "widget:read")),
        (Role.ADMIN, ("widget:admin", "widget:read")),
        (Role.MEMBER, ("widget:read",)),
    ],
)
def test_a_key_is_offered_the_permissions_the_caller_holds_and_never_the_keys_own(
    role: Role | None, offered: tuple[str, ...]
) -> None:
    assert offered_scopes(context(role), REGISTERED) == offered


def test_chosen_scopes_are_each_once_in_order() -> None:
    assert chosen_scopes(["b", "a", "b"], ["a", "b", "c"]) == ("a", "b")


@pytest.mark.parametrize("asked", [[], ["a", "d"], ["api_key:create"], ["A"], ["a "]])
def test_a_scope_not_held_is_refused(asked: list[str]) -> None:
    with pytest.raises(InvalidRequestError):
        chosen_scopes(asked, ["a", "b"])


# -- What the user is told -------------------------------------------------------------------------------------------


def test_the_notice_says_which_key_and_until_when_and_is_one_per_key() -> None:
    event = ApiKeyCreated(
        key_id=uuid4(), user_id=uuid4(), org_id=uuid4(), name="ci", expires_at=datetime(2027, 3, 1, 12, tzinfo=UTC)
    )
    notice = created_notice(event)
    assert (notice.user_id, notice.org_id, notice.link) == (event.user_id, event.org_id, "/api-keys")
    assert notice.title == "An API key was made in your name"
    assert "“ci”" in notice.body
    assert "2027-03-01" in notice.body
    assert "revoke it" in notice.body
    assert notice.key == f"api_keys.created:{event.key_id}"


def test_the_permissions_of_keys_are_those_the_app_registers() -> None:
    assert (API_KEY_CREATE.personal, API_KEY_CREATE.org_roles) == (True, ALL_ROLES)
    assert (API_KEY_MANAGE_ALL.personal, API_KEY_MANAGE_ALL.org_roles) == (False, ADMIN_ONLY)
    assert domain.MAX_KEYS_PER_CONTEXT == 10
    assert domain.MAX_LIFETIME_DAYS == 366


def test_keys_are_on_with_120_requests_a_minute_until_set_otherwise() -> None:
    settings = ApiKeySettings()
    assert (settings.api_keys_enabled, settings.api_key_requests_per_minute) == (True, 120)
    with pytest.raises(ValidationError):  # no key at all is what API_KEYS_ENABLED=false says
        ApiKeySettings(api_key_requests_per_minute=0)


# -- The name ---------------------------------------------------------------------------------------------------------


def test_a_keys_name_is_1_to_120_characters_of_which_something_can_be_seen() -> None:
    """KEY-02: the rule a project name follows, and refused, never cleaned. The route's schema refuses a name that is
    too long before it gets here, so the domain's own bound is held here."""
    assert clean_name("  CI \u2764\ufe0f  ") == "CI \u2764\ufe0f"
    assert clean_name("x" * 120) == "x" * 120
    for refused in ("x" * 121, "   ", "\u3164", "\u3164 \ufe0f", "a\u200bb", "a\tb"):
        with pytest.raises(InvalidRequestError):
            clean_name(refused)
