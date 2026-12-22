"""Diagnostics probe for files (``sandbox`` and ``live``): write, read and delete one small object, see that a copy
conditional on an ETag is refused when the object is another one (FILE-03), follow a download address of the copy as
a user would and see that it is an attachment (FILE-07), and read one small text in the process that reads files
(FILE-06), so that a deployment that cannot do one of these is told before a user's file is."""

from __future__ import annotations

import secrets

from app.kernel.diagnostics import IntegrationInfo, Outcome, Verdict
from app.kernel.errors import ProviderRejectedError
from app.kernel.tenancy import TenantContext
from app.modules.files.domain import DOWNLOAD_TYPE, FileStatus, safe_disposition
from app.modules.files.ports import (
    ExtractionError,
    Extractor,
    FileStore,
    ObjectChangedError,
    ObjectMissingError,
)

_CONTENT = b"A file written by the /integrations check.\n"
_LIST_BUCKET = (
    "The store refused to say whether a deleted object is there. On AWS, give the key s3:ListBucket on the bucket: "
    "without it a missing object answers 403 instead of 404, and an upload that has not arrived cannot be told from a "
    "refused key."
)
_NOT_ATTACHMENT = (
    "A download address was answered without Content-Disposition: attachment, so a browser could show a file instead "
    "of saving it. Use a store that follows response-content-disposition in a signed address, or that answers the "
    "disposition stored with an object."
)
_NO_TEXT_READ = "No text can be read from files: the process that reads them did not start or did not answer."


class FilesProbe:
    def __init__(self, info: IntegrationInfo, store: FileStore, extractor: Extractor) -> None:
        self._info = info
        self._store = store
        self._extractor = extractor

    @property
    def info(self) -> IntegrationInfo:
        return self._info

    def check(self, ctx: TenantContext) -> Verdict:
        stored = self._check_store()
        if self._reads_text():
            return stored
        if stored.outcome is Outcome.PASSED:
            return Verdict(Outcome.FAILED, _NO_TEXT_READ, "extraction_unavailable")
        return Verdict(stored.outcome, f"{stored.summary} {_NO_TEXT_READ}", stored.error_code)

    def _reads_text(self) -> bool:
        try:
            read = self._extractor.extract(_CONTENT, "text/plain")
        except ExtractionError:
            return False
        return read.status is FileStatus.READY

    def _check_store(self) -> Verdict:
        key = f"probe/{secrets.token_hex(16)}"
        copy = f"{key}-copy"
        refused: Exception | None = None
        try:
            wrong = self._round_trip(key, copy)
        finally:
            for written in (copy, key):  # each on its own: one that fails leaves the other to be deleted
                try:
                    self._store.delete(written)
                except Exception as error:  # noqa: BLE001 - kept: the first failure is what is reported
                    refused = refused or error
        if wrong is not None:
            return wrong
        if refused is not None:
            raise refused  # its own message says why, which for a refusal names the key's permissions
        try:
            gone = self._store.stat(key) is None
        except ProviderRejectedError:
            return Verdict(Outcome.FAILED, _LIST_BUCKET, "missing_object_refused")
        if not gone:
            return Verdict(Outcome.FAILED, "The store kept an object the check had deleted.", "not_deleted")
        return Verdict(Outcome.PASSED, "The store wrote, copied, read and deleted a small object in the bucket.")

    def _round_trip(self, key: str, copy: str) -> Verdict | None:
        """What is wrong with writing, reading and copying, or None."""
        try:
            self._store.write(key, _CONTENT, media_type="text/plain")
            info = self._store.stat(key)
            if info is None or info.size != len(_CONTENT) or self._store.read(key, limit=1024) != _CONTENT:
                return Verdict(Outcome.FAILED, "The store did not give back what was written.", "content_differs")
            try:
                self._store.copy(key, copy, etag='"0000"', media_type="text/plain")
            except ObjectChangedError:
                pass
            else:
                return Verdict(
                    Outcome.FAILED,
                    "The store copied an object whose ETag did not match: it ignores conditional copies, which "
                    "uploads rely on.",
                    "conditional_copy",
                )
            self._store.copy(key, copy, etag=info.etag, media_type=DOWNLOAD_TYPE)  # as a file is kept
            address = self._store.download_url(copy, disposition=safe_disposition("check.txt"), expires_in=60)
            if not (self._store.served_disposition(address) or "").lower().startswith("attachment"):
                return Verdict(Outcome.FAILED, _NOT_ATTACHMENT, "download_not_attachment")
        except ObjectMissingError:
            return Verdict(Outcome.FAILED, "An object the check had just written was gone.", "object_missing")
        return None
