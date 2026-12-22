"""A stand-in for an S3-compatible store on the loopback address (``mocked``, FILE-01).

It checks every request's Signature Version 4 itself, with code of its own (not the adapter's), as S3 does: a presigned
address by its query string and expiry, a server's request by its ``Authorization`` header, the payload hash and a
clock within 15 minutes. It keeps objects in memory, answers S3's XML errors, honours ``x-amz-copy-source-if-match``,
and can be told to fail or stall.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qsl, quote, unquote, urlsplit

ACCESS_KEY = "AKIAIOSFODNN7EXAMPLE"
SECRET_KEY = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
REGION = "auto"
BUCKET = "files-bucket"


@dataclass
class StoredObject:
    data: bytes
    media_type: str
    content_encoding: str | None = None  # an unsigned header of an upload, which a store keeps
    content_disposition: str | None = None

    @property
    def etag(self) -> str:
        return f'"{hashlib.md5(self.data, usedforsecurity=False).hexdigest()}"'


@dataclass
class Fault:
    """What the next matching request gets instead of an answer: a status and an XML error code, or a delay."""

    method: str
    status: int = 500
    code: str | None = "InternalError"
    delay: float = 0.0
    times: int = 1
    body_in_200: bool = False  # CopyObject's error inside a 200 answer
    body: bytes | None = None  # answered with ``status`` and ``headers`` as it is, instead of an XML error
    headers: dict[str, str] | None = None
    drip: float = 0.0  # seconds between the bytes of ``body``


@dataclass
class S3Stub:
    url: str = ""
    objects: dict[str, StoredObject] = field(default_factory=dict)
    requests: list[tuple[str, str, dict[str, str]]] = field(default_factory=list)
    faults: list[Fault] = field(default_factory=list)
    now: Callable[[], datetime] = lambda: datetime.now(UTC)
    # False: a key without s3:ListBucket, as AWS answers one. A missing object is 403, not 404.
    list_bucket: bool = True
    # False: a store that does not follow ``response-content-*`` in a signed address (R2 does not document it).
    overrides: bool = True
    # False: a store that answers no Content-Disposition at all.
    dispositions: bool = True
    # Called after a HEAD is answered: a test replaces an object between a stat and a copy with it.
    after_head: Callable[[str], None] | None = None


def _encode(value: str) -> str:
    return quote(value, safe="-_.~")


def _signing_key(secret: str, day: str, region: str) -> bytes:
    key = f"AWS4{secret}".encode()
    for part in (day, region, "s3", "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    return key


def _signature(
    method: str,
    path: str,
    pairs: list[tuple[str, str]],
    headers: str,
    names: str,
    payload: str,
    amz_date: str,
    region: str,
) -> str:
    query = "&".join(f"{k}={v}" for k, v in sorted((_encode(k), _encode(v)) for k, v in pairs))
    canonical = "\n".join((method, path, query, headers, names, payload))
    scope = f"{amz_date[:8]}/{region}/s3/aws4_request"
    to_sign = "\n".join(("AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()))
    return hmac.new(_signing_key(SECRET_KEY, amz_date[:8], region), to_sign.encode(), hashlib.sha256).hexdigest()


class RefusedError(Exception):
    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status, self.code = status, code


def _verify(stub: S3Stub, method: str, raw_path: str, raw_query: str, headers: dict[str, str], body: bytes) -> None:
    pairs = parse_qsl(raw_query, keep_blank_values=True)
    query = dict(pairs)
    presigned = "X-Amz-Signature" in query
    if presigned:
        credential, amz_date = query["X-Amz-Credential"], query["X-Amz-Date"]
        names = query["X-Amz-SignedHeaders"].split(";")
        given = query["X-Amz-Signature"]
        payload = "UNSIGNED-PAYLOAD"
        pairs = [(k, v) for k, v in pairs if k != "X-Amz-Signature"]
    else:
        authorization = headers.get("authorization", "")
        if not authorization.startswith("AWS4-HMAC-SHA256 "):
            raise RefusedError(403, "AccessDenied")
        parts = dict(p.strip().split("=", 1) for p in authorization.removeprefix("AWS4-HMAC-SHA256 ").split(","))
        credential, names, given = parts["Credential"], parts["SignedHeaders"].split(";"), parts["Signature"]
        amz_date, payload = headers.get("x-amz-date", ""), headers.get("x-amz-content-sha256", "")
        if payload != "UNSIGNED-PAYLOAD" and payload != hashlib.sha256(body).hexdigest():
            raise RefusedError(400, "XAmzContentSHA256Mismatch")
        required = {"host", "x-amz-date", "x-amz-content-sha256"} | {h for h in headers if h.startswith("x-amz-")}
        if not required <= set(names):
            raise RefusedError(403, "AccessDenied")
    access_key, day, region, service, terminator = credential.split("/")
    if access_key != ACCESS_KEY:
        raise RefusedError(403, "InvalidAccessKeyId")
    if (day, region, service, terminator) != (amz_date[:8], REGION, "s3", "aws4_request"):
        raise RefusedError(400, "AuthorizationQueryParametersError")
    if "host" not in names:
        raise RefusedError(403, "AccessDenied")
    canonical_headers = "".join(f"{name}:{' '.join(headers.get(name, '').split())}\n" for name in names)
    expected = _signature(method, raw_path, pairs, canonical_headers, ";".join(names), payload, amz_date, region)
    if not hmac.compare_digest(expected, given):
        raise RefusedError(403, "SignatureDoesNotMatch")
    signed_at = datetime.strptime(amz_date, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    if presigned:
        if stub.now() > signed_at + timedelta(seconds=int(query["X-Amz-Expires"])):
            raise RefusedError(403, "AccessDenied")  # "Request has expired"
    elif abs(stub.now() - signed_at) > timedelta(minutes=15):
        raise RefusedError(403, "RequestTimeTooSkewed")


@contextmanager
def s3_stub() -> Iterator[S3Stub]:
    stub = S3Stub()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _answer(self, status: int, body: bytes = b"", headers: dict[str, str] | None = None) -> None:
            self.send_response(status)
            given = headers or {}
            for name, value in given.items():
                self.send_header(name, value)
            if "Content-Length" not in given:
                self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _as_given(self, fault: Fault) -> None:
            body = fault.body or b""
            self.send_response(fault.status)
            for name, value in (fault.headers or {}).items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if not fault.drip:
                self.wfile.write(body)
                return
            with contextlib.suppress(OSError):  # the client gives up and closes
                for byte in body:
                    time.sleep(fault.drip)
                    self.wfile.write(bytes([byte]))
                    self.wfile.flush()

        def _error(self, status: int, code: str) -> None:
            xml = f'<?xml version="1.0"?><Error><Code>{code}</Code><Message>stub</Message></Error>'.encode()
            self._answer(status, xml, {"Content-Type": "application/xml"})

        def _handle(self) -> None:
            split = urlsplit(self.path)
            headers = {k.lower(): v for k, v in self.headers.items()}
            body = self.rfile.read(int(headers.get("content-length") or 0))
            stub.requests.append((self.command, split.path, headers))
            fault = next((f for f in stub.faults if f.method == self.command and f.times > 0), None)
            if fault is not None:
                fault.times -= 1
                time.sleep(fault.delay)
                if fault.body_in_200:
                    self._error(200, fault.code or "InternalError")
                    return
                if fault.body is not None:
                    self._as_given(fault)
                    return
                if fault.status:
                    if fault.code is None:
                        self._answer(fault.status, b"not xml at all <<<")
                    else:
                        self._error(fault.status, fault.code)
                    return
            try:
                _verify(stub, self.command, split.path, split.query, headers, body)
            except RefusedError as refused:
                self._error(refused.status, refused.code)
                return
            prefix = f"/{BUCKET}/"
            if not split.path.startswith(prefix):
                self._error(404, "NoSuchBucket")
                return
            self._object(unquote(split.path.removeprefix(prefix)), dict(parse_qsl(split.query)), headers, body)

        def _missing(self) -> None:
            if stub.list_bucket:
                self._error(404, "NoSuchKey")
            else:
                self._error(403, "AccessDenied")

        def _object(self, key: str, query: dict[str, str], headers: dict[str, str], body: bytes) -> None:
            found = stub.objects.get(key)
            if self.command == "PUT" and "x-amz-copy-source" in headers:
                source = unquote(headers["x-amz-copy-source"].removeprefix(f"/{BUCKET}/"))
                original = stub.objects.get(source)
                if original is None:
                    self._missing()
                elif headers.get("x-amz-copy-source-if-match", original.etag) != original.etag:
                    self._error(412, "PreconditionFailed")
                else:
                    # As S3 does: the source's metadata goes with the copy, unless the request replaces it.
                    replaced = headers.get("x-amz-metadata-directive") == "REPLACE"
                    stub.objects[key] = (
                        StoredObject(
                            original.data,
                            headers["content-type"],
                            headers.get("content-encoding"),
                            headers.get("content-disposition"),
                        )
                        if replaced
                        else replace(original)
                    )
                    xml = f"<CopyObjectResult><ETag>{original.etag}</ETag></CopyObjectResult>".encode()
                    self._answer(200, xml, {"Content-Type": "application/xml"})
            elif self.command == "PUT":
                stored = StoredObject(
                    body, headers.get("content-type", "application/octet-stream"), headers.get("content-encoding")
                )
                stub.objects[key] = stored
                self._answer(200, headers={"ETag": stored.etag})
            elif self.command == "DELETE":
                stub.objects.pop(key, None)
                self._answer(204)
            elif found is None:
                self._missing()
            elif self.command == "HEAD":
                self._answer(
                    200,
                    headers={
                        "Content-Length": str(len(found.data)),
                        "Content-Type": found.media_type,
                        "ETag": found.etag,
                    },
                )
                if stub.after_head is not None:
                    stub.after_head(key)
            else:
                asked = query if stub.overrides else {}
                answered = {"Content-Type": asked.get("response-content-type", found.media_type), "ETag": found.etag}
                disposition = asked.get("response-content-disposition", found.content_disposition)
                if disposition and stub.dispositions:
                    answered["Content-Disposition"] = disposition
                self._answer(200, found.data, answered)

        do_GET = do_PUT = do_HEAD = do_DELETE = _handle  # noqa: N815

        def log_message(self, format: str, *args: Any) -> None:
            return None

        def handle(self) -> None:
            with contextlib.suppress(BrokenPipeError, ConnectionResetError):  # the client gave up on a slow answer
                super().handle()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    stub.url = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield stub
    finally:
        server.shutdown()
        server.server_close()
