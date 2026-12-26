"""Wiring for the audit module."""

from __future__ import annotations

from dataclasses import dataclass

from app.kernel.http.auth import AuthDeps
from app.kernel.wiring import Contribution, Kernel
from app.modules.audit.adapters import PgAuditRepository
from app.modules.audit.routes import build_router
from app.modules.audit.service import AuditService


@dataclass
class AuditModule:
    service: AuditService
    contribution: Contribution


def build_audit(kernel: Kernel, auth: AuthDeps) -> AuditModule:
    service = AuditService(tx=kernel.transactions(PgAuditRepository), limiter=kernel.rate_limiter, clock=kernel.clock)
    contribution = Contribution(
        routers=[build_router(service, auth, kernel.request_transaction, kernel.limit_writes(auth))]
    )
    return AuditModule(service, contribution)
