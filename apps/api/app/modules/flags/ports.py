"""What the service needs from storage."""

from __future__ import annotations

from collections.abc import Collection
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.modules.flags.domain import Match, Override


class FlagRepository(Protocol):
    def match(self, keys: Collection[str], user_id: UUID, org_id: UUID | None) -> dict[str, Match]:
        """What the rules of ``keys`` say for this caller, for those that have a rule. One statement."""
        ...

    def overrides(self) -> list[Override]:
        """Every stored rule, by key."""
        ...

    def revision(self, key: str) -> UUID | None:
        """The revision of the rule of ``key``; None when it has none."""
        ...

    def create(self, override: Override) -> bool:
        """Store the rule of a key that has none. False, and nothing stored, when it has one."""
        ...

    def replace(self, override: Override, replaces: UUID) -> bool:
        """Store the whole rule in place of the one of revision ``replaces``. False, and nothing changed, when that is
        no longer what is stored."""
        ...

    def delete(self, key: str, replaces: UUID | None = None) -> bool:
        """Delete the rule of ``key``, only the one of revision ``replaces`` when it is given. False when there was no
        such rule."""
        ...

    def forget_user(self, user_id: UUID, now: datetime) -> None:
        """Take ``user_id`` out of every rule's users, and delete the rules that then say nothing. A rule that named
        them gets a new revision."""
        ...
