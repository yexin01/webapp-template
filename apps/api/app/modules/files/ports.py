"""What the files service needs from adapters: the object store, the database and the text extraction."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.kernel.pagination import PageCursor
from app.kernel.search_sources import Found  # pack:app-search
from app.kernel.tenancy import TenantContext
from app.modules.files.domain import (
    Extraction,
    File,
    FileCode,
    FilePart,
    FileStatus,
    FileText,
    ObjectInfo,
    SignedRequest,
    StoredFile,
)


class ObjectMissingError(Exception):
    """The store holds no object under the key."""


class ObjectChangedError(Exception):
    """The source of a copy is no longer the object whose ETag the caller saw."""


class ObjectTooLargeError(Exception):
    """The object is larger than what the caller reads."""


class ExtractionError(Exception):
    """The file's text could not be read this time: the outbox tries again."""


class ExtractionPostponedError(ExtractionError):
    """Nothing of the file was the reason: the process that reads it could not be started, or was stopped. The outbox
    tries again, with a warning rather than an error."""


class FileStore(Protocol):
    """An object store. Every method may raise ``DependencyUnavailableError`` (the store cannot be reached or did not
    answer in time) or ``ProviderRejectedError`` (it refuses the keys or the request); neither names a key, an
    address or content (FILE-09)."""

    def upload_url(self, key: str, *, media_type: str, size: int, expires_in: int) -> SignedRequest:
        """An address that takes exactly ``size`` bytes of ``media_type`` under ``key`` until it expires."""
        ...

    def download_url(self, key: str, *, disposition: str, expires_in: int) -> SignedRequest:
        """An address that answers the object as a download, ``application/octet-stream``, until it expires."""
        ...

    def served_disposition(self, address: SignedRequest) -> str | None:
        """The ``Content-Disposition`` a download address is answered with, followed as a browser follows it."""
        ...

    def stat(self, key: str) -> ObjectInfo | None: ...

    def copy(self, source: str, target: str, *, etag: str, media_type: str) -> None:
        """Copy the object under ``source`` to ``target`` only while its ETag is ``etag``; ``ObjectChangedError``
        when it is not, ``ObjectMissingError`` when it is gone. The copy's headers of its own are ``media_type`` and
        ``Content-Disposition: attachment``, and nothing of the upload's: an upload's address signs no more than the
        type and the size, and a store keeps whatever else was sent."""
        ...

    def read(self, key: str, *, limit: int) -> bytes:
        """The object's bytes; ``ObjectTooLargeError`` past ``limit``, ``ObjectMissingError`` when it is gone."""
        ...

    def write(self, key: str, data: bytes, *, media_type: str) -> None:
        """Write a small object from the server: the integration check's."""
        ...

    def delete(self, key: str) -> None:
        """Delete the object; one that is already gone is deleted."""
        ...


@dataclass(frozen=True, slots=True)
class Grant:
    """What an address that the local store signed allows."""

    key: str
    media_type: str = ""  # of an upload: what the request must declare
    size: int = 0  # of an upload: exactly how many bytes it takes
    disposition: str = ""  # of a download


class SignedAddresses(Protocol):
    """The local store's side of its signed route (``mock`` only): a real store answers its own addresses."""

    def granted(self, method: str, token: str) -> Grant | None:
        """What ``token`` allows for ``method``; None when it was not signed here for it, or has expired."""
        ...

    def write(self, key: str, data: bytes, *, media_type: str) -> None: ...

    def read(self, key: str, *, limit: int) -> bytes: ...


class FileRepository(Protocol):
    # -- A request, in its tenant (app_api) --------------------------------------------------------------------------

    def list(self, ctx: TenantContext, limit: int, after: PageCursor | None) -> list[File]: ...

    def search_titles(self, ctx: TenantContext, query: str, limit: int) -> tuple[Found, ...]: ...  # pack:app-search

    def get(self, ctx: TenantContext, file_id: UUID) -> File | None: ...

    def stored(self, ctx: TenantContext, file_id: UUID) -> StoredFile | None: ...

    def lock_quota(self, ctx: TenantContext) -> None:
        """Until the transaction ends, no other create of the same owner reads or adds to their total."""
        ...

    def pending_uploads(self, ctx: TenantContext, now: datetime) -> int:
        """The caller's own uploads that are declared and not completed, whose address still takes bytes at ``now``."""
        ...

    def used_bytes(self, ctx: TenantContext) -> int:
        """What the owner's files declare, in every status."""
        ...

    def insert(
        self,
        ctx: TenantContext,
        file_id: UUID,
        *,
        name: str,
        media_type: str,
        size_bytes: int,
        object_key: str,
        upload_expires_at: datetime,
    ) -> File: ...

    def complete(self, ctx: TenantContext, file_id: UUID, object_key: str) -> File | None:
        """Move a pending file to processing under ``object_key``; None when it is not pending (or gone)."""
        ...

    def delete(self, ctx: TenantContext, file_id: UUID) -> bool: ...

    def parts(self, ctx: TenantContext, file_id: UUID, after: int, limit: int) -> builtins.list[FilePart]: ...

    def queue_deletion(
        self, file_id: UUID, object_key: str, *, not_before: datetime | None = None, delay_seconds: int = 0
    ) -> UUID:
        """Queue an object for deletion ``delay_seconds`` after ``not_before``, or after now if that is later."""
        ...

    def cancel_deletion(self, entry_id: UUID) -> bool: ...

    # -- System work (app_worker) ------------------------------------------------------------------------------------

    def load(self, file_id: UUID) -> StoredFile | None: ...

    def begin_processing(self, file_id: UUID) -> bool:
        """Note that an extraction starts; False when the file is not being processed (or gone)."""
        ...

    # pack:ocr:start
    def has_owner(self, file_id: UUID) -> bool:
        """Whether the file is there and its owner, a person or an organization, is not marked deleted (identity)."""
        ...

    # pack:ocr:end

    def finish(
        self,
        file_id: UUID,
        *,
        status: FileStatus,
        code: FileCode | None,
        detected_type: str | None,
        characters: int | None,
        sha256: bytes | None,
    ) -> bool:
        """End processing; False when the file is not being processed (or gone)."""
        ...

    def add_parts(self, file_id: UUID, parts: Sequence[tuple[str, str]]) -> None:
        """The (label, text) parts of the file, numbered from 1."""
        ...

    def ready_text(self, file_id: UUID) -> FileText | None: ...

    def due_deletions(self, limit: int, file_id: UUID | None = None) -> builtins.list[tuple[UUID, str]]: ...

    def forget_deletion(self, entry_id: UUID) -> None: ...

    def postpone_deletion(self, entry_id: UUID, seconds: int) -> None: ...

    def delete_unfinished_uploads(self, older_than_seconds: int, limit: int) -> int: ...

    def fail_stalled(self, older_than_seconds: int, limit: int) -> builtins.list[File]:
        """Fail files whose processing has not moved for ``older_than_seconds``, and return them."""
        ...


class Extractor(Protocol):
    def extract(self, data: bytes, declared_type: str) -> Extraction:
        """The text of ``data``, or why there is none. Raises ``ExtractionError`` when the extraction could not run."""
        ...

    # pack:ocr:start
    def from_scan(self, pages: Sequence[str], *, of_pages: int, detected_type: str) -> Extraction:
        """The pages a recognizer read from a scan of ``of_pages`` pages, as parts within the same bounds."""
        ...

    # pack:ocr:end
