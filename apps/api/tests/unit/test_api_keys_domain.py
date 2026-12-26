"""The api-keys pack's rules that need no database: the form of a key (KEY-04), a key's name and permissions, and how
long a key lasts (KEY-06).

The keys of these tests are drawn at run time, so that no key's text is in the repository.
"""

from __future__ import annotations

import hashlib
import math
import string
from datetime import UTC, datetime, timedelta

import pytest

from app.kernel.authorization import ALL_ROLES, Permission
from app.kernel.errors import InvalidRequestError
from app.modules.api_keys import domain

PREFIX = "yourapp_apikey_"
ALPHABET = string.digits + string.ascii_uppercase + string.ascii_lowercase
NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
READ_ITEMS = Permission("item:read", personal=True, org_roles=ALL_ROLES)
READ_NOTES = Permission("note:read", personal=True, org_roles=ALL_ROLES)
GRANTABLE = {p.name: p for p in (READ_ITEMS, READ_NOTES)}


def a_key(prefix: str = PREFIX) -> str:
    return domain.new_key(prefix)


def test_a_key_is_the_prefix_43_random_characters_and_a_checksum() -> None:
    drawn: list[str] = []

    def choose(alphabet: str) -> str:
        assert alphabet == ALPHABET
        drawn.append(alphabet)
        return alphabet[len(drawn) % len(alphabet)]

    key = domain.new_key(PREFIX, choose)

    assert key.startswith(PREFIX)
    random_part = key[len(PREFIX) : -6]
    assert len(random_part) == 43 == len(drawn)
    assert set(random_part) | set(key[-6:]) <= set(ALPHABET)
    assert 43 * math.log2(len(ALPHABET)) >= 256


def test_each_key_is_drawn_anew() -> None:
    keys = {a_key() for _ in range(50)}

    assert len(keys) == 50
    assert {len(key) for key in keys} == {len(PREFIX) + 49}


def test_a_new_key_is_well_formed() -> None:
    for _ in range(50):
        assert domain.well_formed(a_key(), PREFIX)


def test_every_single_changed_character_is_caught() -> None:
    key = a_key()

    for index in range(len(PREFIX), len(key)):
        for other in ALPHABET[::7]:
            if other != key[index]:
                changed = key[:index] + other + key[index + 1 :]
                assert not domain.well_formed(changed, PREFIX), (index, other)


@pytest.mark.parametrize(
    "change",
    [
        lambda key: key[:-1],  # cut short
        lambda key: key + "a",
        lambda key: key[: len(PREFIX)],
        lambda key: "",
        lambda key: key[1:],
        lambda key: key.replace(PREFIX, "other-app_apikey_"),
        lambda key: key[: len(PREFIX)] + "-" + key[len(PREFIX) + 1 :],
        lambda key: key[: len(PREFIX)] + "_" + key[len(PREFIX) + 1 :],
        lambda key: key[: len(PREFIX)] + "é" + key[len(PREFIX) + 1 :],
        lambda key: key + ".",
        lambda key: " " + key,
        lambda key: key + "x" * 100_000,
    ],
    ids=["short", "long", "bare", "empty", "no-first", "other-prefix", "dash", "underscore", "accent", "dot",
         "space", "huge"],
)  # fmt: skip
def test_a_token_of_another_form_is_not_a_well_formed_key(change) -> None:  # type: ignore[no-untyped-def]
    assert not domain.well_formed(change(a_key()), PREFIX)


@pytest.mark.parametrize("length", [domain.RANDOM_LENGTH - 1, domain.RANDOM_LENGTH + 1], ids=["short", "long"])
def test_a_token_of_another_length_is_no_key_whatever_its_checksum(length: int) -> None:
    body = PREFIX + "a" * length

    assert not domain.well_formed(body + domain.checksum(body), PREFIX)


def test_a_key_of_another_apps_prefix_is_not_claimed() -> None:
    assert not domain.claims(a_key("other-app_apikey_"), PREFIX)


@pytest.mark.parametrize(
    "token",
    [
        "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJjYW5hcnkifQ.c2lnbmF0dXJlY2FuYXJ5",  # a JWT
        PREFIX + "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJjYW5hcnkifQ.c2lnbmF0dXJlY2FuYXJ5",  # one that starts with it
        PREFIX + ".",
    ],
)
def test_a_token_with_a_dot_is_never_taken_for_a_key(token: str) -> None:
    """Every JWT has dots, so the session path never loses a token to the keys (KEY-04)."""
    assert not domain.claims(token, PREFIX)


def test_anything_else_with_the_prefix_is_claimed_as_a_key() -> None:
    assert domain.claims(PREFIX + "nonsense", PREFIX)
    assert domain.claims(a_key(), PREFIX)


def test_what_is_stored_is_the_hash_of_the_whole_key_and_four_characters_of_it() -> None:
    key = a_key()

    assert domain.key_hash(key) == hashlib.sha256(key.encode()).digest()
    assert domain.hint(key, PREFIX) == key[len(PREFIX) : len(PREFIX) + 4]


@pytest.mark.parametrize(
    ("given", "stored"),
    [
        ("  CI runner  ", "CI runner"),
        ("x" * 100, "x" * 100),
        ("Übersicht 01 — отчёт", "Übersicht 01 — отчёт"),
        ("\U0001f468\u200d\U0001f4bb builds", "\U0001f468\u200d\U0001f4bb builds"),  # an emoji joined by a ZWJ
    ],
)
def test_a_name_is_kept_as_typed_without_its_outer_spaces(given: str, stored: str) -> None:
    assert domain.clean_name(given) == stored


@pytest.mark.parametrize(
    "name",
    [
        "",
        "   ",
        "x" * 101,
        "two\nlines",
        "a\ttab",
        "a\x00nul",
        "right\u202eto left",
        "a\u200emark",
        "zero\u200bwidth",
        "soft\u00adhyphen",
        "a\u2028separator",
        "\u200d",  # nothing to see
        "\u3164\u3164",  # blank Hangul fillers
    ],
    ids=["empty", "spaces", "long", "lines", "tab", "nul", "override", "mark", "zwsp", "shy", "separator", "joiner",
         "fillers"],
)  # fmt: skip
def test_a_name_that_could_mislead_is_refused_without_echoing_it(name: str) -> None:
    with pytest.raises(InvalidRequestError) as refused:
        domain.clean_name(name)

    assert not name.strip() or name.strip() not in str(refused.value)


def test_permissions_are_the_ones_a_key_may_hold_once_each_in_order() -> None:
    chosen = domain.chosen_permissions(["note:read", "item:read", "note:read"], GRANTABLE)

    assert chosen == (READ_ITEMS, READ_NOTES)


@pytest.mark.parametrize(
    "requested",
    [[], ["item:create"], ["item:read", "admin:read"], ["ITEM:READ"], ["item:read\x00"], [""]],
    ids=["none", "write", "unknown", "case", "nul", "empty-name"],
)
def test_a_permission_a_key_may_not_hold_is_refused_without_echoing_it(requested: list[str]) -> None:
    with pytest.raises(InvalidRequestError) as refused:
        domain.chosen_permissions(requested, GRANTABLE)

    # The message names what a key may hold, never what was refused.
    assert not any(name and name not in GRANTABLE and name in str(refused.value) for name in requested)


def test_a_key_lasts_90_days_unless_asked_and_365_at_most() -> None:
    assert domain.DEFAULT_EXPIRY_DAYS == 90
    assert domain.expiry(NOW, 1) == NOW + timedelta(days=1)
    assert domain.expiry(NOW, 365) == NOW + timedelta(days=365)
    for days in (0, -1, 366, 10_000):
        with pytest.raises(InvalidRequestError):
            domain.expiry(NOW, days)


def test_the_managing_permissions_are_every_members_and_none_can_be_held_by_a_key() -> None:
    for permission in (domain.API_KEY_READ, domain.API_KEY_CREATE, domain.API_KEY_REVOKE):
        assert permission.personal
        assert permission.org_roles == ALL_ROLES
    assert {domain.API_KEY_READ.name, domain.API_KEY_CREATE.name, domain.API_KEY_REVOKE.name} == {
        "api_key:read",
        "api_key:create",
        "api_key:revoke",
    }
