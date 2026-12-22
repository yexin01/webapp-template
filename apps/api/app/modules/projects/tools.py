"""What the projects module offers to the assistant."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.kernel.http.schemas import StrictInput
from app.kernel.model_tools import ModelTool
from app.kernel.tenancy import TenantContext
from app.modules.projects.domain import PROJECT_READ
from app.modules.projects.service import ProjectService


class ListProjects(StrictInput):
    limit: int = Field(default=20, ge=1, le=50, description="How many projects to return, newest first.")


class ListedProject(BaseModel):
    id: UUID
    name: str
    created_at: datetime


class ListedProjects(BaseModel):
    projects: list[ListedProject]
    has_more: bool


def build_model_tools(projects: ProjectService) -> list[ModelTool]:
    def list_projects(ctx: TenantContext, args: ListProjects) -> ListedProjects:
        # One more than asked for, so that the answer can say whether there are others.
        found = projects.list(ctx, args.limit + 1, None)
        listed = [ListedProject(id=p.id, name=p.name, created_at=p.created_at) for p in found[: args.limit]]
        return ListedProjects(projects=listed, has_more=len(found) > args.limit)

    return [
        ModelTool(
            name="list_projects",
            label="Read the projects",
            description="The projects of the current workspace, newest first, with their names and creation times.",
            input=ListProjects,
            requirement=PROJECT_READ,
            run=list_projects,
            untrusted=True,  # another member may have written a name
        )
    ]
