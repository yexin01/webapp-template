"""Project rules: permissions, validation, and events. No frameworks."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import ClassVar
from uuid import UUID

from app.kernel.authorization import ADMIN_ONLY, ALL_ROLES, Permission
from app.kernel.errors import InvalidRequestError
from app.kernel.events import DomainEvent
from app.kernel.tenancy import ContextKind
from app.kernel.text import shows_something

MAX_NAME_LENGTH = 120
# The bidirectional formatting characters (marks, embeddings, overrides, isolates): wherever a name is shown, they
# can reorder the text around them, so it reads other than it is stored.
_BIDI_CONTROLS = frozenset("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
# Characters that render as nothing (the soft hyphen, U+200B ZERO WIDTH SPACE, U+2060 WORD JOINER, U+FEFF ZERO WIDTH
# NO-BREAK SPACE), and the line and paragraph separators, at which str.splitlines() breaks a name. With them, two names
# that read the same differ, or a name is shown on two lines.
_INVISIBLE_AND_SEPARATORS = frozenset("\u00ad\u200b\u2060\ufeff\u2028\u2029")

PROJECT_READ = Permission("project:read", personal=True, org_roles=ALL_ROLES)
PROJECT_CREATE = Permission("project:create", personal=True, org_roles=ALL_ROLES)
PROJECT_DELETE = Permission("project:delete", personal=True, org_roles=ADMIN_ONLY)


@dataclass(frozen=True, slots=True)
class Project:
    id: UUID
    name: str
    org_id: UUID | None
    created_by: UUID
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Capabilities:
    """What the caller may do with projects in one context: the permissions above, evaluated."""

    create: bool
    delete: bool


def clean_name(name: str) -> str:
    """The name to store, without surrounding whitespace. ``InvalidRequestError`` (400) refuses one that is empty or
    too long, or that holds a control character (Unicode category Cc: the C0 and C1 controls, TAB, LF, CR and DEL
    among them), a bidirectional formatting character, a character that renders as nothing (the soft hyphen, U+200B,
    U+2060, U+FEFF), or a line or paragraph separator. Zero-width joiners and non-joiners, variation selectors and
    tag characters stay: emoji sequences and some scripts need them. A name made only of those, or of marks that go on
    a letter, or of blank characters such as the Hangul fillers, is refused too: a list would show a row with nothing
    to read or click. The name is not normalized: NFC would rewrite CJK compatibility ideographs.
    """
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
        raise InvalidRequestError(f"Project name must be 1 to {MAX_NAME_LENGTH} characters.")
    if not shows_something(clean):
        raise InvalidRequestError("Name must contain a character that can be seen.")
    return clean


@dataclass(frozen=True, slots=True, kw_only=True)
class ProjectCreated(DomainEvent):
    event_type: ClassVar[str] = "projects.created"
    project_id: UUID
    user_id: UUID
    org_id: UUID | None
    context: ContextKind
