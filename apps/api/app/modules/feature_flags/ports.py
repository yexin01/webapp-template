"""What the service needs from storage."""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from app.modules.feature_flags.domain import Rule, StoredRule


class FlagRuleRepository(Protocol):
    def visible_rules(self, user_id: UUID, org_id: UUID | None) -> list[Rule]:
        """Everyone's rules, the user's own and those of the organization ``org_id``."""
        ...

    def lock_organization(self, org_id: UUID | None, clerk_org_id: str) -> tuple[UUID, str] | None:
        """As the worker: the organization with this ID or this Clerk ID that is not deleted, as its ID and Clerk ID,
        kept from being marked deleted until the transaction ends. None when there is none."""
        ...

    def lock_user(self, user_id: UUID) -> bool:
        """As the worker: whether the user exists and is not deleted, kept from being marked deleted until the
        transaction ends."""
        ...

    def lock_rule(self, key: str, org_id: UUID | None, user_id: UUID | None) -> Rule | None:
        """As the worker: the rule of this key and subject, which only one change at a time may read and write until
        the transaction ends."""
        ...

    def save_rule(self, rule: Rule) -> None:
        """As the worker: the one rule of its key and subject, new or changed, set now."""
        ...

    def delete_rule(self, key: str, org_id: UUID | None, user_id: UUID | None) -> None: ...

    def all_rules(self) -> list[StoredRule]:
        """As the worker: every rule, by key, and for a key everyone's first, then organizations', then users'."""
        ...
