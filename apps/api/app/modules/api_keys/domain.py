"""Rules of the keys for the app's API (KEY-01 to KEY-12): a key's form, its name and permissions, how long it lasts,
and what its owner is told. No frameworks.

A key is the app's prefix, 43 characters of base62 drawn from the operating system (256 bits), and 6 more that hold a
CRC-32 of both: a mistyped or cut key is refused before anything is looked up. A token is a key when it has the prefix
and no ".", which every JWT has, so a session token is never taken for one. Only the SHA-256 of a key is stored, with
the first characters of its random part, so that a person can tell their keys apart.
"""

from __future__ import annotations

import hashlib
import secrets
import string
import unicodedata
import zlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import ClassVar
from uuid import UUID

from app.kernel.authorization import ALL_ROLES, Permission
from app.kernel.errors import InvalidRequestError
from app.kernel.events import DomainEvent
from app.kernel.notices import Notice, NoticeKind
from app.kernel.text import shows_something, visible

ALPHABET = string.digits + string.ascii_uppercase + string.ascii_lowercase  # base62, in the order of its digits
RANDOM_LENGTH = 43  # 43 * log2(62) = 256.04 bits
CHECKSUM_LENGTH = 6  # 62**6 holds every CRC-32
HINT_LENGTH = 4

MAX_NAME_LENGTH = 100
MAX_PERMISSIONS = 20
DEFAULT_EXPIRY_DAYS = 90
MAX_EXPIRY_DAYS = 365
# Keys that are neither revoked nor expired, for one user in one context.
MAX_LIVE_KEYS = 10
# How long a list still shows an expired key, so that a program that stopped working can be told why.
SHOW_EXPIRED_FOR = timedelta(days=30)
# "Last used" is written at most this often.
LAST_USED_EVERY = timedelta(seconds=60)

# The bidirectional formatting characters ``visible`` keeps one at a time (the marks), and the ones it takes out.
_BIDI_CONTROLS = frozenset("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")

# What a person may do with their own keys: every member, for themselves only. None of these can be held by a key: a
# key reads only routes that take one, and these do not (KEY-02, KEY-06).
API_KEY_READ = Permission("api_key:read", personal=True, org_roles=ALL_ROLES)
API_KEY_CREATE = Permission("api_key:create", personal=True, org_roles=ALL_ROLES)
API_KEY_REVOKE = Permission("api_key:revoke", personal=True, org_roles=ALL_ROLES)


@dataclass(frozen=True, slots=True)
class ApiKey:
    """A key as stored: never its text."""

    id: UUID
    name: str
    hint: str
    org_id: UUID | None  # None: the owner's personal context
    permissions: tuple[str, ...]
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class SignInKey(ApiKey):
    """A key looked up without a context, to sign a request in or to tell its owner of it, with what names both."""

    user_id: UUID
    external_user_id: str
    external_org_id: str | None
    owner_deleted: bool
    organization_deleted: bool


@dataclass(frozen=True, slots=True)
class Capabilities:
    """What the caller may do with their keys in one context: the permissions above, evaluated."""

    create: bool
    revoke: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class KeyCreated(DomainEvent):
    """A key was made. A request records it, so it names the key alone: whoever acts on it reads whose the key is."""

    event_type: ClassVar[str] = "api_keys.created"
    key_id: UUID


KEY_CREATED_NOTICE = NoticeKind("api_keys.created", "An API key was made in your name", can_turn_off=False)


def created_notice(key: SignInKey) -> Notice:
    """What a user is told, once, of a key made in their name (KEY-12): one that somebody else made from an open session
    would otherwise go unseen. It does not repeat the key's name, which whoever made the key chose; the page it links to
    shows it."""
    return Notice(
        user_id=key.user_id,
        org_id=key.org_id,
        kind=KEY_CREATED_NOTICE.name,
        title=KEY_CREATED_NOTICE.label,
        body=f"It can read in your name until {key.expires_at:%Y-%m-%d}. If you did not make it, revoke it.",
        link="/api-keys",
        key=f"{KEY_CREATED_NOTICE.name}:{key.id}",
    )


def new_key(prefix: str, choose: Callable[[str], str] = secrets.choice) -> str:
    body = prefix + "".join(choose(ALPHABET) for _ in range(RANDOM_LENGTH))
    return body + checksum(body)


def checksum(body: str) -> str:
    value = zlib.crc32(body.encode("ascii"))
    digits: list[str] = []
    for _ in range(CHECKSUM_LENGTH):
        value, digit = divmod(value, len(ALPHABET))
        digits.append(ALPHABET[digit])
    return "".join(reversed(digits))


def claims(token: str, prefix: str) -> bool:
    """Whether a bearer token is offered as a key of this app: it has the prefix, and no ".", which every JWT has."""
    return token.startswith(prefix) and "." not in token


def well_formed(token: str, prefix: str) -> bool:
    """Whether ``token`` has the form of a key and its checksum is right. Nothing else is looked at: whether a key
    exists is the lookup's answer."""
    rest = token[len(prefix) :]
    return (
        claims(token, prefix)
        and len(rest) == RANDOM_LENGTH + CHECKSUM_LENGTH
        and all(character in ALPHABET for character in rest)
        and checksum(token[:-CHECKSUM_LENGTH]) == token[-CHECKSUM_LENGTH:]
    )


def key_hash(token: str) -> bytes:
    """What is stored and looked up. The key is 256 bits of chance, so a fast hash is enough: there is nothing to
    guess from a list of words."""
    return hashlib.sha256(token.encode("ascii")).digest()


def hint(token: str, prefix: str) -> str:
    return token[len(prefix) : len(prefix) + HINT_LENGTH]


def clean_name(name: str) -> str:
    """The name to store, without outer spaces. ``InvalidRequestError`` (400) refuses one that is empty or longer than
    100 characters, that holds a control or a bidirectional formatting character, a line break or a character that
    hides or reorders text (``app.kernel.text.visible`` keeps only what emoji and scripts need), or of which nothing
    is seen. The refusal never repeats the name."""
    clean = name.strip()
    if not clean or len(clean) > MAX_NAME_LENGTH:
        raise InvalidRequestError(f"Give the key a name of 1 to {MAX_NAME_LENGTH} characters.")
    hidden = visible(clean) != clean or any(
        unicodedata.category(c) in ("Cc", "Cs") or c in _BIDI_CONTROLS for c in clean
    )
    if hidden or not shows_something(clean):
        raise InvalidRequestError(
            "A key's name must show something, without line breaks and without characters that hide or reorder text."
        )
    return clean


def chosen_permissions(requested: Sequence[str], grantable: Mapping[str, Permission]) -> tuple[Permission, ...]:
    """The permissions asked for, each once, sorted by name: each one that some route takes a key for.
    ``InvalidRequestError`` (400) refuses none at all and anything else, without repeating it."""
    names = sorted(set(requested))
    if not names or len(names) > MAX_PERMISSIONS or any(name not in grantable for name in names):
        allowed = ", ".join(sorted(grantable)) or "none: no route takes a key"
        raise InvalidRequestError(f"Choose at least one permission that a key can hold: {allowed}.")
    return tuple(grantable[name] for name in names)


def expiry(now: datetime, days: int) -> datetime:
    if not 1 <= days <= MAX_EXPIRY_DAYS:
        raise InvalidRequestError(f"A key lasts 1 to {MAX_EXPIRY_DAYS} days.")
    return now + timedelta(days=days)
