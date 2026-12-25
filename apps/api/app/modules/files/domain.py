"""The rules of files (FILE-01 to FILE-09): what may be uploaded, where its bytes go, who may do what, and what an
extraction ends as. No frameworks."""

from __future__ import annotations

import re
import secrets
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType
from typing import ClassVar
from urllib.parse import quote
from uuid import UUID

from app.kernel.authorization import ALL_ROLES, Permission, is_allowed
from app.kernel.errors import InvalidRequestError
from app.kernel.events import DomainEvent
from app.kernel.notices import NoticeKind
from app.kernel.tenancy import ContextKind, Role, TenantContext
from app.kernel.text import one_line, shows_something, visible

FILE_READ = Permission("file:read", personal=True, org_roles=ALL_ROLES)
FILE_CREATE = Permission("file:create", personal=True, org_roles=ALL_ROLES)
# Every member holds it, and may use it on what they uploaded: an admin on every file (``may_delete``).
FILE_DELETE = Permission("file:delete", personal=True, org_roles=ALL_ROLES)

# A file that is read takes seconds, and its page says so; only one that cannot be read is told (NTF-02).
FILE_FAILED_NOTICE = NoticeKind("files.file_failed", "A file could not be read")

MAX_NAME_LENGTH = 255
DOWNLOAD_TYPE = "application/octet-stream"  # what every file is given back as, whatever it is (FILE-07)
# A user's uploads declared, not yet completed and with an address that still takes bytes, in one workspace: bytes
# that never come still take a row each, and the quota counts bytes only.
MAX_PENDING_UPLOADS = 50
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
EPUB = "application/epub+zip"
ODT = "application/vnd.oasis.opendocument.text"
ODS = "application/vnd.oasis.opendocument.spreadsheet"
ODP = "application/vnd.oasis.opendocument.presentation"
RTF = "application/rtf"
EMAIL = "message/rfc822"  # a .eml file, which has no magic bytes: the declared type says that it is one
# The label of a part that stands for no place in its file: a text, Markdown or HTML file, read as one, and what stands
# before a Word document's first heading. A long one is cut, and its later pieces are numbered ("Document (2)").
NO_PLACE_LABEL = "Document"
_NO_PLACE = re.compile(rf"{NO_PLACE_LABEL}(?: \([0-9]+\))?")
# What a browser may call a file that text can be read from. The type that decides how it is read comes from the
# bytes (FILE-06); this only refuses at once what no text can come out of, macro-enabled documents among them.
DECLARED_TYPES = frozenset(
    {
        "application/pdf",
        DOCX,
        PPTX,
        XLSX,
        EPUB,
        ODT,
        ODS,
        ODP,
        RTF,
        "text/rtf",  # what some systems call a .rtf file
        EMAIL,
        "text/plain",
        "text/markdown",
        "text/x-markdown",
        "text/csv",
        "application/vnd.ms-excel",  # what Windows calls a .csv file
        "text/tab-separated-values",
        "text/html",
        "application/json",
        "application/octet-stream",  # the browser does not know the type
        "image/png",  # pack:ocr
        "image/jpeg",  # pack:ocr
        "image/webp",  # pack:ocr
        "image/tiff",  # pack:ocr
    }
)
_MEDIA_TYPE = re.compile(r"[a-z0-9][a-z0-9!#$&^_.+-]{0,63}/[a-z0-9][a-z0-9!#$&^_.+-]{0,127}")
_PARAMETERS = re.compile(r"(\s*;\s*[\w-]+=\"?[\w.-]+\"?)*\s*")
# The bidirectional formatting characters: with them a name reads other than it is stored (as
# app.modules.projects.domain says of its names).
_BIDI_CONTROLS = frozenset("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


class FileStatus(StrEnum):
    PENDING = "pending"  # registered; its bytes have not been confirmed in the store
    PROCESSING = "processing"  # its bytes are under their final key; its text is being read
    READY = "ready"
    UNSUPPORTED = "unsupported"  # text can never be read from it
    FAILED = "failed"  # reading it went wrong


class FileCode(StrEnum):
    """Why a file is unsupported or failed."""

    NO_TEXT = "no_text"  # a scanned PDF, an empty document
    UNSUPPORTED_TYPE = "unsupported_type"
    ENCRYPTED = "encrypted"
    MACROS = "macros"
    DAMAGED = "damaged"
    TOO_LARGE = "too_large"  # past a bound on pages, entries, decompressed bytes, memory or characters
    TOO_SLOW = "too_slow"
    UNSAFE_XML = "unsafe_xml"  # a document type or entities
    OBJECT_MISSING = "object_missing"
    PROCESSING_FAILED = "processing_failed"
    SCAN_LIMIT = "scan_limit"  # pack:ocr


_UNSUPPORTED = frozenset(
    {
        FileCode.NO_TEXT,
        FileCode.UNSUPPORTED_TYPE,
        FileCode.ENCRYPTED,
        FileCode.MACROS,
        FileCode.SCAN_LIMIT,  # pack:ocr
    }
)
# Why a file cannot be read, in the words of the page (apps/web/src/features/files/describe.ts holds them, and a test
# holds the two together), so that a notice and the page it links to say the same.
REASONS: Mapping[FileCode, str] = MappingProxyType(
    {
        FileCode.NO_TEXT: "it holds no text (a scanned or empty document)",
        FileCode.UNSUPPORTED_TYPE: "this kind of file cannot be read",
        FileCode.ENCRYPTED: "it is encrypted or protected",
        FileCode.MACROS: "it holds macros",
        FileCode.DAMAGED: "it is damaged",
        FileCode.TOO_LARGE: "it is too large",
        FileCode.TOO_SLOW: "reading it took too long",
        FileCode.UNSAFE_XML: "its XML was refused as unsafe",
        FileCode.OBJECT_MISSING: "its bytes are no longer in the store",
        FileCode.PROCESSING_FAILED: "reading it failed",
        FileCode.SCAN_LIMIT: "the pages of today for reading scans are used up (upload it again tomorrow)",  # pack:ocr
    }
)
# A name is at most 255 characters and a notice's body 500: cut here, so that the reason is never what is cut.
_NAME_IN_NOTICE = 200


@dataclass(frozen=True, slots=True)
class File:
    """A file as the database holds it, without where its bytes are."""

    id: UUID
    org_id: UUID | None
    owner_user_id: UUID | None
    created_by: UUID | None  # None once the uploader's account is deleted
    name: str
    media_type: str
    size_bytes: int
    status: FileStatus
    code: FileCode | None
    detected_type: str | None
    characters: int | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class StoredFile:
    """A file and where its bytes are: the staging key while pending, the final key after."""

    file: File
    object_key: str
    upload_expires_at: datetime


@dataclass(frozen=True, slots=True)
class ObjectInfo:
    size: int
    etag: str
    media_type: str | None


@dataclass(frozen=True, slots=True)
class SignedRequest:
    """A request a browser makes to the store itself, until ``expires_at``."""

    method: str
    url: str
    headers: tuple[tuple[str, str], ...]  # what the request must carry besides what the browser adds
    expires_at: datetime


def names_no_place(label: str) -> bool:
    """Whether a part's ``label`` names no place in its file, so that whoever shows places has none to show for it."""
    return _NO_PLACE.fullmatch(label) is not None


@dataclass(frozen=True, slots=True)
class FilePart:
    position: int  # from 1, in the order of the document
    label: str  # "Page 3", "Sheet Budget"
    text: str


@dataclass(frozen=True, slots=True)
class FileText:
    """What was read from a ready file, for the worker of another module (``api.py``)."""

    file_id: UUID
    org_id: UUID | None
    owner_user_id: UUID | None
    name: str
    sha256: str  # of the bytes, in hexadecimal
    parts: tuple[FilePart, ...]


@dataclass(frozen=True, slots=True)
class Capabilities:
    """What the caller may do with files in one context: ``delete`` says every file there may be deleted; a member
    may still delete their own (each file says so)."""

    create: bool
    delete: bool


@dataclass(frozen=True, slots=True)
class Extraction:
    """What reading a file's bytes ends as: labelled parts of text, or a reason there are none."""

    status: FileStatus
    code: FileCode | None
    detected_type: str | None
    parts: tuple[tuple[str, str], ...] = ()  # (label, text)
    pages: int = 0  # of a PDF without text, so that a scan can be read page by page  # pack:ocr

    @property
    def characters(self) -> int:
        return sum(len(text) for _, text in self.parts)


def why_unreadable(name: str, code: FileCode | None) -> str:
    """The body of the notice of a file that cannot be read: its name, on one line, and the reason."""
    reason = (code and REASONS.get(code)) or REASONS[FileCode.PROCESSING_FAILED]
    return f"{one_line(name, _NAME_IN_NOTICE)}: {reason}."


def unreadable(code: FileCode, detected_type: str | None) -> Extraction:
    status = FileStatus.UNSUPPORTED if code in _UNSUPPORTED else FileStatus.FAILED
    return Extraction(status, code, detected_type)


def clean_name(name: str) -> str:
    """The name to store, without surrounding whitespace. ``InvalidRequestError`` (400) refuses one that is empty,
    longer than 255 characters, a path, or holds a control character, a bidirectional formatting character, a lone
    surrogate, or anything else that ``app.kernel.text.visible`` would take out: a name a person types is refused, not
    cleaned. So is one of which nothing can be seen (a combining mark alone, the blank braille pattern): its row in a
    list would have nothing to read or to click. The message never quotes the name (FILE-09)."""
    clean = name.strip()
    if not clean or clean in (".", ".."):
        raise InvalidRequestError("A file needs a name.")
    if len(clean) > MAX_NAME_LENGTH:
        raise InvalidRequestError(f"A file name is at most {MAX_NAME_LENGTH} characters.")
    if "/" in clean or "\\" in clean:
        raise InvalidRequestError("A file name is not a path: it has no / or \\.")
    if any(unicodedata.category(c) in ("Cc", "Cs") or c in _BIDI_CONTROLS for c in clean):
        raise InvalidRequestError("A file name has no control or bidirectional formatting characters.")
    if visible(clean) != clean:
        raise InvalidRequestError("A file name has no invisible characters or line separators.")
    if not shows_something(clean):
        raise InvalidRequestError("A file needs a name that can be seen.")
    return clean


def declared_media_type(value: str) -> str:
    """The declared media type, without parameters, in lower case; ``InvalidRequestError`` for a type text cannot be
    read from. It is signed into the upload address, so it holds nothing a header could be split with."""
    essence, _, parameters = value.partition(";")
    essence = essence.strip().lower()
    if not _MEDIA_TYPE.fullmatch(essence) or (parameters and not _PARAMETERS.fullmatch(";" + parameters)):
        raise InvalidRequestError("The media type is not one a file can be declared as.")
    if essence not in DECLARED_TYPES:
        raise InvalidRequestError(
            "Text can be read from PDF, Word, PowerPoint, Excel, OpenDocument, EPUB, RTF, email, HTML, text, CSV and "
            "JSON files."
            " Scans as pictures (PNG, JPEG, WebP, TIFF) are accepted too."  # pack:ocr
        )
    return essence


def declared_size(size: int, maximum: int) -> int:
    if size < 1:
        raise InvalidRequestError("The file is empty.")
    if size > maximum:
        raise InvalidRequestError(f"A file is at most {maximum:,} bytes.")
    return size


def owner_segment(org_id: UUID | None, owner_user_id: UUID | None) -> str:
    """``org/<id>`` or ``user/<id>``: the part of every object key that names its owner (FILE-04)."""
    if (org_id is None) == (owner_user_id is None):
        raise ValueError("a file belongs to exactly one user or organization")
    return f"org/{org_id}" if org_id is not None else f"user/{owner_user_id}"


def staging_key(org_id: UUID | None, owner_user_id: UUID | None, file_id: UUID) -> str:
    """Where the signed upload address writes: never where the file is read from."""
    return f"staging/{owner_segment(org_id, owner_user_id)}/{file_id}"


def final_key(org_id: UUID | None, owner_user_id: UUID | None, file_id: UUID) -> str:
    """Where a completion copies the checked object: a new key each time, so that no other completion of the same file
    can overwrite what one of them recorded."""
    return f"files/{owner_segment(org_id, owner_user_id)}/{file_id}/{secrets.token_hex(16)}"


def safe_disposition(name: str) -> str:
    """``Content-Disposition`` of a download (FILE-07): always an attachment. The plain ``filename`` holds only ASCII
    that cannot end its quotes or start another parameter; ``filename*`` (RFC 6266) carries the name, encoded."""
    plain = re.sub(r"[^A-Za-z0-9._ -]", "_", name)
    return f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(name, safe='')}"


def may_delete_any(ctx: TenantContext) -> bool:
    return is_allowed(ctx, FILE_DELETE) and (ctx.kind is ContextKind.PERSONAL or ctx.role is Role.ADMIN)


def may_delete(ctx: TenantContext, *, created_by: UUID | None) -> bool:
    """An admin, or the member who uploaded the file (FILE-04). The route's declaration is evaluated here."""
    return is_allowed(ctx, FILE_DELETE) and (may_delete_any(ctx) or created_by == ctx.user_id)


# The payloads hold identifiers only. ``user_id`` is the file's uploader (the owner of a personal file), and is None
# once that account is deleted. A file that goes with its user or organization (a database cascade) records nothing:
# what refers to a file in another module's tables refers to it by a foreign key that cascades too.
@dataclass(frozen=True, slots=True, kw_only=True)
class FileUploaded(DomainEvent):
    """The bytes are under their final key: the text is read after the response."""

    event_type: ClassVar[str] = "files.uploaded"
    file_id: UUID
    user_id: UUID | None
    org_id: UUID | None


@dataclass(frozen=True, slots=True, kw_only=True)
class FileReady(DomainEvent):
    """The file's text is stored (``FileService.read_text``)."""

    event_type: ClassVar[str] = "files.file_ready"
    file_id: UUID
    user_id: UUID | None
    org_id: UUID | None


@dataclass(frozen=True, slots=True, kw_only=True)
class FileFailed(DomainEvent):
    """The file ends as unsupported or failed: nothing will read it (``FileCode`` says why)."""

    event_type: ClassVar[str] = "files.file_failed"
    file_id: UUID
    user_id: UUID | None
    org_id: UUID | None
    code: FileCode


@dataclass(frozen=True, slots=True, kw_only=True)
class FileDeleted(DomainEvent):
    """A request deleted the file: its parts are gone, and its object is queued for deletion."""

    event_type: ClassVar[str] = "files.file_deleted"
    file_id: UUID
    user_id: UUID | None
    org_id: UUID | None
