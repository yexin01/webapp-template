"""Diagnostics probe for the file store (``sandbox`` and ``live``): write, read and delete one small object, and see
that a copy conditional on an ETag is refused when the object is another one (FILE-03)."""

from __future__ import annotations

import secrets

from app.kernel.diagnostics import IntegrationInfo, Outcome, Verdict
from app.kernel.tenancy import TenantContext
from app.modules.files.ports import FileStore, ObjectChangedError, ObjectMissingError

_CONTENT = b"A file written by the /integrations check.\n"


class FilesProbe:
    def __init__(self, info: IntegrationInfo, store: FileStore) -> None:
        self._info = info
        self._store = store

    @property
    def info(self) -> IntegrationInfo:
        return self._info

    def check(self, ctx: TenantContext) -> Verdict:
        key = f"probe/{secrets.token_hex(16)}"
        copy = f"{key}-copy"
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
            self._store.copy(key, copy, etag=info.etag, media_type="text/plain")
        except ObjectMissingError:
            return Verdict(Outcome.FAILED, "An object the check had just written was gone.", "object_missing")
        finally:
            self._store.delete(copy)
            self._store.delete(key)
        if self._store.stat(key) is not None:
            return Verdict(Outcome.FAILED, "The store kept an object after it was deleted.", "not_deleted")
        return Verdict(Outcome.PASSED, "The store wrote, copied, read and deleted a small object in the bucket.")
