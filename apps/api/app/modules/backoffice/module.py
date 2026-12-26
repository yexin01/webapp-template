"""Wiring for the operators' console."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from app.kernel.http.auth import AuthDeps
from app.kernel.tenancy import TenantContext
from app.kernel.wiring import Contribution, Kernel, pick
from app.modules.backoffice.adapters import CheckoutMigrations, PgBackofficeRepository
from app.modules.backoffice.ports import ReleaseMigrations
from app.modules.backoffice.routes import Admission, build_router
from app.modules.backoffice.service import BackofficeService


@dataclass
class BackofficeModule:
    service: BackofficeService
    contribution: Contribution


def build_backoffice(
    kernel: Kernel,
    auth: AuthDeps,
    overrides: Mapping[str, Any],
    may_use_operator_tools: Callable[[TenantContext], bool],
) -> BackofficeModule:
    """``may_use_operator_tools`` is the diagnostics policy, passed in by the composition root: every route is refused
    (404) to whoever it says no to. The composition root also connects the service to the job registry, which then
    records how each run ended."""
    release: ReleaseMigrations = pick(overrides, "release_migrations", CheckoutMigrations)
    service = BackofficeService(
        kernel.transactions(PgBackofficeRepository),
        kernel.clock,
        jobs=kernel.jobs,
        handlers=kernel.handlers,
        release=release,
    )
    # As many reads at once as the request transactions admit, waiting as long for a place (request_scope.py).
    admission = Admission(kernel.database.api_pool_size, kernel.database.connect_timeout)
    router = build_router(service, auth, may_use_operator_tools, admission)
    return BackofficeModule(service, Contribution(routers=[router]))
