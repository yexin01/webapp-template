"""Wiring for the first steps."""

from __future__ import annotations

from dataclasses import dataclass

from app.kernel.first_steps import FirstSteps
from app.kernel.http.auth import AuthDeps
from app.kernel.wiring import Contribution, Kernel
from app.modules.first_steps.adapters import PgDismissalRepository
from app.modules.first_steps.routes import build_router
from app.modules.first_steps.service import FirstStepsService


@dataclass
class FirstStepsModule:
    service: FirstStepsService
    # What the modules declared (``Contribution.first_steps``): the composition registers them once every module is
    # built, and the service asks them at each request.
    steps: FirstSteps
    contribution: Contribution


def build_first_steps(kernel: Kernel, auth: AuthDeps) -> FirstStepsModule:
    steps = FirstSteps()
    service = FirstStepsService(kernel.transactions(PgDismissalRepository), steps)
    router = build_router(service, auth, kernel.request_transaction, kernel.limit_writes(auth))
    return FirstStepsModule(service, steps, Contribution(routers=[router]))
