"""The notifications' use cases, and their adapter of the kernel's ``Notifier``."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from app.kernel.application.outbox import prune_in_batches
from app.kernel.errors import NotFoundError
from app.kernel.jobs import TIME_BUDGET_SECONDS, JobSummary
from app.kernel.notices import Notice, NoticeKind, NoticeKinds
from app.kernel.pagination import PageCursor
from app.kernel.ports import Clock, Transactions
from app.kernel.tenancy import TenantContext
from app.modules.notifications.domain import KEEP, KEEP_READ, MAX_COUNTED, Notification, Preference, Unread
from app.modules.notifications.ports import NotificationRepository

_PRUNE_BATCH = 1000
NOT_FOUND = "Notification not found."


@dataclass(frozen=True, slots=True)
class Page:
    items: list[Notification]
    unread: Unread


class NotificationService:
    """Every read and change a user makes is of their own, in a transaction of their context; a notice is written by
    the worker, on its own."""

    def __init__(self, *, tx: Transactions[NotificationRepository], kinds: NoticeKinds, clock: Clock) -> None:
        self._tx = tx
        self._kinds = kinds
        self._clock = clock

    def notify(self, notice: Notice) -> None:
        """The kernel's ``Notifier`` (NTF-02). Nothing here is logged: a title or a body can hold what a user wrote."""
        kind = self._kinds.require(notice.kind)
        with self._tx.as_system() as t:
            t.repo.add(notice, self._clock.now(), can_turn_off=kind.can_turn_off)

    def list_notifications(self, ctx: TenantContext, limit: int, after: PageCursor | None) -> Page:
        with self._tx.as_tenant(ctx) as t:
            return Page(t.repo.page(ctx.user_id, limit, after), self._unread(t.repo, ctx.user_id))

    def mark_read(self, ctx: TenantContext, notification_id: UUID) -> Unread:
        with self._tx.as_tenant(ctx) as t:
            if not t.repo.mark_read(ctx.user_id, notification_id, self._clock.now()):
                raise NotFoundError(NOT_FOUND)
            return self._unread(t.repo, ctx.user_id)

    def mark_read_up_to(self, ctx: TenantContext, notification_id: UUID) -> Unread:
        """Mark all as read, up to the newest one the reader saw: what arrived since stays unread (NTF-05)."""
        with self._tx.as_tenant(ctx) as t:
            if not t.repo.mark_read_up_to(ctx.user_id, notification_id, self._clock.now()):
                raise NotFoundError(NOT_FOUND)
            return self._unread(t.repo, ctx.user_id)

    def preferences(self, ctx: TenantContext) -> list[Preference]:
        with self._tx.as_tenant(ctx) as t:
            off = t.repo.turned_off(ctx.user_id)
        return [Preference(kind.name, kind.label, kind.name not in off) for kind in self._optional()]

    def set_preference(self, ctx: TenantContext, name: str, enabled: bool) -> Preference:
        kind = next((kind for kind in self._optional() if kind.name == name), None)
        if kind is None:
            raise NotFoundError("This application has no setting for that kind of notification.")
        with self._tx.as_tenant(ctx) as t:
            if enabled:
                t.repo.turn_on(ctx.user_id, name)
            else:
                t.repo.turn_off(ctx.user_id, name)
        return Preference(kind.name, kind.label, enabled)

    def prune(self) -> JobSummary:
        """``prune-notifications`` (NTF-06)."""
        now = self._clock.now()

        def batch() -> int:
            with self._tx.as_system() as t:
                return t.repo.prune(now - KEEP_READ, now - KEEP, _PRUNE_BATCH)

        return {"notifications": prune_in_batches(batch, _PRUNE_BATCH, TIME_BUDGET_SECONDS)}

    def _optional(self) -> list[NoticeKind]:
        """The kinds that have a preference: a user cannot turn off one that guards their account (NTF-03)."""
        return [kind for kind in self._kinds.all() if kind.can_turn_off]

    @staticmethod
    def _unread(repo: NotificationRepository, user_id: UUID) -> Unread:
        return Unread.of(repo.count_unread(user_id, MAX_COUNTED + 1))
