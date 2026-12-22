"""What the files module offers to the assistant: its list, and the text read from a file (FILE-09)."""

from __future__ import annotations

import unicodedata
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.kernel.http.schemas import StrictInput
from app.kernel.model_tools import ModelTool
from app.kernel.tenancy import TenantContext
from app.modules.files.domain import FILE_READ, FileCode, FilePart, FileStatus
from app.modules.files.service import MAX_TEXT_PARTS, FileService

# The most one result is as JSON, under what the assistant keeps of a result: a longer one would be cut there, and what
# was cut away could not be asked for. The next call goes on where this one stopped.
MAX_RESULT_CHARACTERS = 18_000
# How far back a cut goes so as not to part a character from the marks written after it.
_MARKS_AT_A_CUT = 32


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
    has_more: bool
    files: list[ListedFile]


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
    next_part: int | None  # None once the file has been read to its end
    next_character: int | None
    parts: list[ReadPart]  # last, so that whatever cuts a result leaves what says where to go on


def _size(value: BaseModel) -> int:
    return len(value.model_dump_json())


def _marked(text: str, at: int) -> bool:
    """Whether ``text[at]`` belongs to what stands before it: a mark, a joiner, or what a joiner joins."""
    return unicodedata.category(text[at]).startswith("M") or "\u200d" in (text[at], text[at - 1])


def _piece(found: FilePart, start: int, room: int) -> ReadPart | None:
    """What of ``found`` from ``start`` on takes at most ``room`` characters as JSON: all of it, else as much as does,
    ending before a character and its marks. None when not one character fits."""
    rest = found.text[start : start + room]  # as JSON it is no shorter than the text is

    def upto(end: int) -> ReadPart:
        return ReadPart(part=found.position, label=found.label, text=rest[:end])

    if _size(upto(len(rest))) <= room:
        return upto(len(rest))
    low, high = 0, len(rest) - 1
    while low < high:  # the longest beginning that fits
        middle = (low + high + 1) // 2
        low, high = (middle, high) if _size(upto(middle)) <= room else (low, middle - 1)
    end = low
    while end > max(low - _MARKS_AT_A_CUT, 0) and _marked(rest, end):
        end -= 1
    return upto(end) if end else None


def _read_from(read: ReadText) -> list[str]:
    """The file's name, when the result holds text of it: the assistant shows it with the answer."""
    return [read.name] if any(part.text.strip() for part in read.parts) else []


def build_model_tools(files: FileService) -> list[ModelTool]:
    def list_files(ctx: TenantContext, args: ListFiles) -> ListedFiles:
        found = files.list(ctx, args.limit + 1, None)
        result = ListedFiles(has_more=False, files=[])
        size = _size(result)
        for f in found[: args.limit]:
            entry = ListedFile(
                id=f.id,
                name=f.name,
                media_type=f.media_type,
                status=f.status,
                characters=f.characters,
                created_at=f.created_at,
            )
            size += _size(entry) + 1  # and the comma before it
            if size > MAX_RESULT_CHARACTERS:  # long names: fewer of them, and ``has_more`` says so
                break
            result.files.append(entry)
        result.has_more = len(found) > len(result.files)
        return result

    def read_file(ctx: TenantContext, args: ReadFile) -> ReadText:
        file = files.get(ctx, args.file_id)
        parts, more_after = files.text(ctx, args.file_id, args.part - 1, MAX_TEXT_PARTS)
        result = ReadText(
            name=file.name, status=file.status, code=file.code, next_part=None, next_character=None, parts=[]
        )
        # The two places where to go on are counted at their longest, and each part with the comma before it.
        room = MAX_RESULT_CHARACTERS - _size(result) - 20
        for found in parts:
            start = args.character if found.position == args.part else 0
            piece = _piece(found, start, room)
            if piece is None:
                result.next_part, result.next_character = found.position, start
                break
            result.parts.append(piece)
            room -= _size(piece) + 1
            if start + len(piece.text) < len(found.text):
                result.next_part, result.next_character = found.position, start + len(piece.text)
                break
        else:
            if more_after is not None:
                result.next_part, result.next_character = more_after + 1, 0
        return result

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
            documents=_read_from,
        ),
    ]
