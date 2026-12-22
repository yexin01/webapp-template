"""The notification endpoints: the signed-in user's own, in their personal context."""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the
# dependency aliases defined inside the router factory at definition time.

from datetime import datetime
from typing import Annotated, Any, Self
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel

from app.kernel.authorization import Access
from app.kernel.http.auth import AuthDeps, requires
from app.kernel.http.schemas import StrictInput, errors
from app.kernel.pagination import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, decode_cursor, encode_cursor
from app.kernel.tenancy import TenantContext
from app.modules.notifications.domain import Notification as NotificationRecord
from app.modules.notifications.domain import Preference, Unread
from app.modules.notifications.service import NotificationService

Limit = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]
Cursor = Annotated[str | None, Query(max_length=200)]
KindName = Annotated[str, Path(max_length=81, description="The name of a kind, as the preferences list it")]


class Notification(BaseModel):
    id: UUID
    kind: str
    title: str
    body: str
    # A path of this application, or null.
    link: str | None
    # The organization it is about (its ID, as in the /orgs/{org_id} paths), or null when it is about you alone.
    org_id: str | None
    created_at: datetime
    read_at: datetime | None

    @classmethod
    def from_record(cls, record: NotificationRecord) -> Self:
        return cls(
            id=record.id,
            kind=record.kind,
            title=record.title,
            body=record.body,
            link=record.link,
            org_id=record.org_id,
            created_at=record.created_at,
            read_at=record.read_at,
        )


class UnreadCount(BaseModel):
    # At most 99: more_unread says that there are more.
    unread: int
    more_unread: bool

    @classmethod
    def from_record(cls, record: Unread) -> Self:
        return cls(unread=record.count, more_unread=record.more)


class NotificationPage(UnreadCount):
    items: list[Notification]
    next_cursor: str | None


class ReadUpTo(StrictInput):
    # The newest notification the reader saw: it and every older one are marked as read.
    up_to: UUID


class NotificationPreference(BaseModel):
    kind: str
    label: str
    enabled: bool

    @classmethod
    def from_record(cls, record: Preference) -> Self:
        return cls(kind=record.kind, label=record.label, enabled=record.enabled)


class NotificationPreferences(BaseModel):
    items: list[NotificationPreference]


class PreferenceChange(StrictInput):
    enabled: bool


def build_router(service: NotificationService, auth: AuthDeps, request_transaction: Any, write_limit: Any) -> APIRouter:
    router = APIRouter(
        prefix="/notifications",
        tags=["notifications"],
        dependencies=[Depends(auth.authenticate), Depends(request_transaction, scope="function"), write_limit],
    )
    Personal = Annotated[TenantContext, Depends(auth.personal)]
    own = requires(Access.OWN_ACCOUNT)

    @router.get("", dependencies=[own], responses=errors(400, 401, 403, 503))
    def list_notifications(ctx: Personal, limit: Limit = DEFAULT_PAGE_SIZE, cursor: Cursor = None) -> NotificationPage:
        """Your notifications, newest first, and how many are unread (counted up to 99)."""
        page = service.list_notifications(ctx, limit, decode_cursor(cursor))
        last = page.items[-1] if len(page.items) == limit else None
        return NotificationPage(
            items=[Notification.from_record(r) for r in page.items],
            next_cursor=encode_cursor(last.created_at, last.id) if last else None,
            unread=page.unread.count,
            more_unread=page.unread.more,
        )

    @router.post("/read-all", dependencies=[own], responses=errors(400, 401, 403, 404, 429, 503))
    def mark_all_notifications_read(ctx: Personal, body: ReadUpTo) -> UnreadCount:
        """Mark as read the newest notification you saw and every older one; what arrived since stays unread."""
        return UnreadCount.from_record(service.mark_read_up_to(ctx, body.up_to))

    @router.post("/{notification_id}/read", dependencies=[own], responses=errors(401, 403, 404, 429, 503))
    def mark_notification_read(ctx: Personal, notification_id: UUID) -> UnreadCount:
        """Mark one notification as read."""
        return UnreadCount.from_record(service.mark_read(ctx, notification_id))

    @router.get("/preferences", dependencies=[own], responses=errors(401, 403, 503))
    def list_notification_preferences(ctx: Personal) -> NotificationPreferences:
        """The kinds of notification this application sends, and which of them you want."""
        return NotificationPreferences(items=[NotificationPreference.from_record(p) for p in service.preferences(ctx)])

    @router.put("/preferences/{kind}", dependencies=[own], responses=errors(400, 401, 403, 404, 429, 503))
    def set_notification_preference(ctx: Personal, kind: KindName, change: PreferenceChange) -> NotificationPreference:
        """Turn one kind of notification on or off. While it is off, nothing of that kind is stored for you."""
        return NotificationPreference.from_record(service.set_preference(ctx, kind, change.enabled))

    return router
