"""Project use cases."""

from __future__ import annotations

from uuid import UUID

from app.kernel.application.tenant_writes import guarded_write, require_member
from app.kernel.authorization import authorize, is_allowed
from app.kernel.errors import DependencyUnavailableError, NotFoundError
from app.kernel.events import Delivered
from app.kernel.first_steps import FirstStep  # pack:first-steps
from app.kernel.pagination import PageCursor, bounded_limit
from app.kernel.ports import Analytics, Transactions, Tx
from app.kernel.row_formats import Column, Row, RowFormat  # pack:import-export
from app.kernel.search_sources import Found, SearchSource  # pack:app-search
from app.kernel.tenancy import TenantContext
from app.modules.projects.domain import (
    PROJECT_CREATE,
    PROJECT_DELETE,
    PROJECT_READ,
    Capabilities,
    Project,
    ProjectCreated,
    clean_name,
)
from app.modules.projects.ports import ProjectRepository


class ProjectService:
    def __init__(self, tx: Transactions[ProjectRepository], analytics: Analytics) -> None:
        self._tx = tx
        self._analytics = analytics

    def list(self, ctx: TenantContext, limit: int, after: PageCursor | None) -> list[Project]:
        authorize(ctx, PROJECT_READ)
        with self._tx.as_tenant(ctx) as t:
            return t.repo.list(ctx, bounded_limit(limit), after)

    # pack:mcp:start
    def get(self, ctx: TenantContext, project_id: UUID) -> Project:
        """One of the context's projects, as ``list`` reads it. 404 when the context has none with this ID, so another
        user's project and another organization's look like one that was deleted (AGT-09)."""
        authorize(ctx, PROJECT_READ)
        with self._tx.as_tenant(ctx) as t:
            project = t.repo.get(ctx, project_id)
        if project is None:
            raise NotFoundError()
        return project

    # pack:mcp:end
    # pack:app-search:start
    def search_titles(self, ctx: TenantContext, query: str, limit: int) -> tuple[Found, ...]:
        """The context's projects whose name holds every word of ``query``, for the search over the application's
        rows: what ``list`` reads, narrowed by name (FIND-02)."""
        authorize(ctx, PROJECT_READ)
        with self._tx.as_tenant(ctx) as t:
            return t.repo.search_titles(ctx, query, bounded_limit(limit))

    def search_source(self) -> SearchSource:
        """How projects are found (FIND-01). A hit opens the dashboard, which lists them: no page opens one project
        by its address."""
        return SearchSource("projects", "Projects", PROJECT_READ, self.search_titles, "/dashboard")

    # pack:app-search:end
    # pack:first-steps:start
    def first_step(self) -> FirstStep:
        """A first project (STEP-01): done while ``list`` reads one in the caller's context (STEP-02)."""
        return FirstStep(
            key="projects.create",
            title="Create a project",
            description="Name your first project on the dashboard.",
            path="/dashboard",
            permission=PROJECT_CREATE,
            done=lambda ctx: bool(self.list(ctx, 1, None)),
        )

    # pack:first-steps:end
    # pack:import-export:start
    def file_rows(self, ctx: TenantContext, limit: int, after: PageCursor | None) -> tuple[Row, ...]:
        """A page of ``list``, as the rows of a file."""
        return tuple(
            Row({"name": p.name, "id": str(p.id), "created_at": p.created_at}, PageCursor(p.created_at, p.id))
            for p in self.list(ctx, limit, after)
        )

    def row_format(self) -> RowFormat:
        """How projects are written to a CSV file and read back (CSV-01): an export is what ``list`` reads, and an
        import makes each row's name a project with ``create``. The id and the creation time are only written."""
        return RowFormat(
            kind="projects",
            label="Projects",
            columns=(
                Column("name", "string", required=True),
                Column("id", "string", exported_only=True),
                Column("created_at", "datetime", exported_only=True),
            ),
            read_permission=PROJECT_READ,
            page=self.file_rows,
            create_permission=PROJECT_CREATE,
            check=lambda values: clean_name(values["name"]),
            create=lambda ctx, values: self.create(ctx, values["name"]),
        )

    # pack:import-export:end
    def capabilities(self, ctx: TenantContext) -> Capabilities:
        """The UI shows actions from this, never from a role: one flag per action a route enforces."""
        return Capabilities(create=is_allowed(ctx, PROJECT_CREATE), delete=is_allowed(ctx, PROJECT_DELETE))

    def create(self, ctx: TenantContext, name: str) -> Project:
        authorize(ctx, PROJECT_CREATE)
        clean = clean_name(name)
        with self._tx.as_tenant(ctx) as t:
            # Since the context was resolved: a removal is a 404, not an RLS error (TEN-05), and a downgrade to a
            # role without the create permission is a 403 (TEN-07).
            require_member(t, ctx, PROJECT_CREATE)
            project = t.repo.create(ctx, clean)
            t.record(ProjectCreated(project_id=project.id, user_id=ctx.user_id, org_id=ctx.org_id, context=ctx.kind))
        return project

    def delete(self, ctx: TenantContext, project_id: UUID, request_id: str | None) -> None:
        def remove(t: Tx[ProjectRepository]) -> None:
            if not t.repo.delete(ctx, project_id):
                raise NotFoundError()

        guarded_write(
            self._tx,
            ctx,
            PROJECT_DELETE,
            target_type="project",
            target_id=project_id,
            request_id=request_id,
            write=remove,
        )

    def capture_created(self, delivered: Delivered[ProjectCreated]) -> None:
        """Outbox handler: product analytics, after commit.

        A redelivery sends the same analytics event (the outbox event's ID and
        time), which the provider deduplicates. Raises unless the export is
        confirmed, so the outbox retries it instead of marking it processed.
        """
        event = delivered.event
        self._analytics.capture(
            event.user_id,
            "project_created",
            {"context": event.context.value},
            event_id=delivered.id,
            occurred_at=delivered.occurred_at,
        )
        if not self._analytics.flush():
            raise DependencyUnavailableError("Analytics export could not be confirmed.")
