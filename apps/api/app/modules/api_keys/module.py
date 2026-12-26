"""Wiring for the keys of the app's API: built after identity, whose sign-in asks it about keys.

``build_container`` then offers it what every module's routes take keys for, and connects it to the sign-in while
keys are on (``app.bootstrap``).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from app.kernel.http.auth import AuthDeps
from app.kernel.tenancy import TenantContext, VerifiedIdentity
from app.kernel.wiring import Contribution, Kernel, Subscription
from app.modules.api_keys.adapters import PgApiKeyRepository
from app.modules.api_keys.domain import KEY_CREATED_NOTICE, KeyCreated
from app.modules.api_keys.routes import build_router
from app.modules.api_keys.service import ApiKeyService
from app.modules.api_keys.settings import ApiKeysSettings
from app.modules.identity.api import UserDeleted


@dataclass
class ApiKeysModule:
    service: ApiKeyService
    contribution: Contribution


def build_api_keys(
    settings: ApiKeysSettings,
    kernel: Kernel,
    auth: AuthDeps,
    *,
    personal: Callable[[VerifiedIdentity], TenantContext],
    organization: Callable[[VerifiedIdentity, str], TenantContext],
    may_sign_in: Callable[[UUID, str], bool],
    prefix: str,
) -> ApiKeysModule:
    """``personal`` and ``organization`` resolve a key's context as identity resolves a session's, and ``may_sign_in``
    says whether the provider still lets its owner sign in (KEY-05). Neither of the last two takes a provider read that
    a session needs."""
    service = ApiKeyService(
        kernel.transactions(PgApiKeyRepository),
        kernel.clock,
        kernel.rate_limiter,
        kernel.notifier,
        prefix=prefix,
        requests_per_minute=settings.api_keys_requests_per_key_per_minute,
        enabled=settings.api_keys_enabled,
        personal=personal,
        organization=organization,
        may_sign_in=may_sign_in,
    )
    contribution = Contribution(
        routers=[build_router(service, auth, kernel.request_transaction, kernel.limit_writes(auth))],
        subscriptions=[
            Subscription(KeyCreated, "api_keys.tell_created", service.tell_created),
            Subscription(UserDeleted, "api_keys.forget_user", service.forget_user),
        ],
        notice_kinds=[KEY_CREATED_NOTICE],
    )
    return ApiKeysModule(service, contribution)
