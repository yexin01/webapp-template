"""What an API key is written as, what it may name, and the names it may have (KEY-02, KEY-03, KEY-06)."""

from __future__ import annotations

import hashlib
import logging
import re
import tomllib
import zlib
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest

from app.kernel.authorization import ADMIN_ONLY, ALL_ROLES, Permission
from app.kernel.errors import InvalidRequestError
from app.kernel.infrastructure.migrations import repository_file
from app.kernel.infrastructure.redaction import REDACTED, redact_text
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
from app.modules.projects.domain import clean_name as project_name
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


def test_the_shape_is_no_provider_key_of_this_repository_and_the_logs_redact_it() -> None:
    """The prefix shares no start with a provider's, so no rule takes one for the other, and a key in a log line is
    taken out (KEY-02). The providers' are read from the repository's own secret-scan rules, beside the prefixes that
    the scanner's default rules know."""
    rules = tomllib.loads(repository_file(".gitleaks.toml").read_text(encoding="utf-8"))["rules"]
    providers = [word for rule in rules if rule["id"] != "template-user-api-key" for word in rule["keywords"]]
    assert providers
    for other in [*providers, "sk_", "pk_", "rk_", "sk-"]:
        assert not PREFIX.startswith(other)
        assert not other.startswith(PREFIX)
    key = a_key(9)
    for text in (key, f"Authorization: {key}", f"x={key};", f"({key})", f"prefix {key} suffix"):
        assert key not in redact_text(text)
        assert REDACTED in redact_text(text)
    # A key cut short, as a truncated log line would hold it, is taken out too.
    assert key[:30] not in redact_text(f"token {key[:30]}")
    # The identifying start a list shows is not a secret.
    assert redact_text(f"key {key[:8]}…") == f"key {key[:8]}…"


def test_the_logs_redact_a_key_under_any_name(caplog: pytest.LogCaptureFixture) -> None:
    from app.kernel.infrastructure.observability import JsonFormatter

    key = a_key(11)
    record = logging.LogRecord("x", logging.INFO, "x", 1, "used %s", (key,), None)
    record.detail = key  # type: ignore[attr-defined]
    assert key not in JsonFormatter().format(record)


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


# -- Names ----------------------------------------------------------------------------------------------------------------

NAMES = [
    "ci",
    "  ci  ",
    "Nightly export (prod)",
    "名前",
    "a\u200dz",  # a zero-width joiner stays
    "x" * 120,
    "x" * 121,
    "",
    "   ",
    "a\nb",
    "a\tb",
    "a\x00b",
    "a\x7fb",
    "a\x85b",
    "a\u202eb",
    "a\u200bb",
    "a\u00adb",
    "a\ufeffb",
    "a\u2028b",
    "\u3164",  # a Hangul filler: nothing to see
    "\u0301",  # a mark alone
    "\u2800",
]


@pytest.mark.parametrize("name", NAMES, ids=repr)
def test_a_key_name_follows_the_rule_of_a_project_name(name: str) -> None:
    """Refused, not cleaned: the same names pass and fail as for a project (projects/domain.py)."""

    def outcome(rule: Any) -> tuple[str, str]:
        try:
            return "stored", rule(name)
        except InvalidRequestError:
            return "refused", ""

    assert outcome(clean_name) == outcome(project_name)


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
