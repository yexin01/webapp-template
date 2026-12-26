"""Wiring for API keys: the module connects to the kernel's ``AccessKeys``, so that identity asks it first."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from app.kernel.authorization import Permission
from app.kernel.http.auth import AuthDeps
from app.kernel.jobs import TIME_BUDGET_SECONDS, Job
from app.kernel.wiring import Contribution, Kernel, Subscription
from app.modules.api_keys.adapters import PgApiKeyRepository
from app.modules.api_keys.domain import API_KEY_CREATED_NOTICE, ApiKeyCreated
from app.modules.api_keys.routes import build_router
from app.modules.api_keys.service import ApiKeyService
from app.modules.api_keys.settings import ApiKeySettings
from app.modules.identity.api import UserDeleted


@dataclass
class ApiKeysModule:
    service: ApiKeyService
    contribution: Contribution


def build_api_keys(
    settings: ApiKeySettings, kernel: Kernel, auth: AuthDeps, permissions: Callable[[], Iterable[Permission]]
) -> ApiKeysModule:
    """``permissions`` are those the application registers: what a key may be offered (KEY-03)."""
    service = ApiKeyService(
        kernel.transactions(PgApiKeyRepository),
        kernel.clock,
        kernel.rate_limiter,
        kernel.notifier,
        permissions=permissions,
        enabled=settings.api_keys_enabled,
        requests_per_minute=settings.api_key_requests_per_minute,
    )
    kernel.access_keys.connect(service)
    contribution = Contribution(
        routers=[build_router(service, auth, kernel.clock, kernel.request_transaction, kernel.limit_writes(auth))],
        subscriptions=[
            Subscription(ApiKeyCreated, "api_keys.tell_created", service.tell_created),
            Subscription(UserDeleted, "api_keys.forget_user", service.forget_user),
        ],
        jobs=[
            Job(
                "prune-api-keys",
                "Delete API keys 30 days after they expired.",
                "15 4 * * *",
                lambda: {"keys": service.prune(TIME_BUDGET_SECONDS / 2)},
            )
        ],
        notice_kinds=[API_KEY_CREATED_NOTICE],
    )
    return ApiKeysModule(service, contribution)
