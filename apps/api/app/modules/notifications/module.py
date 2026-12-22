"""Wiring for the notifications module."""

from __future__ import annotations

from dataclasses import dataclass

from app.kernel.http.auth import AuthDeps
from app.kernel.jobs import Job
from app.kernel.wiring import Contribution, Kernel
from app.modules.notifications.adapters import PgNotificationRepository
from app.modules.notifications.routes import build_router
from app.modules.notifications.service import NotificationService


@dataclass
class NotificationsModule:
    service: NotificationService
    contribution: Contribution


def build_notifications(kernel: Kernel, auth: AuthDeps) -> NotificationsModule:
    """``service`` is also the application's ``Notifier``: ``build_container`` puts it behind the port."""
    service = NotificationService(
        tx=kernel.transactions(PgNotificationRepository), kinds=kernel.notice_kinds, clock=kernel.clock
    )
    contribution = Contribution(
        routers=[build_router(service, auth, kernel.request_transaction, kernel.limit_writes(auth))],
        jobs=[
            Job(
                "prune-notifications",
                "Delete read notifications older than 90 days, and all older than a year.",
                "30 4 * * *",
                service.prune,
            )
        ],
    )
    return NotificationsModule(service, contribution)
