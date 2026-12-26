"""File use cases (FILE-01 to FILE-09): the three steps of an upload, reading what was extracted, deletion, and the
clean-up that leaves nothing behind.

An upload goes ``create`` (checks, a pending row, a signed address), the browser's own ``PUT`` to the store, and
``complete``: the object is compared with what was declared, **that very object** is copied to a key no signed
address writes, and only then does the row point at it (FILE-03). ``extract``, an outbox handler, reads the copy.
"""

from __future__ import annotations

import builtins
import contextlib
import hashlib
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import timedelta
from uuid import UUID, uuid4

from app.kernel.application.rate_limit import RateLimiter, hit_write_limit
from app.kernel.application.tenant_writes import require_member
from app.kernel.authorization import authorize, is_allowed
from app.kernel.errors import (
    ConflictError,
    DependencyUnavailableError,
    ForbiddenError,
    InvalidRequestError,  # pack:ocr
    NotConfiguredError,
    NotFoundError,
    ProviderRejectedError,
    RateLimitedError,  # pack:ocr
)
from app.kernel.events import Delivered, PutOffError, RetryLaterError
from app.kernel.first_steps import FirstStep  # pack:first-steps
from app.kernel.jobs import TIME_BUDGET_SECONDS
from app.kernel.notices import Notice, Notifier
from app.kernel.pagination import PageCursor, bounded_limit
from app.kernel.ports import AuditEntry, Clock, Transactions, Tx
from app.kernel.search_sources import Found, SearchSource  # pack:app-search
from app.kernel.tenancy import ContextKind, TenantContext
from app.modules.files.domain import (
    DOWNLOAD_TYPE,
    FILE_CREATE,
    FILE_DELETE,
    FILE_FAILED_NOTICE,
    FILE_READ,
    MAX_PENDING_UPLOADS,
    Capabilities,
    Extraction,
    File,
    FileCode,
    FileDeleted,
    FileFailed,
    FilePart,
    FileReady,
    FileStatus,
    FileText,
    FileUploaded,
    SignedRequest,
    StoredFile,
    clean_name,
    declared_media_type,
    declared_size,
    final_key,
    may_delete,
    may_delete_any,
    safe_disposition,
    staging_key,
    unreadable,
    why_unreadable,
)
from app.modules.files.ports import (
    ExtractionPostponedError,
    Extractor,
    FileRepository,
    FileStore,
    ObjectChangedError,
    ObjectMissingError,
    ObjectTooLargeError,
)
from app.modules.ocr.api import (  # pack:ocr
    PDF_TYPE,  # pack:ocr
    PICTURE_TYPES,  # pack:ocr
    DocumentTooLargeError,  # pack:ocr
    OcrService,  # pack:ocr
    ScanLimitError,  # pack:ocr
    UnansweredError,  # pack:ocr
    UnreadableDocumentError,  # pack:ocr
    picture_pages,  # pack:ocr
)  # pack:ocr
from app.modules.ocr.api import media_type as sniffed_type  # pack:ocr

logger = logging.getLogger(__name__)

DEFAULT_TEXT_PARTS = 20
MAX_TEXT_PARTS = 50
# A page of text also ends once it holds this many characters (a part has at most 100,000), so that no response
# nears the platform's 4.5 MB limit.
MAX_TEXT_PAGE_CHARACTERS = 500_000

_ABANDONED_AFTER = 24 * 60 * 60  # an upload not completed by then never will be: its address expired long ago
_STALLED_AFTER = 2 * 24 * 60 * 60  # since the last attempt: the outbox never waits that long, even drained daily
# Past any completion: a queued key is deleted only after the request that may still write it has ended.
_INTENT_DELAY = 60 * 60
_RETRY_DELETION_AFTER = 60 * 60
_DELETIONS_PER_BATCH = 100
_SWEEP_BATCH = 500
# What reading one upload also clears of the queue of deletions, and the time it gives to it.
_CLEARED_PER_UPLOAD = 10
_CLEARING_SECONDS = 5.0
_WHILE_OFF = timedelta(hours=1)  # when an upload is looked at again while FILES_MODE=disabled
_NO_ROOM = timedelta(seconds=30)  # when a scan is read again after the recognizer had no place for it  # pack:ocr
_MINUTE, _DAY = 60, 24 * 60 * 60

_NOT_ARRIVED = "The file's bytes have not arrived. Upload them to the address you were given, then complete."
_ADDRESS_EXPIRED = "The upload address expired before the bytes arrived. Delete this file and upload it again."
_MISMATCH = "What arrived is not the declared file: its size or type differs. Upload it again."
_CHANGED = "The file changed while it was being completed. Complete it again."


@dataclass(frozen=True, slots=True)
class FileLimits:
    max_bytes: int
    max_total_bytes_per_owner: int
    uploads_per_user_per_minute: int
    uploads_per_user_per_day: int
    writes_per_user_per_minute: int
    url_ttl_seconds: int
    outbox_max_attempts: int


class FileService:
    def __init__(
        self,
        tx: Transactions[FileRepository],
        store: FileStore,
        extractor: Extractor,
        rate_limiter: RateLimiter,
        clock: Clock,
        limits: FileLimits,
        notifier: Notifier,
        *,
        available: bool = True,
        ocr: OcrService | None = None,  # pack:ocr
    ) -> None:
        self._ocr = ocr  # pack:ocr
        self._available = available
        self._tx = tx
        self._store = store
        self._extractor = extractor
        self._rate_limiter = rate_limiter
        self._clock = clock
        self._limits = limits
        self._notifier = notifier

    @property
    def available(self) -> bool:
        """Whether a store is configured. Without one (``FILES_MODE=disabled``) no byte is uploaded or downloaded."""
        return self._available

    # -- Reading -------------------------------------------------------------------------------------------------

    def list(self, ctx: TenantContext, limit: int, after: PageCursor | None) -> list[File]:
        authorize(ctx, FILE_READ)
        with self._tx.as_tenant(ctx) as t:
            return t.repo.list(ctx, bounded_limit(limit), after)

    # pack:app-search:start
    def search_titles(self, ctx: TenantContext, query: str, limit: int) -> tuple[Found, ...]:
        """The files the list shows whose name holds every word of ``query``, the best first (FIND-02, FIND-04)."""
        authorize(ctx, FILE_READ)
        with self._tx.as_tenant(ctx) as t:
            return t.repo.search_titles(ctx, query, bounded_limit(limit))

    def search_source(self) -> SearchSource:
        """How the search finds files (FIND-01). No page opens one file by its address: a hit opens the list."""
        return SearchSource("files", "Files", FILE_READ, self.search_titles, "/files")

    # pack:app-search:end
    # pack:first-steps:start
    def first_step(self) -> FirstStep:
        """A first file (STEP-01): done while ``list`` reads one in the caller's context, from the moment its upload
        is declared (STEP-02)."""
        return FirstStep(
            key="files.upload",
            title="Upload a file",
            description="Add your first file on the files page.",
            path="/files",
            permission=FILE_CREATE,
            done=lambda ctx: bool(self.list(ctx, 1, None)),
        )

    # pack:first-steps:end
    def get(self, ctx: TenantContext, file_id: UUID) -> File:
        """The file, with the caller's rights: ``NotFoundError`` for one of another user or organization."""
        authorize(ctx, FILE_READ)
        return self._stored(ctx, file_id).file

    def text(
        self, ctx: TenantContext, file_id: UUID, after: int, limit: int
    ) -> tuple[builtins.list[FilePart], int | None]:
        """A page of the file's labelled parts after position ``after``, and the position to continue after, if more
        follow. A file that is not ready has none."""
        authorize(ctx, FILE_READ)
        limit = max(1, min(limit, MAX_TEXT_PARTS))
        with self._tx.as_tenant(ctx) as t:
            if t.repo.get(ctx, file_id) is None:
                raise NotFoundError()
            rows = t.repo.parts(ctx, file_id, after, limit + 1)
        page: list[FilePart] = []
        characters = 0
        for part in rows[:limit]:
            if page and characters + len(part.text) > MAX_TEXT_PAGE_CHARACTERS:
                break
            page.append(part)
            characters += len(part.text)
        return page, page[-1].position if len(page) < len(rows) else None

    def read_text(self, file_id: UUID) -> FileText | None:
        """For another module's worker, which has no caller: the parts of a ready file, in order, with its owner,
        name and hash; None when the file is gone or not ready. The caller decides whose file it may use: it compares
        the owner here with its own record, never with an event's payload alone."""
        with self._tx.as_system() as t:
            return t.repo.ready_text(file_id)

    def will_never_be_read(self, file_id: UUID) -> bool:
        """For another module's worker: whether the file ended as unsupported or failed. False for one that is still
        being read, is ready or is gone."""
        with self._tx.as_system() as t:
            stored = t.repo.load(file_id)
        return stored is not None and stored.file.status in (FileStatus.UNSUPPORTED, FileStatus.FAILED)

    def capabilities(self, ctx: TenantContext) -> Capabilities:
        """The UI shows actions from this and from each file's own flag, never from a role."""
        return Capabilities(create=is_allowed(ctx, FILE_CREATE), delete=may_delete_any(ctx))

    def download(self, ctx: TenantContext, file_id: UUID) -> SignedRequest:
        """An address that downloads the file and expires (FILE-07)."""
        authorize(ctx, FILE_READ)
        stored = self._stored(ctx, file_id)
        if stored.file.status is FileStatus.PENDING:
            raise ConflictError("This file's upload has not been completed.")
        return self._store.download_url(
            stored.object_key,
            disposition=safe_disposition(stored.file.name),
            expires_in=self._limits.url_ttl_seconds,
        )

    # -- Uploading -----------------------------------------------------------------------------------------------

    def create(self, ctx: TenantContext, name: str, media_type: str, size_bytes: int) -> tuple[File, SignedRequest]:
        """Register an upload: the checks of the declared name, type and size, the uploader's rate limit, their
        uploads under way and the owner's quota (FILE-05), and the address that takes exactly the declared bytes
        (FILE-02)."""
        authorize(ctx, FILE_CREATE)
        name = clean_name(name)
        media_type = declared_media_type(media_type)
        size = declared_size(size_bytes, self._limits.max_bytes)
        self._rate_limiter.hit(f"files:uploads:{ctx.user_id}", self._limits.uploads_per_user_per_minute, _MINUTE)
        self._rate_limiter.hit(f"files:uploads-day:{ctx.user_id}", self._limits.uploads_per_user_per_day, _DAY)
        file_id = uuid4()
        org_id = ctx.org_id
        key = staging_key(org_id, None if org_id else ctx.user_id, file_id)
        upload = self._store.upload_url(key, media_type=media_type, size=size, expires_in=self._limits.url_ttl_seconds)
        with self._tx.as_tenant(ctx) as t:
            require_member(t, ctx, FILE_CREATE)
            t.repo.lock_quota(ctx)  # two creates at once cannot both take the last of it
            if t.repo.pending_uploads(ctx, self._clock.now()) >= MAX_PENDING_UPLOADS:
                raise ConflictError(
                    f"You have {MAX_PENDING_UPLOADS} uploads under way, the most at once. Finish or delete one first."
                )
            if t.repo.used_bytes(ctx) + size > self._limits.max_total_bytes_per_owner:
                raise ConflictError(
                    f"Not enough space: files are limited to {self._limits.max_total_bytes_per_owner:,} bytes in "
                    "total. Delete some first."
                )
            file = t.repo.insert(
                ctx,
                file_id,
                name=name,
                media_type=media_type,
                size_bytes=size,
                object_key=key,
                upload_expires_at=upload.expires_at,
            )
        return file, upload

    def complete(self, ctx: TenantContext, file_id: UUID) -> File:
        """Check what arrived and keep exactly that (FILE-03). Completing a completed file changes nothing.

        Talks to the store, so the caller holds no transaction. The key the copy goes to is queued for deletion
        first and taken off the queue in the transaction that points the file at it, so that a crash between the two
        leaves no object behind."""
        authorize(ctx, FILE_CREATE)
        # One of the user's writes, in the window that every other one counts in (SEC-09): it asks the store.
        hit_write_limit(self._rate_limiter, ctx.external_user_id, self._limits.writes_per_user_per_minute)
        stored = self._stored(ctx, file_id)
        if stored.file.status is not FileStatus.PENDING:
            return stored.file
        staging = stored.object_key
        info = self._store.stat(staging)
        if info is None:
            if (done := self._completed_meanwhile(ctx, file_id)) is not None:
                return done
            expired = stored.upload_expires_at <= self._clock.now()
            raise ConflictError(_ADDRESS_EXPIRED if expired else _NOT_ARRIVED)
        arrived = (info.media_type or "").partition(";")[0].strip().lower()
        if info.size != stored.file.size_bytes or arrived != stored.file.media_type:
            self._discard(staging)
            raise ConflictError(_MISMATCH)

        org_id = stored.file.org_id
        final = final_key(org_id, stored.file.owner_user_id, file_id)
        with self._tx.as_tenant(ctx) as t:
            intent = t.repo.queue_deletion(file_id, final, delay_seconds=_INTENT_DELAY)
        try:
            # Kept under the type it is given back as: what it is, is in the row.
            self._store.copy(staging, final, etag=info.etag, media_type=DOWNLOAD_TYPE)
        except (ObjectChangedError, ObjectMissingError):
            # Replaced since the check (nothing was copied), or another completion has taken it.
            if (done := self._completed_meanwhile(ctx, file_id)) is not None:
                return done
            raise ConflictError(_CHANGED) from None

        with self._tx.as_tenant(ctx) as t:
            require_member(t, ctx, FILE_CREATE)  # removed meanwhile: the queued key stays, and the copy goes
            if not t.repo.cancel_deletion(intent):
                raise ConflictError(_CHANGED)  # the copy took so long that the sweep has had its key
            file = t.repo.complete(ctx, file_id, final)
            if file is None:
                t.repo.queue_deletion(file_id, final)  # another completion, or a deletion, came first
            else:
                t.record(FileUploaded(file_id=file_id, user_id=file.created_by, org_id=file.org_id))
                # Once more after the address has expired: it still writes here until then.
                t.repo.queue_deletion(
                    file_id, staging, not_before=stored.upload_expires_at, delay_seconds=_INTENT_DELAY
                )
        self._discard(staging)
        if file is None:
            self._discard(final)
            return self._stored(ctx, file_id).file
        return file

    def _completed_meanwhile(self, ctx: TenantContext, file_id: UUID) -> File | None:
        file = self._stored(ctx, file_id).file
        return None if file.status is FileStatus.PENDING else file

    def _discard(self, key: str) -> None:
        """Delete an object at once if the store allows; the queue has it in any case, or gets it from the row."""
        with contextlib.suppress(DependencyUnavailableError, NotConfiguredError):  # the store logged why
            self._store.delete(key)

    def _stored(self, ctx: TenantContext, file_id: UUID) -> StoredFile:
        with self._tx.as_tenant(ctx) as t:
            stored = t.repo.stored(ctx, file_id)
        if stored is None:
            raise NotFoundError()
        return stored

    # -- Extraction ----------------------------------------------------------------------------------------------

    def extract(self, delivered: Delivered[FileUploaded]) -> None:
        """Outbox handler: read the file's text, then clear a few of the deletions that are due."""
        self._read_upload(delivered)
        self._clear_some_deletions()

    def _read_upload(self, delivered: Delivered[FileUploaded]) -> None:
        """Read the file's text (FILE-06). Delivered again, or late, it changes nothing: only a file
        that is being processed is finished. A store that is down or slow, a child process that cannot be started or
        is stopped (``RetryLaterError``), or one that fails is retried by the outbox; on its last attempt the file is
        marked ``processing_failed``. While the store is turned off nothing is tried and no attempt is counted
        (``PutOffError``): the upload waits for a store, as a queued deletion does."""
        file_id = delivered.event.file_id
        with self._tx.as_system() as t:
            if not t.repo.begin_processing(file_id):
                return
            stored = t.repo.load(file_id)
        if stored is None:
            return
        digest: bytes | None = None
        try:
            data = self._store.read(stored.object_key, limit=self._limits.max_bytes)
            digest = hashlib.sha256(data).digest()
            result = self._extractor.extract(data, stored.file.media_type)
            result = self._read_scan(stored.file, data, result)  # pack:ocr
        except ObjectMissingError:
            result = unreadable(FileCode.OBJECT_MISSING, None)
        except ObjectTooLargeError:
            result = unreadable(FileCode.TOO_LARGE, None)
        except PutOffError:  # pack:ocr
            raise  # pack:ocr
        except Exception as error:
            # Turned off, not refused: a store that refuses the key or the request is a failed attempt like any other.
            if isinstance(error, NotConfiguredError) and not isinstance(error, ProviderRejectedError):
                raise PutOffError("files are turned off", until=self._clock.now() + _WHILE_OFF) from None
            if delivered.attempts < self._limits.outbox_max_attempts:
                if isinstance(error, DependencyUnavailableError):
                    raise RetryLaterError("the file store did not answer") from None
                if isinstance(error, ExtractionPostponedError):
                    raise RetryLaterError(str(error)) from None
                raise
            logger.error(
                "files_extraction_gave_up", extra={"file_id": str(file_id), "error_type": type(error).__name__}
            )
            result = unreadable(FileCode.PROCESSING_FAILED, None)
        self._finish(stored.file, result, digest)

    # pack:ocr:start
    def _read_scan(self, file: File, data: bytes, result: Extraction) -> Extraction:
        """A picture, or a PDF the reader found no text in, read by the recognizer where one is set up (OCR-01): its
        pages as parts, or why it has none. The pages count against the uploader's day (OCR-04). A call that may have
        been billed is never made again: the file then fails (ADR-0010 G16, item 4). Without a recognizer, ``result``
        stands, and so it does for a file whose owner's account was deleted while it waited: no provider is sent it."""
        ocr = self._ocr
        if ocr is None or not ocr.available:
            return result
        kind = sniffed_type(data)
        if kind in PICTURE_TYPES:  # whatever the reader made of its bytes
            pages = None
        elif kind == PDF_TYPE and result.code is FileCode.NO_TEXT and result.pages:
            pages = result.pages
        else:
            return result
        with self._tx.as_system() as t:
            if not t.repo.has_owner(file.id):
                return result
        payer = file.created_by or file.owner_user_id or file.org_id or file.id  # whose pages of today these are
        try:
            reading = ocr.read(data, page_count=pages, charged_to=payer)
        except ScanLimitError:
            return unreadable(FileCode.SCAN_LIMIT, kind)
        except UnreadableDocumentError:
            return unreadable(FileCode.DAMAGED, kind)
        except DocumentTooLargeError:
            return unreadable(FileCode.TOO_LARGE, kind)
        except (UnansweredError, InvalidRequestError) as error:
            # Not asked again: the recognizer refused the file, or it may have read and billed it.
            logger.warning("files_scan_not_read", extra={"file_id": str(file.id), "reason": type(error).__name__})
            return unreadable(FileCode.PROCESSING_FAILED, kind)
        except RateLimitedError as error:  # no place among the calls in flight, or the provider's plan is used up
            wait = max(timedelta(seconds=error.retry_after_seconds), _NO_ROOM)
            raise PutOffError("the text recognizer has no room", until=self._clock.now() + wait) from None
        except DependencyUnavailableError:  # surely not run: tried again, as a store that did not answer is
            raise RetryLaterError("the text recognizer did not answer") from None
        return self._extractor.from_scan(reading.pages, of_pages=pages or picture_pages(data), detected_type=kind)

    # pack:ocr:end

    def _finish(self, file: File, result: Extraction, digest: bytes | None) -> None:
        ready = result.status is FileStatus.READY
        with self._tx.as_system() as t:
            finished = t.repo.finish(
                file.id,
                status=result.status,
                code=result.code,
                detected_type=result.detected_type,
                characters=result.characters if ready else None,
                sha256=digest,
            )
            if finished and ready:
                t.repo.add_parts(file.id, result.parts)
                t.record(FileReady(file_id=file.id, user_id=file.created_by, org_id=file.org_id))
            elif finished:  # in the same transaction, so that a crash loses neither the state nor the telling of it
                code = result.code or FileCode.PROCESSING_FAILED
                t.record(FileFailed(file_id=file.id, user_id=file.created_by, org_id=file.org_id, code=code))

    def tell_failed(self, delivered: Delivered[FileFailed]) -> None:
        """Outbox handler: tell the uploader that their file cannot be read (NTF-02). The row is read again: a file
        that is gone, or has no uploader left, tells nobody. The key is the event's, so that a second delivery says
        nothing new."""
        with self._tx.as_system() as t:
            stored = t.repo.load(delivered.event.file_id)
        if stored is None or (uploader := stored.file.created_by) is None:
            return
        file = stored.file
        self._notifier.notify(
            Notice(
                user_id=uploader,
                org_id=file.org_id,
                kind=FILE_FAILED_NOTICE.name,
                title=FILE_FAILED_NOTICE.label,
                body=why_unreadable(file.name, file.code),
                link="/files",
                key=f"{FILE_FAILED_NOTICE.name}:{delivered.id}",
            )
        )

    # -- Deleting ------------------------------------------------------------------------------------------------

    def delete(self, ctx: TenantContext, file_id: UUID, request_id: str | None) -> None:
        """An admin, or the member who uploaded the file (FILE-04). The row's deletion queues its object (FILE-08);
        an organization's deletions and refusals are audited (ADM-01, NT-07)."""
        authorize(ctx, FILE_DELETE)
        with self._tx.as_tenant(ctx) as t:
            current = ctx
            if ctx.kind is ContextKind.ORGANIZATION and ctx.org_id is not None:
                # Under a lock, so that a removal or a downgrade cannot commit between this and the delete (TEN-07).
                role = t.lock_my_role(ctx.org_id)
                if role is None:
                    raise NotFoundError()
                current = replace(ctx, role=role)
            file = t.repo.get(ctx, file_id)
            if file is None:
                raise NotFoundError()
            allowed = may_delete(current, created_by=file.created_by)
            if allowed:
                if not t.repo.delete(ctx, file_id):
                    raise NotFoundError()  # another delete came first
                t.record(FileDeleted(file_id=file_id, user_id=file.created_by, org_id=file.org_id))
            if ctx.kind is ContextKind.ORGANIZATION:
                outcome = "succeeded" if allowed else "denied"
                t.audit(
                    AuditEntry(ctx.user_id, ctx.org_id, FILE_DELETE.name, "file", str(file_id), outcome, request_id)
                )
        if not allowed:  # after the block, so that the audit entry commits
            raise ForbiddenError("Only an administrator can delete a file that someone else uploaded.")

    def delete_objects(self, delivered: Delivered[FileDeleted]) -> None:
        """Outbox handler: delete a deleted file's objects at once, after the response. The queue says what goes, so
        an event names nothing that was not queued by a row's deletion. A store that is down or slow has the event
        retried (``RetryLaterError``), one that refuses is an error, and one that is turned off leaves the objects
        queued."""
        self._delete_due(delivered.event.file_id, for_event=True)

    def sweep(self) -> dict[str, int]:
        """The job: uploads never completed, processing that died, and every queued object that is due, batch after
        batch until the run's time is up. It may run as often as daily or hourly."""
        deadline = time.monotonic() + TIME_BUDGET_SECONDS
        abandoned = self._batches(lambda t: t.repo.delete_unfinished_uploads(_ABANDONED_AFTER, _SWEEP_BATCH), deadline)
        stalled = self._batches(self._fail_stalled, deadline)
        deleted = failed = 0
        while time.monotonic() < deadline:
            done, kept = self._delete_due(None, deadline)
            deleted, failed = deleted + done, failed + kept
            if done + kept < _DELETIONS_PER_BATCH:
                break
        return {
            "uploads_abandoned": abandoned,
            "files_stalled": stalled,
            "objects_deleted": deleted,
            "objects_failed": failed,
        }

    def _fail_stalled(self, t: Tx[FileRepository]) -> int:
        """A batch of files whose processing has stopped, each marked failed with the event that tells of it."""
        failed = t.repo.fail_stalled(_STALLED_AFTER, _SWEEP_BATCH)
        for file in failed:
            code = FileCode.PROCESSING_FAILED
            t.record(FileFailed(file_id=file.id, user_id=file.created_by, org_id=file.org_id, code=code))
        return len(failed)

    def _batches(self, one_batch: Callable[[Tx[FileRepository]], int], deadline: float) -> int:
        """Run ``one_batch``, each in a transaction of its own, until it finds less than a batch or time is up."""
        total = 0
        while True:
            with self._tx.as_system() as t:
                found = one_batch(t)
            total += found
            if found < _SWEEP_BATCH or time.monotonic() >= deadline:
                return total

    def _clear_some_deletions(self) -> None:
        """A few queued deletions that are due, after the work of an upload, so that the queue does not grow with the
        uploads and the job has only the tail (FILE-08). The upload is read by now: nothing here fails its handler."""
        try:
            self._delete_due(None, time.monotonic() + _CLEARING_SECONDS, limit=_CLEARED_PER_UPLOAD)
        except Exception as error:  # noqa: BLE001 - whatever it is, the entries stay queued
            logger.warning("files_deletions_not_cleared", extra={"error_type": type(error).__name__})

    def _delete_due(
        self,
        file_id: UUID | None,
        deadline: float | None = None,
        *,
        for_event: bool = False,
        limit: int = _DELETIONS_PER_BATCH,
    ) -> tuple[int, int]:
        """Delete queued objects that are due; (deleted, kept for later). One that fails is tried again later: by the
        next run of the job, or, for an event and a store that did not answer, by the outbox."""
        with self._tx.as_system() as t:
            due = t.repo.due_deletions(limit, file_id)
        deleted = kept = 0
        for entry_id, key in due:
            if deadline is not None and time.monotonic() >= deadline:
                break
            try:
                self._store.delete(key)
            except DependencyUnavailableError:
                if for_event:  # still due, so that the retry finds it
                    raise RetryLaterError("the file store did not delete an object") from None
                self._postpone(entry_id)
                kept += 1
                continue
            except NotConfiguredError as error:  # a store that is turned off, or refuses
                self._postpone(entry_id)
                if for_event and isinstance(error, ProviderRejectedError):
                    raise
                kept += 1
                continue
            with self._tx.as_system() as t:
                t.repo.forget_deletion(entry_id)
            deleted += 1
        return deleted, kept

    def _postpone(self, entry_id: UUID) -> None:
        with self._tx.as_system() as t:
            t.repo.postpone_deletion(entry_id, _RETRY_DELETION_AFTER)
