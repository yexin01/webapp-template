"""Wiring for the projects module."""

from __future__ import annotations

from dataclasses import dataclass

from app.kernel.http.auth import AuthDeps
from app.kernel.public_events import PublicEvent  # pack:outgoing-webhooks
from app.kernel.wiring import Contribution, Kernel, Subscription
from app.modules.projects.adapters import PgProjectRepository
from app.modules.projects.domain import ProjectCreated
from app.modules.projects.routes import (
    build_prompts,  # pack:mcp
    build_resources,  # pack:mcp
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
        agent_resources=build_resources(service),  # pack:mcp
        agent_prompts=build_prompts(),  # pack:mcp
        model_tools=build_model_tools(service),  # pack:assistant
        # pack:outgoing-webhooks:start
        public_events=[PublicEvent("project.created", "A project was created.", ProjectCreated, data=("project_id",))],
        # pack:outgoing-webhooks:end
        search_sources=[service.search_source()],  # pack:app-search
        first_steps=[service.first_step()],  # pack:first-steps
        row_formats=[service.row_format()],  # pack:import-export
    )
    return ProjectsModule(service, contribution)
