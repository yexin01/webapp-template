"""The routes of CSV import and export, in the personal context and in organizations (CSV-01 to CSV-07)."""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the
# dependency aliases defined inside the router factory at definition time.

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from pydantic import BaseModel, Field, StringConstraints

from app.kernel.authorization import Access
from app.kernel.http.auth import AuthDeps, requires
from app.kernel.http.idempotency import IdempotentCreate, IdempotentCreates, idempotency_responses
from app.kernel.http.schemas import StrictInput, errors
from app.kernel.pagination import decode_cursor, encode_cursor
from app.kernel.row_formats import MAX_KIND_LENGTH, ColumnType
from app.kernel.tenancy import TenantContext
from app.modules.import_export.domain import ROWS_EXPORT, ROWS_IMPORT, Reading
from app.modules.import_export.service import ImportExportService, Usable

Kind = Annotated[str, Path(max_length=MAX_KIND_LENGTH, description="A kind of row, as `row-formats` lists it")]
Cursor = Annotated[str | None, Query(max_length=200, description="Where the next file starts: from `Link`")]

LIST_ERRORS = errors(401, 403, 503)
EXPORT_ERRORS = errors(400, 401, 403, 404, 429, 503)
CHECK_ERRORS = errors(400, 401, 403, 404, 429, 503)
IMPORT_ERRORS = errors(400, 401, 403, 404, 429, 503)
NOT_A_MEMBER = errors(404)
# The export's answer is a file, not JSON: FastAPI documents it from this.
CSV_FILE: dict[int | str, dict[str, Any]] = {
    200: {
        "description": (
            "The file: UTF-8 with a byte order mark, comma-separated (RFC 4180), with a header of column names. A text "
            "cell that a spreadsheet would take for a formula starts with an apostrophe."
        ),
        "content": {"text/csv": {"schema": {"type": "string"}}},
        "headers": {
            "Content-Disposition": {
                "description": 'attachment; filename="<kind>-<YYYY-MM-DD>.csv"',
                "required": True,
                "schema": {"type": "string"},
            },
            "Link": {
                "description": 'The next file, as `<path?cursor=...>; rel="next"`, when the list holds more rows.',
                "schema": {"type": "string"},
            },
        },
    }
}


class RowFormatColumn(BaseModel):
    name: str
    type: ColumnType
    required: bool
    # Written to an export, and never read by an import.
    exported_only: bool


class RowFormatCapabilities(BaseModel):
    export: bool
    import_: bool = Field(serialization_alias="import")


class RowFormatListing(BaseModel):
    kind: str
    label: str
    columns: list[RowFormatColumn]
    # What the caller may do in this context. The UI shows actions from it, not from a role (ARCH-03).
    can: RowFormatCapabilities

    @classmethod
    def from_usable(cls, usable: Usable) -> "RowFormatListing":
        declared = usable.format
        return cls(
            kind=declared.kind,
            label=declared.label,
            columns=[
                RowFormatColumn(
                    name=column.name, type=column.type, required=column.required, exported_only=column.exported_only
                )
                for column in declared.columns
            ],
            can=RowFormatCapabilities(export=usable.can_export, import_=usable.can_import),
        )


class RowFormatList(BaseModel):
    # The kinds the caller may export or import here.
    formats: list[RowFormatListing]
    # The most rows of one import, and of one export file.
    max_import_rows: int
    max_export_rows: int


class ImportFile(StrictInput):
    # As it was sent. The gate's stripping would take the tab an empty first name begins with, and the blank lines a
    # row's number counts (CSV-07).
    text: Annotated[str, StringConstraints(strip_whitespace=False)] = Field(
        description="The CSV file, as text (decoded from UTF-8)"
    )


class RowProblem(BaseModel):
    # As a spreadsheet numbers it: the header is row 1.
    row: int
    column: str | None
    message: str


class ImportCheck(BaseModel):
    # The rows with something in them, after the header.
    rows: int
    delimiter: Literal[",", ";", "\t"]
    # Columns of the file that an import does not read, by name.
    columns_ignored: list[str]
    error_count: int
    # The first 100 of them.
    errors: list[RowProblem]

    @classmethod
    def from_reading(cls, reading: Reading) -> "ImportCheck":
        return cls(
            rows=reading.rows,
            delimiter=reading.delimiter,
            columns_ignored=list(reading.ignored),
            error_count=reading.error_count,
            errors=[RowProblem(row=p.row, column=p.column, message=p.message) for p in reading.errors],
        )


class ImportResult(BaseModel):
    kind: str
    created: int


def listing(service: ImportExportService, ctx: TenantContext) -> RowFormatList:
    return RowFormatList(
        formats=[RowFormatListing.from_usable(usable) for usable in service.usable(ctx)],
        max_import_rows=service.max_import_rows,
        max_export_rows=service.max_export_rows,
    )


def download(
    service: ImportExportService, ctx: TenantContext, kind: str, cursor: str | None, request: Request
) -> Response:
    """The export as a download. The cursor is read first: a bad one is a 400 whatever the kind."""
    exported = service.export(ctx, kind, decode_cursor(cursor))
    headers = {"Content-Disposition": f'attachment; filename="{exported.name}"'}
    if exported.next is not None:
        following = encode_cursor(exported.next.created_at, exported.next.id)
        headers["Link"] = f'<{request.url.path}?cursor={following}>; rel="next"'
    return Response(exported.content, media_type="text/csv", headers=headers)


def build_router(
    service: ImportExportService,
    auth: AuthDeps,
    request_transaction: Any,
    write_limit: Any,
    idempotent_creates: IdempotentCreates,
) -> APIRouter:
    router = APIRouter(tags=["import-export"], dependencies=[Depends(auth.authenticate)])
    Personal = Annotated[TenantContext, Depends(auth.personal)]
    Organization = Annotated[TenantContext, Depends(auth.organization)]
    Idempotent = Annotated[IdempotentCreate, Depends(idempotent_creates.dependency)]
    # An export and an import touch only the database: each runs in one request transaction, which an import needs to
    # write all of its rows or none. A check writes nothing, and holds no connection while it reads the file.
    transaction = Depends(request_transaction, scope="function")

    @router.get(
        "/row-formats",
        response_model=RowFormatList,
        responses=LIST_ERRORS,
        dependencies=[transaction, requires(Access.OWN_ACCOUNT)],
    )
    def list_row_formats(ctx: Personal) -> RowFormatList:
        """List the kinds of rows you may export or import in your personal context, with their columns."""
        return listing(service, ctx)

    @router.get(
        "/orgs/{org_id}/row-formats",
        response_model=RowFormatList,
        responses={**LIST_ERRORS, **NOT_A_MEMBER},
        dependencies=[transaction, requires(Access.ANY_MEMBER)],
    )
    def list_org_row_formats(ctx: Organization) -> RowFormatList:
        """List the kinds of rows you may export or import in the organization, with their columns."""
        return listing(service, ctx)

    @router.get(
        "/exports/{kind}",
        response_class=Response,
        responses={**CSV_FILE, **EXPORT_ERRORS},
        dependencies=[transaction, requires(ROWS_EXPORT)],
    )
    def get_export(kind: Kind, ctx: Personal, request: Request, cursor: Cursor = None) -> Response:
        """Download your personal rows of one kind as a CSV file, in the order of their list."""
        return download(service, ctx, kind, cursor, request)

    @router.get(
        "/orgs/{org_id}/exports/{kind}",
        response_class=Response,
        responses={**CSV_FILE, **EXPORT_ERRORS},
        dependencies=[transaction, requires(ROWS_EXPORT)],
    )
    def get_org_export(kind: Kind, ctx: Organization, request: Request, cursor: Cursor = None) -> Response:
        """Download the organization's rows of one kind as a CSV file, in the order of their list."""
        return download(service, ctx, kind, cursor, request)

    @router.post(
        "/imports/{kind}/check",
        response_model=ImportCheck,
        responses=CHECK_ERRORS,
        dependencies=[requires(ROWS_IMPORT)],
    )
    def run_import_check(kind: Kind, body: ImportFile, ctx: Personal) -> ImportCheck:
        """Check a CSV file before importing it into your personal context: its rows and what is wrong in them. Writes
        nothing."""
        return ImportCheck.from_reading(service.check(ctx, kind, body.text))

    @router.post(
        "/orgs/{org_id}/imports/{kind}/check",
        response_model=ImportCheck,
        responses=CHECK_ERRORS,
        dependencies=[requires(ROWS_IMPORT)],
    )
    def run_org_import_check(kind: Kind, body: ImportFile, ctx: Organization) -> ImportCheck:
        """Check a CSV file before importing it into the organization: its rows and what is wrong in them. Writes
        nothing."""
        return ImportCheck.from_reading(service.check(ctx, kind, body.text))

    @router.post(
        "/imports/{kind}",
        response_model=ImportResult,
        status_code=201,
        responses={**IMPORT_ERRORS, **idempotency_responses()},
        dependencies=[transaction, write_limit, requires(ROWS_IMPORT)],
    )
    def create_import(kind: Kind, body: ImportFile, ctx: Personal, idempotent: Idempotent) -> ImportResult | Response:
        """Import a CSV file into your personal context: every row is created, or none. A refused row is named."""
        return idempotent.run(ctx, lambda: ImportResult(kind=kind, created=service.import_rows(ctx, kind, body.text)))

    @router.post(
        "/orgs/{org_id}/imports/{kind}",
        response_model=ImportResult,
        status_code=201,
        responses={**IMPORT_ERRORS, **idempotency_responses()},
        dependencies=[transaction, write_limit, requires(ROWS_IMPORT)],
    )
    def create_org_import(
        kind: Kind, body: ImportFile, ctx: Organization, idempotent: Idempotent
    ) -> ImportResult | Response:
        """Import a CSV file into the organization: every row is created, or none. A refused row is named."""
        return idempotent.run(ctx, lambda: ImportResult(kind=kind, created=service.import_rows(ctx, kind, body.text)))

    return router
