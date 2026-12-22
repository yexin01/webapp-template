"""The store of ``mock`` (FILE-01): a folder, behind addresses that this process signs and the API's local route
answers (``routes.build_local_router``). It keeps the promises of the S3 adapter, so what works here works there: an
upload address takes one key, type and size until it expires (FILE-02), a download answers as an attachment (FILE-07),
and a copy takes only the object whose ETag was seen (FILE-03).

The folder is the user's alone (mode 0700). Each object is one file, written whole and renamed into place: a line of
JSON with its media type, then its bytes. The secret that signs addresses is a random file in the same folder, so that
a reloaded or a second API process accepts what another signed.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import tempfile
from collections.abc import Mapping
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from app.kernel.ports import Clock
from app.modules.files.domain import ObjectInfo, SignedRequest
from app.modules.files.ports import Grant, ObjectChangedError, ObjectMissingError, ObjectTooLargeError

# Identifiers, hexadecimal and the fixed prefixes: no dot, so no name that leaves the folder.
_KEY = re.compile(r"[a-z0-9-]+(?:/[a-z0-9-]+){0,5}")
_MAX_TOKEN = 8192  # a download address holds a disposition with a 255-character name, percent-encoded


def _encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


class LocalFileStore:
    name = "local"

    def __init__(self, *, directory: Path, public_url: str, clock: Clock) -> None:
        self._directory = directory
        self._public_url = public_url
        self._clock = clock

    # -- Addresses for the browser -------------------------------------------------------------------------------

    def upload_url(self, key: str, *, media_type: str, size: int, expires_in: int) -> SignedRequest:
        grant = {"m": "PUT", "k": self._checked(key), "t": media_type, "s": size}
        return self._signed("PUT", grant, expires_in, headers=(("Content-Type", media_type),))

    def download_url(self, key: str, *, disposition: str, expires_in: int) -> SignedRequest:
        grant = {"m": "GET", "k": self._checked(key), "d": disposition}
        return self._signed("GET", grant, expires_in, headers=())

    def served_disposition(self, address: SignedRequest) -> str | None:
        grant = self.granted("GET", parse_qs(urlsplit(address.url).query)["token"][0])
        return grant.disposition if grant else None  # the route answers the disposition that was signed

    def _signed(
        self, method: str, grant: Mapping[str, object], expires_in: int, *, headers: tuple[tuple[str, str], ...]
    ) -> SignedRequest:
        expires_at = self._clock.now().replace(microsecond=0) + timedelta(seconds=expires_in)
        payload = _encode(json.dumps({**grant, "e": int(expires_at.timestamp())}).encode())
        return SignedRequest(method, f"{self._public_url}?token={payload}.{self._mac(payload)}", headers, expires_at)

    def granted(self, method: str, token: str) -> Grant | None:
        payload, _, signature = token.partition(".")
        if len(token) > _MAX_TOKEN or not token.isascii() or not signature:
            return None
        if not hmac.compare_digest(self._mac(payload), signature):
            return None
        # Signed here, so it is the JSON that _signed wrote.
        grant = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        if grant["m"] != method or self._clock.now().timestamp() >= grant["e"]:
            return None
        return Grant(grant["k"], grant.get("t", ""), grant.get("s", 0), grant.get("d", ""))

    def _mac(self, payload: str) -> str:
        return hmac.new(self._secret(), payload.encode(), hashlib.sha256).hexdigest()

    def _secret(self) -> bytes:
        path = self._folder() / "secret"
        if not path.exists():
            made = self._temporary(secrets.token_bytes(32))
            try:
                os.link(made, path)  # fails when another process made one first: that one is used
            except FileExistsError:
                pass
            finally:
                made.unlink()
        return path.read_bytes()

    # -- Objects -------------------------------------------------------------------------------------------------

    def stat(self, key: str) -> ObjectInfo | None:
        try:
            media_type, data = self._load(key)
        except ObjectMissingError:
            return None
        return ObjectInfo(len(data), self._etag(data), media_type)

    def copy(self, source: str, target: str, *, etag: str, media_type: str) -> None:
        data = self._load(source)[1]
        if self._etag(data) != etag:
            raise ObjectChangedError()
        self.write(target, data, media_type=media_type)  # the bytes that were just checked, not the file again

    def read(self, key: str, *, limit: int) -> bytes:
        data = self._load(key)[1]
        if len(data) > limit:
            raise ObjectTooLargeError()
        return data

    def write(self, key: str, data: bytes, *, media_type: str) -> None:
        path = self._path(key)
        made = self._temporary(json.dumps({"type": media_type}).encode() + b"\n" + data)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.replace(made, path)

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    @staticmethod
    def _etag(data: bytes) -> str:
        return f'"{hashlib.sha256(data).hexdigest()}"'

    def _load(self, key: str) -> tuple[str, bytes]:
        try:
            stored = self._path(key).read_bytes()
        except FileNotFoundError:
            raise ObjectMissingError from None
        header, _, data = stored.partition(b"\n")
        return json.loads(header)["type"], data

    # -- The folder ----------------------------------------------------------------------------------------------

    @staticmethod
    def _checked(key: str) -> str:
        if not _KEY.fullmatch(key):
            raise ValueError("not an object key")
        return key

    def _path(self, key: str) -> Path:
        checked = self._checked(key)
        return self._folder() / "objects" / checked

    def _folder(self) -> Path:
        """The folder, made on first use. ``ValueError`` when it is a link or another user's: what a link planted in
        a shared temporary folder would receive is every upload."""
        self._directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = os.lstat(self._directory)
        if not stat.S_ISDIR(info.st_mode) or (hasattr(os, "getuid") and info.st_uid != os.getuid()):
            raise ValueError("FILES_LOCAL_DIR must be a folder that this user owns, not a link")
        if info.st_mode & 0o077:
            os.chmod(self._directory, 0o700)
        return self._directory

    def _temporary(self, data: bytes) -> Path:
        directory = self._folder() / "tmp"
        directory.mkdir(mode=0o700, exist_ok=True)
        handle, name = tempfile.mkstemp(dir=directory)  # mode 0600
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        return Path(name)
