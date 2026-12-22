"""Wiring for the projects module."""

from __future__ import annotations

from dataclasses import dataclass

from app.kernel.http.auth import AuthDeps
from app.kernel.wiring import Contribution, Kernel, Subscription
from app.modules.projects.adapters import PgProjectRepository
from app.modules.projects.domain import ProjectCreated
from app.modules.projects.routes import (
    build_router,
    build_tools,  # pack:mcp
)
from app.modules.projects.service import ProjectService
from app.modules.projects.tools import build_model_tools  # pack:assistant


@dataclass
class ProjectsModule:
    service: ProjectService
    contribution: Contribution


def build_projects(kernel: Kernel, auth: AuthDeps) -> ProjectsModule:
    service = ProjectService(kernel.transactions(PgProjectRepository), kernel.analytics)
    contribution = Contribution(
        routers=[
            build_router(
                service, auth, kernel.request_transaction, kernel.limit_writes(auth), kernel.idempotent_creates
            )
        ],
        subscriptions=[Subscription(ProjectCreated, "projects.analytics", service.capture_created)],
        agent_tools=build_tools(service),  # pack:mcp
        model_tools=build_model_tools(service),  # pack:assistant
    )
    return ProjectsModule(service, contribution)
