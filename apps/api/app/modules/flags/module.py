"""Wiring for the flags module."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from app.kernel.http.auth import AuthDeps
from app.kernel.tenancy import TenantContext
from app.kernel.wiring import Contribution, Kernel, Subscription
from app.modules.flags.adapters import PgFlagRepository
from app.modules.flags.domain import PREVIEW
from app.modules.flags.routes import build_router
from app.modules.flags.service import FlagService
from app.modules.identity.api import UserDeleted


@dataclass
class FlagsModule:
    service: FlagService
    contribution: Contribution


def build_flags(
    kernel: Kernel, auth: AuthDeps, *, may_use_operator_tools: Callable[[TenantContext], bool]
) -> FlagsModule:
    """``service`` is also the application's ``Flags``: ``build_container`` connects it to the port.
    ``may_use_operator_tools`` is the diagnostics' operator policy (DEC-014)."""
    service = FlagService(
        tx=kernel.transactions(PgFlagRepository),
        declared=kernel.flag_registry,
        may_operate=may_use_operator_tools,
        rate_limiter=kernel.rate_limiter,
        clock=kernel.clock,
        writes_per_minute=kernel.writes_per_user_per_minute,
    )
    contribution = Contribution(
        routers=[build_router(service, auth)],
        flags=[PREVIEW],
        subscriptions=[Subscription(UserDeleted, "flags.forget_user", service.forget_user)],
    )
    return FlagsModule(service, contribution)
