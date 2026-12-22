"""The store of ``FILES_MODE=disabled``: every operation refuses. What was stored before stays in the database, and
queued deletions wait for a store."""

from __future__ import annotations

from typing import NoReturn

from app.kernel.errors import NotConfiguredError
from app.modules.files.domain import ObjectInfo, SignedRequest


def _refuse() -> NoReturn:
    raise NotConfiguredError("Files are turned off (FILES_MODE=disabled).")


class DisabledFileStore:
    name = "disabled"

    def upload_url(self, key: str, *, media_type: str, size: int, expires_in: int) -> SignedRequest:
        _refuse()

    def download_url(self, key: str, *, disposition: str, expires_in: int) -> SignedRequest:
        _refuse()

    def served_disposition(self, address: SignedRequest) -> str | None:
        _refuse()

    def stat(self, key: str) -> ObjectInfo | None:
        _refuse()

    def copy(self, source: str, target: str, *, etag: str, media_type: str) -> None:
        _refuse()

    def read(self, key: str, *, limit: int) -> bytes:
        _refuse()

    def write(self, key: str, data: bytes, *, media_type: str) -> None:
        _refuse()

    def delete(self, key: str) -> None:
        _refuse()
