"""What the service needs from storage."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.kernel.notices import Notice
from app.kernel.pagination import PageCursor
from app.modules.notifications.domain import Notification


class NotificationRepository(Protocol):
    def add(self, notice: Notice, now: datetime, *, can_turn_off: bool) -> None:
        """As the worker: store the notice unless its user is deleted or unknown, turned its kind off (which counts
        for a kind that ``can_turn_off`` only), or is not a member of its organization, or already has one with its
        key. It is newer than every one the user has."""
        ...

    def page(self, user_id: UUID, limit: int, after: PageCursor | None) -> list[Notification]:
        """The user's notifications, newest first."""
        ...

    def count_unread(self, user_id: UUID, limit: int) -> int:
        """How many are unread, counting no further than ``limit``."""
        ...

    def mark_read(self, user_id: UUID, notification_id: UUID, now: datetime) -> bool:
        """Mark one as read, if it is not already. False when the user has none with this id."""
        ...

    def mark_read_up_to(self, user_id: UUID, notification_id: UUID, now: datetime) -> bool:
        """Mark this one and every older one as read. False when the user has none with this id."""
        ...

    def turned_off(self, user_id: UUID) -> set[str]: ...

    def turn_off(self, user_id: UUID, kind: str) -> None: ...

    def turn_on(self, user_id: UUID, kind: str) -> None: ...

    def prune(self, read_before: datetime, all_before: datetime, limit: int) -> int:
        """As the worker: delete up to ``limit`` of those made before ``all_before``, and then of the read ones made
        before ``read_before``, oldest first. Fewer than ``limit`` means that none of either is left."""
        ...
