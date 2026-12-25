"""Any S3-compatible store (FILE-01), over httpx with Signature Version 4 (``sigv4``): path-style addresses, so that
every store and a custom endpoint work (an endpoint may have a path, as Supabase Storage's does).

The browser gets presigned addresses: an upload signs ``content-length`` and ``content-type``, so it takes exactly the
declared bytes of the declared type (FILE-02); a download answers ``Content-Disposition: attachment`` and
``application/octet-stream``, whatever was uploaded (FILE-07). Not every store follows the address in that (R2 does
not document ``response-content-disposition``), so the copy that is kept is stored with ``attachment`` too, without a
name. The server's own requests carry the signature in the ``Authorization`` header, never in the address.

A copy is conditional on the source's ETag (``x-amz-copy-source-if-match``), and can fail inside a ``200`` answer
(Amazon S3 API reference, CopyObject, read 2026-12-22), so it counts only when the answer says ``CopyObjectResult``.
Every operation is free to repeat, so a lost connection, a timeout, a 429 or a 5xx is retried, at most twice, within
one deadline. Of an answer's body no more than ``_ANSWER_BYTES`` are read, as they arrived: nothing is unpacked, and
a body that trickles ends with the deadline. Logs and errors carry the operation, the HTTP status and the store's
error code, never a key, an address or content (FILE-09).
"""

from __future__ import annotations

import hashlib
import logging
import re
import time
from collections.abc import Callable, Mapping
from datetime import timedelta
from urllib.parse import urlsplit

import httpx

from app.kernel.errors import DependencyUnavailableError, ProviderRejectedError
from app.kernel.ports import Clock
from app.modules.files.adapters import sigv4
from app.modules.files.domain import DOWNLOAD_TYPE, ObjectInfo, SignedRequest
from app.modules.files.ports import ObjectChangedError, ObjectMissingError, ObjectTooLargeError

logger = logging.getLogger(__name__)

_ATTEMPTS = 3
_ANSWER_BYTES = 64 * 1024  # an error, or a copy's answer, is a few hundred
_ERROR_CODE = re.compile(rb"<Code>([A-Za-z0-9]{1,64})</Code>")
_RETRIED_CODES = frozenset({"InternalError", "SlowDown", "ServiceUnavailable", "RequestTimeout"})
_UNAVAILABLE = "The file store is temporarily unavailable."
_DEFAULT_PORTS = {"http": 80, "https": 443}
# This machine: the only one whose store may be spoken to without TLS. The settings hold the same three.
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _answer(response: httpx.Response, deadline: float) -> bytes:
    """The start of the body of a short answer of the store, as it arrived, within the call's deadline."""
    taken = bytearray()
    for chunk in response.iter_raw():  # never content-decoded: a Content-Encoding makes nothing larger here
        taken += chunk
        if len(taken) >= _ANSWER_BYTES:
            break
        if time.monotonic() > deadline:
            raise httpx.ReadTimeout("the store's answer took too long to arrive")
    return bytes(taken[:_ANSWER_BYTES])


def _error_code(body: bytes) -> str | None:
    found = _ERROR_CODE.search(body[:4096])
    return found.group(1).decode() if found else None


def _failure(status: int, code: str | None, *, head: bool = False) -> tuple[Exception, bool]:
    """The error for a request the store did not do, and whether a repeat could help. ``head``: the answer to a HEAD,
    which has no body to name its error in."""
    # A missing object is the one the store names (NoSuchKey), and deleting one succeeds. A bare 404 to anything but a
    # HEAD comes from elsewhere (a wrong endpoint path, a proxy): taken for gone, a deletion would be forgotten.
    if code == "NoSuchKey" or (head and status == 404 and code is None):
        return ObjectMissingError(), False
    if status == 412 or code == "PreconditionFailed":
        return ObjectChangedError(), False
    if status == 429 or status >= 500 or code in _RETRIED_CODES:
        return DependencyUnavailableError(_UNAVAILABLE), True
    if code == "RequestTimeTooSkewed":
        message = "The file store refused the request: this server's clock is off (RequestTimeTooSkewed). Correct it."
    elif code == "NoSuchBucket":
        message = "The file store has no such bucket: check FILES_S3_BUCKET."
    elif status == 404 and code is None:
        message = "The file store answered 404 without naming a missing object: check FILES_S3_ENDPOINT."
    elif 300 <= status < 400:
        message = "The file store answered with a redirect: check FILES_S3_ENDPOINT and FILES_S3_REGION."
    else:
        message = (
            f"The file store refused the request ({code or status}): check FILES_S3_ACCESS_KEY_ID, "
            "FILES_S3_SECRET_ACCESS_KEY, FILES_S3_REGION and the key's permissions on the bucket."
        )
        if status == 403:  # not taken for "gone": it cannot be told from a key that is refused
            message += " On AWS, a key without s3:ListBucket on the bucket gets this for a missing object too."
    return ProviderRejectedError(message), False


class S3FileStore:
    name = "s3"

    def __init__(
        self,
        *,
        endpoint: str,
        region: str,
        bucket: str,
        access_key_id: str,
        secret_access_key: str,
        clock: Clock,
        timeout_seconds: float = 10.0,
        read_timeout_seconds: float = 30.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        split = urlsplit(endpoint)
        # The settings refuse this too. An application that has settings of its own is held to it here.
        if split.scheme == "http" and split.hostname not in _LOCAL_HOSTS:
            raise ValueError("A store's endpoint is https; http is accepted only to this machine.")
        netloc = split.netloc
        if split.port is not None and split.port == _DEFAULT_PORTS.get(split.scheme):
            netloc = netloc.rsplit(":", 1)[0]  # a client leaves a default port out of Host, which is signed
        self._host = netloc
        self._origin = f"{split.scheme}://{netloc}"
        self._bucket = bucket
        self._root = f"{split.path.rstrip('/')}/{sigv4.uri_encode(bucket, encode_slash=True)}"
        self._region = region
        self._access_key = access_key_id
        self._secret_key = secret_access_key
        self._clock = clock
        self._timeout = timeout_seconds
        self._read_timeout = read_timeout_seconds
        self._sleep = sleep
        # An http endpoint is this machine's (above): a proxy the environment names would be sent a file's bytes and
        # its signed addresses in clear text.
        self._client = httpx.Client(follow_redirects=False, timeout=timeout_seconds, trust_env=split.scheme == "https")

    def close(self) -> None:
        self._client.close()

    # -- Addresses for the browser -------------------------------------------------------------------------------

    def upload_url(self, key: str, *, media_type: str, size: int, expires_in: int) -> SignedRequest:
        signed = {"content-length": str(size), "content-type": media_type}
        return self._presigned(
            "PUT", key, params={}, headers=signed, expires_in=expires_in, sent=(("Content-Type", media_type),)
        )

    def download_url(self, key: str, *, disposition: str, expires_in: int) -> SignedRequest:
        params = {"response-content-disposition": disposition, "response-content-type": DOWNLOAD_TYPE}
        return self._presigned("GET", key, params=params, headers={}, expires_in=expires_in, sent=())

    def _presigned(
        self,
        method: str,
        key: str,
        *,
        params: Mapping[str, str],
        headers: Mapping[str, str],
        expires_in: int,
        sent: tuple[tuple[str, str], ...],
    ) -> SignedRequest:
        now = self._clock.now().replace(microsecond=0)  # an address's time has whole seconds
        url = sigv4.presigned_url(
            method,
            self._origin,
            self._path(key),
            params=params,
            headers=headers,
            access_key=self._access_key,
            secret_key=self._secret_key,
            region=self._region,
            now=now,
            expires_in=expires_in,
        )
        return SignedRequest(method, url, sent, now + timedelta(seconds=expires_in))

    def _path(self, key: str) -> str:
        return f"{self._root}/{sigv4.uri_encode(key, encode_slash=False)}"

    def served_disposition(self, address: SignedRequest) -> str | None:
        deadline = time.monotonic() + self._timeout
        failure: Exception
        try:
            # As a browser follows it: the address alone, with no header of the server's.
            with self._client.stream("GET", address.url) as response:
                if response.is_success:
                    disposition: str | None = response.headers.get("content-disposition")
                    return disposition
                status, code = response.status_code, _error_code(_answer(response, deadline))
            failure, _ = _failure(status, code)
            logger.warning(
                "files_store_request_failed", extra={"action": "download", "http_status": status, "error_code": code}
            )
        except httpx.TransportError as exc:
            failure = DependencyUnavailableError(_UNAVAILABLE)
            logger.warning("files_store_request_failed", extra={"action": "download", "error_type": type(exc).__name__})
        raise failure  # raised outside every except block: the address does not travel with it

    # -- The server's requests -----------------------------------------------------------------------------------

    def stat(self, key: str) -> ObjectInfo | None:
        def info(response: httpx.Response, deadline: float) -> ObjectInfo:
            size, etag = response.headers.get("content-length", ""), response.headers.get("etag", "")
            if not size.isdigit() or not etag:
                raise DependencyUnavailableError(_UNAVAILABLE)
            return ObjectInfo(int(size), etag, response.headers.get("content-type"))

        try:
            return self._request("stat", "HEAD", key, info)
        except ObjectMissingError:
            return None

    def copy(self, source: str, target: str, *, etag: str, media_type: str) -> None:
        headers = {
            "x-amz-copy-source": f"/{self._bucket}/{sigv4.uri_encode(source, encode_slash=False)}",
            "x-amz-copy-source-if-match": etag,
            # The source's metadata stays behind (a Content-Encoding sent with the upload, say): the file's is ours.
            "x-amz-metadata-directive": "REPLACE",
            "content-type": media_type,
            "content-disposition": "attachment",
        }

        def copied(response: httpx.Response, deadline: float) -> None:
            body = _answer(response, deadline)
            if b"<Error>" in body:  # a copy can fail after it answered 200
                raise _RefusedError(*_failure(response.status_code, _error_code(body) or "InternalError"))
            if b"<CopyObjectResult" not in body:
                raise _RefusedError(DependencyUnavailableError(_UNAVAILABLE), True)

        # The store does as much work for a copy as for a read.
        self._request("copy", "PUT", target, copied, headers=headers, timeout=self._read_timeout)

    def read(self, key: str, *, limit: int) -> bytes:
        def take(response: httpx.Response, deadline: float) -> bytes:
            declared = response.headers.get("content-length", "")
            if declared.isdigit() and int(declared) > limit:
                raise ObjectTooLargeError()
            chunks: list[bytes] = []
            total = 0
            # The bytes as stored: a Content-Encoding an uploader added never decompresses anything here.
            for chunk in response.iter_raw():
                total += len(chunk)
                if total > limit:
                    raise ObjectTooLargeError()
                if time.monotonic() > deadline:
                    raise httpx.ReadTimeout("the object took too long to arrive")
                chunks.append(chunk)
            return b"".join(chunks)

        return self._request("read", "GET", key, take, timeout=self._read_timeout)

    def write(self, key: str, data: bytes, *, media_type: str) -> None:
        self._request("write", "PUT", key, _nothing, headers={"content-type": media_type}, content=data)

    def delete(self, key: str) -> None:
        try:
            self._request("delete", "DELETE", key, _nothing)
        except ObjectMissingError:
            return

    def _request[T](
        self,
        action: str,
        method: str,
        key: str,
        answered: Callable[[httpx.Response, float], T],  # given the response and the call's deadline
        *,
        headers: Mapping[str, str] | None = None,
        content: bytes = b"",
        timeout: float | None = None,
    ) -> T:
        deadline = time.monotonic() + (timeout or self._timeout)
        path = self._path(key)
        payload = hashlib.sha256(content).hexdigest()
        for attempt in range(_ATTEMPTS):
            signed = sigv4.signed_headers(
                method,
                self._host,
                path,
                params={},
                headers=headers or {},
                payload_hash=payload,
                access_key=self._access_key,
                secret_key=self._secret_key,
                region=self._region,
                now=self._clock.now(),
            )
            signed["accept-encoding"] = "identity"
            failure: Exception
            try:
                remaining = max(deadline - time.monotonic(), 0.001)
                request = self._client.build_request(
                    method, self._origin + path, headers=signed, content=content, timeout=remaining
                )
                response = self._client.send(request, stream=True)
                try:
                    if response.is_success:
                        return answered(response, deadline)
                    status, code = response.status_code, _error_code(_answer(response, deadline))
                finally:
                    response.close()
                failure, again = _failure(status, code, head=method == "HEAD")
                if not isinstance(failure, ObjectMissingError | ObjectChangedError):
                    logger.warning(
                        "files_store_request_failed",
                        extra={"action": action, "http_status": status, "error_code": code},
                    )
            except _RefusedError as refused:
                failure, again = refused.failure, refused.retry
                logger.warning("files_store_request_failed", extra={"action": action, "error_code": "in_200_answer"})
            except httpx.TransportError as exc:
                # Nothing came back, or it did not all come: every operation is free to repeat.
                failure, again = DependencyUnavailableError(_UNAVAILABLE), True
                logger.warning("files_store_request_failed", extra={"action": action, "error_type": type(exc).__name__})
            wait = 0.2 * 2**attempt
            if not again or attempt + 1 == _ATTEMPTS or time.monotonic() + wait >= deadline:
                raise failure  # raised outside every except block: no address travels with it
            self._sleep(wait)
        raise DependencyUnavailableError(_UNAVAILABLE)  # pragma: no cover - the loop returns or raises


def _nothing(response: httpx.Response, deadline: float) -> None:
    """A success that has nothing to say."""


class _RefusedError(Exception):
    """A refusal found inside a success answer (CopyObject)."""

    def __init__(self, failure: Exception, retry: bool) -> None:
        super().__init__()
        self.failure, self.retry = failure, retry
