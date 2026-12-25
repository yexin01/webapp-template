"""File endpoints, in personal and organization contexts (FILE-01 to FILE-07), and the signed route of the local store
(``mock`` only)."""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the
# dependency aliases defined inside the router factories at definition time.

from datetime import datetime
from typing import Annotated, Any, Literal, Self
from uuid import UUID

import anyio.to_thread
from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field

from app.kernel.errors import ForbiddenError, InvalidRequestError, NotFoundError
from app.kernel.http import agent_resources  # pack:mcp
from app.kernel.http.auth import AuthDeps, requires
from app.kernel.http.idempotency import IdempotentCreate, IdempotentCreates, idempotency_responses
from app.kernel.http.own_threads import OwnThreads
from app.kernel.http.schemas import StrictInput, errors
from app.kernel.pagination import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    PageCursor,  # pack:mcp
    decode_cursor,
    encode_cursor,
)
from app.kernel.request_context import request_id_var
from app.kernel.tenancy import TenantContext
from app.modules.files.domain import (
    DOWNLOAD_TYPE,
    FILE_CREATE,
    FILE_DELETE,
    FILE_READ,
    File,
    FileCode,
    FilePart,  # pack:mcp
    FileStatus,
    SignedRequest,
    may_delete,
)
from app.modules.files.ports import ObjectMissingError, SignedAddresses
from app.modules.files.service import DEFAULT_TEXT_PARTS, MAX_TEXT_PARTS, FileService

# Where the local store's addresses point (``mock``): no session, the token in the query says what it allows.
LOCAL_STORE_PATH = "/file-store"

Limit = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]
TextLimit = Annotated[int, Query(ge=1, le=MAX_TEXT_PARTS)]
Cursor = Annotated[str | None, Query(max_length=200)]
PAGE_ERRORS = errors(400, 401, 403, 503)
TEXT_ERRORS = errors(400, 401, 403, 404, 503)
GET_ERRORS = errors(401, 403, 404, 503)
CREATE_ERRORS = errors(400, 401, 403, 409, 429, 503)
DELETE_ERRORS = errors(401, 403, 404, 429, 503)
# Completing talks to the store (503 when it cannot), and at most so many run at once (429).
COMPLETE_ERRORS = errors(401, 403, 404, 409, 429, 503)
DOWNLOAD_ERRORS = errors(401, 403, 404, 409, 429, 503)
NOT_A_MEMBER = errors(404)


class FileOut(BaseModel):
    id: UUID
    name: str
    media_type: str
    size_bytes: int
    status: FileStatus
    code: FileCode | None
    detected_type: str | None
    characters: int | None
    organization_scoped: bool
    created_at: datetime
    # Whether the caller may delete this file: an admin, or the member who uploaded it.
    can_delete: bool

    @classmethod
    def from_record(cls, ctx: TenantContext, record: File) -> Self:
        return cls(
            id=record.id,
            name=record.name,
            media_type=record.media_type,
            size_bytes=record.size_bytes,
            status=record.status,
            code=record.code,
            detected_type=record.detected_type,
            characters=record.characters,
            organization_scoped=record.org_id is not None,
            created_at=record.created_at,
            can_delete=may_delete(ctx, created_by=record.created_by),
        )


class FileCapabilities(BaseModel):
    create: bool
    delete: bool  # every file; a file of one's own says so itself (`can_delete`)


class FilePage(BaseModel):
    items: list[FileOut]
    next_cursor: str | None
    can: FileCapabilities
    available: bool = Field(
        description="Whether a file store is configured: without one, no file is uploaded or downloaded."
    )


class NewFile(StrictInput):
    name: str = Field(min_length=1, max_length=1_000, description="The file's name, at most 255 characters")
    media_type: str = Field(min_length=1, max_length=200, description="What the browser says the file is")
    size_bytes: int = Field(ge=1, description="Exactly how many bytes will be uploaded")


class UploadTarget(BaseModel):
    """The request the browser makes with the file's bytes, straight to the store."""

    method: Literal["PUT"]
    url: str
    headers: dict[str, str]
    expires_at: datetime


class CreatedFile(BaseModel):
    file: FileOut
    upload: UploadTarget


class DownloadLink(BaseModel):
    url: str
    expires_at: datetime


class FileTextPart(BaseModel):
    position: int
    label: str
    text: str


class FileTextPage(BaseModel):
    items: list[FileTextPart]
    next_cursor: str | None


def _position(cursor: str | None) -> int:
    if not cursor:
        return 0
    if len(cursor) > 10 or not cursor.isascii() or not cursor.isdigit():
        raise InvalidRequestError("The pagination cursor is invalid.")
    return int(cursor)


def _created(ctx: TenantContext, file: File, upload: SignedRequest) -> CreatedFile:
    return CreatedFile(
        file=FileOut.from_record(ctx, file),
        upload=UploadTarget(method="PUT", url=upload.url, headers=dict(upload.headers), expires_at=upload.expires_at),
    )


# pack:mcp:start
# The most pages of parts that a file's resource reads, and the characters past which it reads no further: more than a
# result holds.
_RESOURCE_PAGES = 4
_RESOURCE_CHARACTERS = 70_000


def build_resources(files: FileService) -> list[agent_resources.AgentResource]:
    """What an agent reads by its URI (AGT-09): a file's text, its labelled parts in order."""

    def entries(ctx: TenantContext, limit: int, after: PageCursor | None) -> list[agent_resources.ResourceEntry]:
        return [agent_resources.ResourceEntry(f.id, f.name, f.created_at) for f in files.list(ctx, limit, after)]

    def read(ctx: TenantContext, file_id: UUID) -> agent_resources.ResourceContent:
        file = files.get(ctx, file_id)
        if file.status is not FileStatus.READY:
            note = f"[This file has no text to read: its status is {file.status.value}.]"
            return agent_resources.ResourceContent(note)
        parts: list[FilePart] = []
        characters = after = 0
        for _ in range(_RESOURCE_PAGES):
            found, more_after = files.text(ctx, file_id, after, MAX_TEXT_PARTS)
            parts += found
            characters += sum(len(part.text) for part in found)
            if more_after is None or characters > _RESOURCE_CHARACTERS:
                break
            after = more_after
        text = "\n\n".join(f"{part.label}\n{part.text}" if part.label else part.text for part in parts)
        return agent_resources.ResourceContent(text, truncated=more_after is not None)

    return [
        agent_resources.AgentResource(
            kind="files",
            name="file",
            title="File",
            description="The text read from an uploaded file, part by part, from its start.",
            mime_type="text/plain",
            requirement=FILE_READ,
            entries=entries,
            read=read,
        )
    ]


# pack:mcp:end
def build_router(
    files: FileService,
    auth: AuthDeps,
    request_transaction: Any,
    write_limit: Any,
    idempotent_creates: IdempotentCreates,
) -> APIRouter:
    # Database-only (signing an address calls no one): each request is one request-scoped transaction.
    router = APIRouter(
        tags=["files"],
        dependencies=[Depends(auth.authenticate), Depends(request_transaction, scope="function"), write_limit],
    )
    Personal = Annotated[TenantContext, Depends(auth.personal)]
    Organization = Annotated[TenantContext, Depends(auth.organization)]
    Idempotent = Annotated[IdempotentCreate, Depends(idempotent_creates.dependency)]

    def page(ctx: TenantContext, limit: int, cursor: str | None) -> FilePage:
        records = files.list(ctx, limit, decode_cursor(cursor))
        last = records[-1] if len(records) == limit else None
        can = files.capabilities(ctx)
        return FilePage(
            items=[FileOut.from_record(ctx, record) for record in records],
            next_cursor=encode_cursor(last.created_at, last.id) if last else None,
            can=FileCapabilities(create=can.create, delete=can.delete),
            available=files.available,
        )

    def text_page(ctx: TenantContext, file_id: UUID, cursor: str | None, limit: int) -> FileTextPage:
        parts, after = files.text(ctx, file_id, _position(cursor), limit)
        return FileTextPage(
            items=[FileTextPart(position=p.position, label=p.label, text=p.text) for p in parts],
            next_cursor=None if after is None else str(after),
        )

    def create(ctx: TenantContext, body: NewFile, idempotent: IdempotentCreate) -> CreatedFile | Response:
        return idempotent.run(
            ctx, lambda: _created(ctx, *files.create(ctx, body.name, body.media_type, body.size_bytes))
        )

    def link(ctx: TenantContext, file_id: UUID) -> DownloadLink:
        signed = files.download(ctx, file_id)
        return DownloadLink(url=signed.url, expires_at=signed.expires_at)

    @router.get("/files", response_model=FilePage, responses=PAGE_ERRORS, dependencies=[requires(FILE_READ)])
    def list_files(ctx: Personal, limit: Limit = DEFAULT_PAGE_SIZE, cursor: Cursor = None) -> FilePage:
        """List the caller's personal files, newest first, one page at a time."""
        return page(ctx, limit, cursor)

    @router.post(
        "/files",
        response_model=CreatedFile,
        status_code=201,
        responses={**CREATE_ERRORS, **idempotency_responses()},
        dependencies=[requires(FILE_CREATE)],
    )
    def create_file(body: NewFile, ctx: Personal, idempotent: Idempotent) -> CreatedFile | Response:
        """Register a personal file and get the address to upload its bytes to; then complete it."""
        return create(ctx, body, idempotent)

    @router.get("/files/{file_id}", response_model=FileOut, responses=GET_ERRORS, dependencies=[requires(FILE_READ)])
    def get_file(file_id: UUID, ctx: Personal) -> FileOut:
        """One of the caller's personal files: its status says whether its text has been read."""
        return FileOut.from_record(ctx, files.get(ctx, file_id))

    @router.delete("/files/{file_id}", status_code=204, responses=DELETE_ERRORS, dependencies=[requires(FILE_DELETE)])
    def delete_file(file_id: UUID, ctx: Personal) -> Response:
        """Delete one of the caller's personal files, its text and its bytes."""
        files.delete(ctx, file_id, request_id_var.get())
        return Response(status_code=204)

    @router.get(
        "/files/{file_id}/text",
        response_model=FileTextPage,
        responses=TEXT_ERRORS,
        dependencies=[requires(FILE_READ)],
    )
    def get_file_text(
        file_id: UUID, ctx: Personal, cursor: Cursor = None, limit: TextLimit = DEFAULT_TEXT_PARTS
    ) -> FileTextPage:
        """The labelled parts of the text read from a personal file, one page at a time."""
        return text_page(ctx, file_id, cursor, limit)

    @router.post(
        "/files/{file_id}/download",
        response_model=DownloadLink,
        responses=DOWNLOAD_ERRORS,
        dependencies=[requires(FILE_READ)],
    )
    def start_file_download(file_id: UUID, ctx: Personal) -> DownloadLink:
        """An address that downloads a personal file and expires."""
        return link(ctx, file_id)

    @router.get(
        "/orgs/{org_id}/files",
        response_model=FilePage,
        responses={**PAGE_ERRORS, **NOT_A_MEMBER},
        dependencies=[requires(FILE_READ)],
    )
    def list_org_files(ctx: Organization, limit: Limit = DEFAULT_PAGE_SIZE, cursor: Cursor = None) -> FilePage:
        """List the organization's files, newest first, one page at a time."""
        return page(ctx, limit, cursor)

    @router.post(
        "/orgs/{org_id}/files",
        response_model=CreatedFile,
        status_code=201,
        responses={**CREATE_ERRORS, **idempotency_responses(), **NOT_A_MEMBER},
        dependencies=[requires(FILE_CREATE)],
    )
    def create_org_file(body: NewFile, ctx: Organization, idempotent: Idempotent) -> CreatedFile | Response:
        """Register a file of the organization and get the address to upload its bytes to; then complete it."""
        return create(ctx, body, idempotent)

    @router.get(
        "/orgs/{org_id}/files/{file_id}",
        response_model=FileOut,
        responses=GET_ERRORS,
        dependencies=[requires(FILE_READ)],
    )
    def get_org_file(file_id: UUID, ctx: Organization) -> FileOut:
        """One of the organization's files: its status says whether its text has been read."""
        return FileOut.from_record(ctx, files.get(ctx, file_id))

    @router.delete(
        "/orgs/{org_id}/files/{file_id}",
        status_code=204,
        responses=DELETE_ERRORS,
        dependencies=[requires(FILE_DELETE)],
    )
    def delete_org_file(file_id: UUID, ctx: Organization) -> Response:
        """Delete one of the organization's files (an admin, or the member who uploaded it: see `can_delete`)."""
        files.delete(ctx, file_id, request_id_var.get())
        return Response(status_code=204)

    @router.get(
        "/orgs/{org_id}/files/{file_id}/text",
        response_model=FileTextPage,
        responses=TEXT_ERRORS,
        dependencies=[requires(FILE_READ)],
    )
    def get_org_file_text(
        file_id: UUID, ctx: Organization, cursor: Cursor = None, limit: TextLimit = DEFAULT_TEXT_PARTS
    ) -> FileTextPage:
        """The labelled parts of the text read from an organization's file, one page at a time."""
        return text_page(ctx, file_id, cursor, limit)

    @router.post(
        "/orgs/{org_id}/files/{file_id}/download",
        response_model=DownloadLink,
        responses=DOWNLOAD_ERRORS,
        dependencies=[requires(FILE_READ)],
    )
    def start_org_file_download(file_id: UUID, ctx: Organization) -> DownloadLink:
        """An address that downloads an organization's file and expires."""
        return link(ctx, file_id)

    return router


def build_completion_router(files: FileService, auth: AuthDeps, threads: OwnThreads) -> APIRouter:
    # Completing waits for the store: no request transaction, and threads of their own. The service counts the write
    # there, since there is no transaction's admission for a burst to queue at before the counter.
    router = APIRouter(tags=["files"], dependencies=[Depends(auth.authenticate)])
    Personal = Annotated[TenantContext, Depends(auth.personal)]
    Organization = Annotated[TenantContext, Depends(auth.organization)]

    async def complete(ctx: TenantContext, file_id: UUID) -> FileOut:
        record = await threads.run(lambda: files.complete(ctx, file_id))
        return FileOut.from_record(ctx, record)

    @router.post(
        "/files/{file_id}/complete",
        response_model=FileOut,
        responses=COMPLETE_ERRORS,
        dependencies=[requires(FILE_CREATE)],
    )
    async def complete_file(file_id: UUID, ctx: Personal) -> FileOut:
        """Confirm that a personal file's bytes have been uploaded; its text is then read."""
        return await complete(ctx, file_id)

    @router.post(
        "/orgs/{org_id}/files/{file_id}/complete",
        response_model=FileOut,
        responses=COMPLETE_ERRORS,
        dependencies=[requires(FILE_CREATE)],
    )
    async def complete_org_file(file_id: UUID, ctx: Organization) -> FileOut:
        """Confirm that an organization file's bytes have been uploaded; its text is then read."""
        return await complete(ctx, file_id)

    return router


def build_local_router(addresses: SignedAddresses, *, largest: int) -> APIRouter:
    """The local store's signed route: what a presigned address of a real store does. Outside the contract."""
    router = APIRouter()

    @router.put(LOCAL_STORE_PATH, include_in_schema=False)
    async def receive_upload(request: Request, token: str = "") -> Response:
        """Take the bytes of an upload address: exactly the type and size it was signed for."""
        grant = addresses.granted("PUT", token)
        if grant is None:
            raise ForbiddenError("This upload address is not valid or has expired.")
        headers = request.headers
        if headers.get("content-type") != grant.media_type or headers.get("content-length") != str(grant.size):
            raise ForbiddenError("The upload has another type or size than this address was signed for.")
        data = await request.body()
        if len(data) != grant.size:
            raise ForbiddenError("The upload has another type or size than this address was signed for.")
        await anyio.to_thread.run_sync(lambda: addresses.write(grant.key, data, media_type=grant.media_type))
        return Response(status_code=200)

    @router.get(LOCAL_STORE_PATH, include_in_schema=False)
    def open_download(token: str = "") -> Response:
        """Give a file as a download, as the address was signed."""
        grant = addresses.granted("GET", token)
        if grant is None:
            raise ForbiddenError("This download address is not valid or has expired.")
        try:
            # Not today's FILES_MAX_BYTES: a file kept before it was lowered is still its owner's to take.
            data = addresses.read(grant.key, limit=largest)
        except ObjectMissingError:
            raise NotFoundError() from None
        return Response(data, media_type=DOWNLOAD_TYPE, headers={"Content-Disposition": grant.disposition})

    return router
