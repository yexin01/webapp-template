"""Which rule answers for a caller and which users a share admits (FLAG-02), the permission to read a caller's
values, and the pack's own flag.

What a module declares and what code asks are the kernel's (``app.kernel.feature_flags``).
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from app.kernel.authorization import ALL_ROLES, Permission
from app.kernel.feature_flags import FeatureFlag

# Every signed-in context may read the values of its public flags (FLAG-05). A value is not a permission (FLAG-06).
FLAGS_READ = Permission("flags:read", personal=True, org_roles=ALL_ROLES)

# The pack's own flag: off until a rule turns it on, and then one more line on the Feature flags page.
EXAMPLE = FeatureFlag("feature_flags.example", "One more line on the Feature flags page.", public=True)

# A share admits places of this many: hundredths of a percent.
_PLACES = 10_000


@dataclass(frozen=True, slots=True)
class Rule:
    """What one row of app.feature_flag_rules says of a key for one subject: a user, an organization, or everyone when
    both are None. Everyone's rule, and no other, has a share from 0 to 100 percent."""

    key: str
    org_id: UUID | None
    user_id: UUID | None
    enabled: bool
    share: int | None

    def __post_init__(self) -> None:
        if self.org_id is not None and self.user_id is not None:
            raise ValueError("a rule is for one user, one organization or everyone")
        if (self.share is None) == (self.org_id is None and self.user_id is None):
            raise ValueError("a rule for everyone has a share, and no other rule does")
        if self.share is not None and not 0 <= self.share <= 100:
            raise ValueError("a rule's share is 0 to 100 percent")


def place(key: str, user_id: UUID) -> int:
    """Where a user stands among a flag's 10,000 places: the first eight bytes of SHA-256 over the key, a zero byte and
    the user's ID in this application (as a UUID is written: lower case, with hyphens), as a number modulo 10,000.
    The key is in it, so that two flags do not admit the same users first."""
    digest = hashlib.sha256(key.encode() + b"\x00" + str(user_id).encode()).digest()
    return int.from_bytes(digest[:8], "big") % _PLACES


def resolve(flag: FeatureFlag, rules: Iterable[Rule], *, user_id: UUID, org_id: UUID | None) -> bool:
    """Whether ``flag`` is on for a user, in the context of the organization ``org_id``, or in their own (None).

    The most specific rule of the flag's key answers: the user's, else that organization's, else everyone's, which is
    on for the users whose place its share reaches, else the flag's default. A rule of another key is ignored.
    """
    own: Rule | None = None
    theirs: Rule | None = None
    everyone: Rule | None = None
    for rule in rules:
        if rule.key != flag.key:
            continue
        if rule.user_id is not None:
            own = rule if rule.user_id == user_id else own
        elif rule.org_id is not None:
            theirs = rule if rule.org_id == org_id else theirs
        else:
            everyone = rule
    if own is not None:
        return own.enabled
    if theirs is not None:
        return theirs.enabled
    if everyone is not None:
        return everyone.enabled and place(flag.key, user_id) < (everyone.share or 0) * 100
    return flag.default


def describe(rule: Rule | None) -> str:
    """A rule as the command prints it and writes it in the audit log: none, off, on, or on with everyone's share."""
    if rule is None:
        return "none"
    if not rule.enabled:
        return "off"
    return "on" if rule.share is None else f"on percent={rule.share}"


def subject_label(organization: str | None, user_id: UUID | None) -> str:
    """A rule's subject as the command names it: an organization by its Clerk ID, as the API's paths do, a user by
    their ID in this application, or everyone."""
    if organization is not None:
        return f"organization={organization}"
    return "everyone" if user_id is None else f"user={user_id}"


@dataclass(frozen=True, slots=True)
class StoredRule:
    """A rule as it is stored: with the Clerk ID of its organization, and when it was last set."""

    rule: Rule
    organization: str | None
    set_at: datetime

    @property
    def subject(self) -> str:
        return subject_label(self.organization, self.rule.user_id)


@dataclass(frozen=True, slots=True)
class FlagListing:
    """A key with its rules: the flag a module declares for it, or None when none does, whose rules are ignored."""

    key: str
    flag: FeatureFlag | None
    rules: tuple[StoredRule, ...]


@dataclass(frozen=True, slots=True)
class Change:
    """What the command did to one rule. ``before`` equal to ``after`` means nothing was written."""

    key: str
    subject: str
    before: str
    after: str

    @property
    def changed(self) -> bool:
        return self.before != self.after


def listing_lines(listing: FlagListing) -> list[str]:
    """What ``python -m app.cli flags list`` prints for one key: the flag, then each of its rules, times in UTC."""
    flag = listing.flag
    if flag is None:
        head = f"{listing.key}  undeclared  its rules are ignored"
    else:
        default, public = "on" if flag.default else "off", "yes" if flag.public else "no"
        head = f"{listing.key}  flag  default={default}  public={public}  {' '.join(flag.description.split())}"
    return [head] + [
        f"{listing.key}  {stored.subject}  {describe(stored.rule)}  "
        f"set={stored.set_at.astimezone(UTC):%Y-%m-%dT%H:%M:%SZ}"
        for stored in listing.rules
    ]


def change_line(change: Change) -> str:
    """What ``flags set`` and ``flags clear`` print: the rule's value before and after."""
    told = f"{change.before} -> {change.after}" if change.changed else f"unchanged: {change.after}"
    return f"{change.key}  {change.subject}  {told}"
