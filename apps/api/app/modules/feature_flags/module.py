"""Wiring for the feature_flags module."""

from __future__ import annotations

from dataclasses import dataclass

from app.kernel.feature_flags import FlagDeclarations
from app.kernel.http.auth import AuthDeps
from app.kernel.wiring import Contribution, Kernel
from app.modules.feature_flags.adapters import PgFlagRuleRepository
from app.modules.feature_flags.domain import EXAMPLE
from app.modules.feature_flags.routes import build_router
from app.modules.feature_flags.service import FlagService


@dataclass
class FeatureFlagsModule:
    service: FlagService
    contribution: Contribution


def build_feature_flags(kernel: Kernel, auth: AuthDeps, declarations: FlagDeclarations) -> FeatureFlagsModule:
    """``service`` is also the application's ``Flags``: ``build_container`` puts it behind ``Kernel.flags``.

    ``declarations`` holds every module's flags, which ``build_container`` registers once they are all built.
    """
    service = FlagService(kernel.transactions(PgFlagRuleRepository), declarations)
    contribution = Contribution(
        routers=[build_router(service, auth, kernel.request_transaction)],
        feature_flags=[EXAMPLE],
    )
    return FeatureFlagsModule(service, contribution)
