"""API key rules: what a key is written as, who may make one, what it may name, its bounds and its event. No
frameworks.

A key is ``uak_``, 32 random bytes in base62 (43 characters), and a CRC-32 of both in base62 (6 characters): 53
characters that a scanner can tell from a word, and that no provider's key shape of this repository begins with. The
checksum proves nothing to the server: it lets a mistyped or truncated key be refused without a query, and lets a
scanner tell a real key from a look-alike. The shape is written again where secrets are looked for (the logs'
redaction here and in the web, the bundle scan, ``.gitleaks.toml``): change them together.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import string
import unicodedata
import zlib
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import ClassVar
from uuid import UUID

from app.kernel.authorization import ADMIN_ONLY, ALL_ROLES, Permission, is_allowed
from app.kernel.errors import InvalidRequestError
from app.kernel.events import DomainEvent
from app.kernel.notices import Notice, NoticeKind
from app.kernel.tenancy import TenantContext
from app.kernel.text import shows_something

# Make a key. An adopter who wants it for administrators alone says so here (org_roles).
API_KEY_CREATE = Permission("api_key:create", personal=True, org_roles=ALL_ROLES)
# See and revoke the keys every member made for the organization; each member sees and revokes their own without it.
API_KEY_MANAGE_ALL = Permission("api_key:manage_all", personal=False, org_roles=ADMIN_ONLY)
# What a key is never offered: no key manages keys (the routes that would refuse every key besides).
_OWN_RESOURCE = "api_key:"

PREFIX = "uak_"
_ALPHABET = string.digits + string.ascii_uppercase + string.ascii_lowercase
_SECRET_BYTES = 32
_SECRET_CHARS = 43  # 62**43 > 2**256
_CHECKSUM_CHARS = 6  # 62**6 > 2**32
KEY_LENGTH = len(PREFIX) + _SECRET_CHARS + _CHECKSUM_CHARS
_SHAPE = re.compile(rf"{PREFIX}[0-9A-Za-z]{{{_SECRET_CHARS + _CHECKSUM_CHARS}}}", re.ASCII)
# What a list shows of a key: its start (the prefix and four characters) and its last four.
START_CHARS = len(PREFIX) + 4
LAST_CHARS = 4

MAX_NAME_LENGTH = 120
MAX_LIFETIME_DAYS = 366
MAX_SCOPES = 100
# Longer than any permission the generator can make: an entity of 41 characters, a "_" before each capital after the
# first, and the action.
MAX_SCOPE_LENGTH = 100
MAX_KEYS_PER_CONTEXT = 10  # per user and context, expired keys included until they are deleted
# A key's use is written at most this often: every request writing it would make a hot row.
USE_WRITTEN_EVERY = timedelta(minutes=5)
KEPT_AFTER_EXPIRY = timedelta(days=30)

# The rule a project name follows (projects/domain.py clean_name): refused, never cleaned.
_BIDI_CONTROLS = frozenset("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
_INVISIBLE_AND_SEPARATORS = frozenset("\u00ad\u200b\u2060\ufeff\u2028\u2029")


def new_key(random_bytes: Callable[[int], bytes] = secrets.token_bytes) -> str:
    body = PREFIX + _base62(int.from_bytes(random_bytes(_SECRET_BYTES), "big"), _SECRET_CHARS)
    return body + _checksum(body)


def well_formed(token: str) -> bool:
    """Whether ``token`` is written as a key and its checksum holds. It says nothing about whether one was made."""
    # The length first, so that a long token costs no more than a short one.
    if len(token) != KEY_LENGTH or not _SHAPE.fullmatch(token):
        return False
    return secrets.compare_digest(token[-_CHECKSUM_CHARS:], _checksum(token[:-_CHECKSUM_CHARS]))


def key_digest(token: str) -> bytes:
    """What is stored of a key. A key holds 256 random bits, so a plain hash is enough: nothing can be guessed."""
    return hashlib.sha256(token.encode()).digest()


def _checksum(body: str) -> str:
    return _base62(zlib.crc32(body.encode()), _CHECKSUM_CHARS)


def _base62(number: int, width: int) -> str:
    digits = []
    for _ in range(width):
        number, digit = divmod(number, len(_ALPHABET))
        digits.append(_ALPHABET[digit])
    return "".join(reversed(digits))


def clean_name(name: str) -> str:
    """The name to store, without surrounding whitespace, or ``InvalidRequestError`` (400): a project name's rule."""
    clean = name.strip()
    if "\x00" in clean:
        raise InvalidRequestError("Name must not contain NUL characters.")
    if any(unicodedata.category(c) == "Cc" or c in _BIDI_CONTROLS for c in clean):
        raise InvalidRequestError("Name must not contain control or bidirectional formatting characters.")
    if any(c in _INVISIBLE_AND_SEPARATORS for c in clean):
        raise InvalidRequestError(
            "Name must not contain zero-width spaces, soft hyphens, or line or paragraph separators."
        )
    if not 1 <= len(clean) <= MAX_NAME_LENGTH:
        raise InvalidRequestError(f"Key name must be 1 to {MAX_NAME_LENGTH} characters.")
    if not shows_something(clean):
        raise InvalidRequestError("Name must contain a character that can be seen.")
    return clean


def offered_scopes(ctx: TenantContext, registered: Iterable[Permission]) -> tuple[str, ...]:
    """The permissions a key made now, here, could name: those the caller holds, the key's own aside."""
    held = [p.name for p in registered if not p.name.startswith(_OWN_RESOURCE) and is_allowed(ctx, p)]
    return tuple(sorted(held))


def chosen_scopes(asked: Sequence[str], offered: Sequence[str]) -> tuple[str, ...]:
    """The scopes to store, each once and in order. ``InvalidRequestError`` for none, or one the caller does not
    hold: a key never gives what its user lacks (KEY-03)."""
    chosen = sorted(set(asked))
    if not chosen:
        raise InvalidRequestError("Choose at least one scope.")
    if not set(chosen) <= set(offered):
        raise InvalidRequestError("Each scope must be a permission you hold here.")
    return tuple(chosen)


@dataclass(frozen=True, slots=True)
class ApiKey:
    """A key as it is listed: never the key itself, nor its digest."""

    id: UUID
    user_id: UUID
    org_id: UUID | None
    name: str
    scopes: tuple[str, ...]
    start: str
    last_four: str
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None


@dataclass(frozen=True, slots=True)
class NewKey:
    """What is stored of a key that is being made."""

    name: str
    scopes: tuple[str, ...]
    digest: bytes
    start: str
    last_four: str
    created_at: datetime
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class FoundKey:
    """What the lookup by digest answers, before any context: enough to authenticate and no more."""

    id: UUID
    external_user_id: str
    external_org_id: str | None
    scopes: tuple[str, ...]
    digest: bytes
    expires_at: datetime
    last_used_at: datetime | None


@dataclass(frozen=True, slots=True)
class KeyAbilities:
    """What the caller may do with keys in one context. Not ``Capabilities``: the routes that manage keys declare an
    access kind, so that no key reaches them, and no permission stands behind a button (KEY-05)."""

    create: bool
    manage_all: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class ApiKeyCreated(DomainEvent):
    event_type: ClassVar[str] = "api_keys.created"
    key_id: UUID
    user_id: UUID
    org_id: UUID | None
    expires_at: datetime


API_KEY_CREATED_NOTICE = NoticeKind("api_keys.created", "An API key was made in your name")


def created_notice(event: ApiKeyCreated) -> Notice:
    """What a user is told when a key is made in their name (KEY-10), once for each key. It does not name the key: the
    name is free text, which an event's payload never carries, and the page it links to shows it."""
    return Notice(
        user_id=event.user_id,
        org_id=event.org_id,
        kind=API_KEY_CREATED_NOTICE.name,
        title=API_KEY_CREATED_NOTICE.label,
        body=f"A new key can act for you until {event.expires_at:%Y-%m-%d}. If you did not make it, revoke it.",
        link="/api-keys",
        key=f"{API_KEY_CREATED_NOTICE.name}:{event.key_id}",
    )
