"""What the service needs from storage."""

from __future__ import annotations

from collections.abc import Collection
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.modules.flags.domain import Match, Override, Rule


class FlagRepository(Protocol):
    def match(self, keys: Collection[str], user_id: UUID, org_id: UUID | None) -> dict[str, Match]:
        """What the rules of ``keys`` say for this caller, for those that have a rule. One statement."""
        ...

    def overrides(self) -> list[Override]:
        """Every stored rule, by key."""
        ...

    def save(self, key: str, rule: Rule, now: datetime) -> None:
        """Store ``rule`` as the whole rule of ``key``, replacing any."""
        ...

    def delete(self, key: str) -> bool:
        """Delete the rule of ``key``. False when it had none."""
        ...

    def forget_user(self, user_id: UUID) -> None:
        """Take ``user_id`` out of every rule's users, and delete the rules that then say nothing."""
        ...
