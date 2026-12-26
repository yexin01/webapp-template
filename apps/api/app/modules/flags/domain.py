"""The flags' rules (FLAG-02, FLAG-03): what an operator may say about a flag, and who it is then on for."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.kernel.flags import Flag

# The flag the pack declares itself (FLAG-07): its page shows the reader their own value of it, so that the feature is
# seen working in an app with no other flag.
PREVIEW = Flag(
    "flags.preview",
    "Shows a note on the Feature flags page, so that a flag can be seen working.",
    browser_visible=True,
)

# Of users, and of organizations: what a person names one by one is a short list. The migration holds the same bound.
MAX_TARGETS = 1_000


@dataclass(frozen=True, slots=True)
class Rule:
    """What an operator says about one flag. ``everyone`` and ``percentage`` are None where nothing is said; the two
    lists name the users and the organizations that get the flag whatever the percentage, by their internal IDs."""

    everyone: bool | None = None
    percentage: int | None = None
    users: tuple[UUID, ...] = ()
    organizations: tuple[UUID, ...] = ()

    def __post_init__(self) -> None:
        if self.percentage is not None and not 0 <= self.percentage <= 100:
            raise ValueError("a percentage is 0 to 100")
        for name in ("users", "organizations"):
            targets: tuple[UUID, ...] = tuple(sorted(set(getattr(self, name))))
            if len(targets) > MAX_TARGETS:
                raise ValueError(f"at most {MAX_TARGETS} {name}")
            object.__setattr__(self, name, targets)

    @property
    def says_nothing(self) -> bool:
        return self.everyone is None and self.percentage is None and not self.users and not self.organizations


@dataclass(frozen=True, slots=True)
class Override:
    """The rule stored for a flag, when it last changed, and the revision a change names to replace it."""

    key: str
    rule: Rule
    changed_at: datetime
    revision: UUID


@dataclass(frozen=True, slots=True)
class Match:
    """What one read tells about one flag's rule for one caller. It names no target but the caller's own."""

    everyone: bool | None
    percentage: int | None
    targets_user: bool
    targets_organization: bool


def bucket(key: str, subject: UUID) -> int:
    """Where ``subject`` stands for the flag ``key``, 0 to 99: the first eight bytes of the SHA-256 of the two. It
    never changes, so who has a flag at 10 per cent still has it at 20; and it takes the key, so that two flags at the
    same percentage do not select the same ones. Changing this function deals every percentage anew."""
    digest = hashlib.sha256(f"{key}:{subject}".encode("ascii")).digest()
    return int.from_bytes(digest[:8], "big") % 100


def decide(flag: Flag, match: Match | None, *, user_id: UUID, org_id: UUID | None) -> bool:
    """Whether ``flag`` is on for a user, acting in the organization ``org_id`` or, when it is None, on their own.

    The first that says anything decides: on or off for everyone (so "off" stops a rollout without losing it), then a
    target (the user in any context, the organization in its own), then the percentage, of the organization in an
    organization's context and of the user in the personal one, and else the flag's default.
    """
    if match is None:
        return flag.default
    if match.everyone is not None:
        return match.everyone
    if match.targets_user or match.targets_organization:
        return True
    if match.percentage is None:
        return flag.default
    return bucket(flag.key, user_id if org_id is None else org_id) < match.percentage
