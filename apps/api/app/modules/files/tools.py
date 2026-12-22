"""What the files module offers to the assistant: its list, and the text read from a file (FILE-09)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.kernel.http.schemas import StrictInput
from app.kernel.model_tools import ModelTool
from app.kernel.tenancy import TenantContext
from app.modules.files.domain import FILE_READ, FileCode, FileStatus
from app.modules.files.service import MAX_TEXT_PARTS, FileService

# The most text one call hands the model; the next call goes on where this one stopped.
MAX_TOOL_CHARACTERS = 20_000


class ListFiles(StrictInput):
    limit: int = Field(default=20, ge=1, le=50, description="How many files to return, newest first.")


class ListedFile(BaseModel):
    id: UUID
    name: str
    media_type: str
    status: FileStatus
    characters: int | None
    created_at: datetime


class ListedFiles(BaseModel):
    files: list[ListedFile]
    has_more: bool


class ReadFile(StrictInput):
    file_id: UUID = Field(description="A file's id, from list_files.")
    part: int = Field(default=1, ge=1, description="The part to start at: next_part of the previous answer.")
    character: int = Field(default=0, ge=0, description="Where in that part to start: next_character.")


class ReadPart(BaseModel):
    part: int
    label: str
    text: str


class ReadText(BaseModel):
    name: str
    status: FileStatus
    code: FileCode | None  # why there is no text
    parts: list[ReadPart]
    next_part: int | None  # None once the file has been read to its end
    next_character: int | None


def build_model_tools(files: FileService) -> list[ModelTool]:
    def list_files(ctx: TenantContext, args: ListFiles) -> ListedFiles:
        found = files.list(ctx, args.limit + 1, None)
        listed = [
            ListedFile(
                id=f.id,
                name=f.name,
                media_type=f.media_type,
                status=f.status,
                characters=f.characters,
                created_at=f.created_at,
            )
            for f in found[: args.limit]
        ]
        return ListedFiles(files=listed, has_more=len(found) > args.limit)

    def read_file(ctx: TenantContext, args: ReadFile) -> ReadText:
        file = files.get(ctx, args.file_id)
        parts, more_after = files.text(ctx, args.file_id, args.part - 1, MAX_TEXT_PARTS)
        read: list[ReadPart] = []
        next_part, next_character = None, None
        room = MAX_TOOL_CHARACTERS
        for found in parts:
            start = args.character if found.position == args.part else 0
            if room == 0:
                next_part, next_character = found.position, 0
                break
            text = found.text[start : start + room]
            room -= len(text)
            read.append(ReadPart(part=found.position, label=found.label, text=text))
            if start + len(text) < len(found.text):
                next_part, next_character = found.position, start + len(text)
                break
        else:
            if more_after is not None:
                next_part, next_character = more_after + 1, 0
        return ReadText(
            name=file.name,
            status=file.status,
            code=file.code,
            parts=read,
            next_part=next_part,
            next_character=next_character,
        )

    return [
        ModelTool(
            name="list_files",
            label="List the files",
            description="The files of the current workspace, newest first, with their names and whether their text "
            "has been read.",
            input=ListFiles,
            requirement=FILE_READ,
            run=list_files,
            untrusted=True,  # a name is whatever its uploader chose
        ),
        ModelTool(
            name="read_file",
            label="Read a file",
            description="The text of one file, as labelled parts (pages, sheets, slides, sections), a portion at a "
            "time. Use list_files for the id.",
            input=ReadFile,
            requirement=FILE_READ,
            run=read_file,
            untrusted=True,  # whoever wrote the file wrote what it says
        ),
    ]
