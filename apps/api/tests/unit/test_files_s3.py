"""The S3 adapter (``mocked``, FILE-01, FILE-02, FILE-03, FILE-07, FILE-09, T-32): Signature Version 4 against the
worked examples of AWS's documentation (read 2026-12-22 in the Amazon S3 developer guide, "Authenticating Requests:
Using Query Parameters" and "Signature Calculations for the Authorization Header: Transferring Payload in a Single
Chunk"), and the store's operations against a loopback stub that checks each signature itself (tests/files_s3_stub.py).
No store is contacted."""

from __future__ import annotations

import gzip
import hashlib
import logging
import tracemalloc
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from app.kernel.errors import DependencyUnavailableError, ProviderRejectedError
from app.modules.files.adapters import s3, sigv4
from app.modules.files.adapters.s3 import S3FileStore
from app.modules.files.domain import safe_disposition
from app.modules.files.ports import ObjectChangedError, ObjectMissingError, ObjectTooLargeError
from tests.deadlines import AMPLE_SECONDS, StandingClock, socket_waits
from tests.files_s3_stub import ACCESS_KEY, BUCKET, REGION, SECRET_KEY, Fault, S3Stub, StoredObject, s3_stub
from tests.frozen_clock import FrozenClock

# -- AWS's worked examples ---------------------------------------------------------------------------------------------

AWS_NOW = datetime(2013, 5, 24, tzinfo=UTC)
AWS_HOST = "examplebucket.s3.amazonaws.com"
EMPTY = hashlib.sha256(b"").hexdigest()


def test_the_presigned_get_of_awss_example() -> None:
    url = sigv4.presigned_url(
        "GET",
        f"https://{AWS_HOST}",
        "/test.txt",
        params={},
        headers={},
        access_key=ACCESS_KEY,
        secret_key=SECRET_KEY,
        region="us-east-1",
        now=AWS_NOW,
        expires_in=86400,
    )
    assert url == (
        f"https://{AWS_HOST}/test.txt?X-Amz-Algorithm=AWS4-HMAC-SHA256"
        "&X-Amz-Credential=AKIAIOSFODNN7EXAMPLE%2F20130524%2Fus-east-1%2Fs3%2Faws4_request"
        "&X-Amz-Date=20130524T000000Z&X-Amz-Expires=86400&X-Amz-SignedHeaders=host"
        "&X-Amz-Signature=aeeed9bbccd4d02ee5c0109b86d86835f995330da4c265957d157751f604d404"
    )


@pytest.mark.parametrize(
    ("method", "path", "params", "headers", "payload", "signature"),
    [
        (
            "GET",
            "/test.txt",
            {},
            {"range": "bytes=0-9"},
            EMPTY,
            "f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41",
        ),
        (
            "PUT",
            "/test%24file.text",
            {},
            {"date": "Fri, 24 May 2013 00:00:00 GMT", "x-amz-storage-class": "REDUCED_REDUNDANCY"},
            hashlib.sha256(b"Welcome to Amazon S3.").hexdigest(),
            "98ad721746da40c64f1a55b78f14c238d841ea1380cd77a1b5971af0ece108bd",
        ),
        ("GET", "/", {"lifecycle": ""}, {}, EMPTY, "fea454ca298b7da1c68078a5d1bdbfbbe0d65c699e0f91ac7a200a0136783543"),
        (
            "GET",
            "/",
            {"max-keys": "2", "prefix": "J"},
            {},
            EMPTY,
            "34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7",
        ),
    ],
    ids=["get-object", "put-object", "get-bucket-lifecycle", "list-objects"],
)
def test_the_authorization_header_of_awss_examples(
    method: str, path: str, params: dict[str, str], headers: dict[str, str], payload: str, signature: str
) -> None:
    signed = sigv4.signed_headers(
        method,
        AWS_HOST,
        path,
        params=params,
        headers=headers,
        payload_hash=payload,
        access_key=ACCESS_KEY,
        secret_key=SECRET_KEY,
        region="us-east-1",
        now=AWS_NOW,
    )
    assert signed["authorization"].endswith(f"Signature={signature}")
    assert signed["authorization"].startswith(
        "AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request,SignedHeaders="
    )
    assert signed["x-amz-content-sha256"] == payload
    assert signed["x-amz-date"] == "20130524T000000Z"


def test_uri_encoding_keeps_only_the_unreserved_characters() -> None:
    """AWS's UriEncode: everything but A-Z a-z 0-9 - . _ ~ is %XX in upper case; / too, outside an object key."""
    assert sigv4.uri_encode("a b+c=d/e~f_g.h-i", encode_slash=True) == "a%20b%2Bc%3Dd%2Fe~f_g.h-i"
    assert sigv4.uri_encode("photos/Jan/é.jpg", encode_slash=False) == "photos/Jan/%C3%A9.jpg"


# -- Against the stub --------------------------------------------------------------------------------------------------

KEY = "files/user/6f1c/9a2b/0123456789abcdef0123456789abcdef"
SOURCE = "staging/user/6f1c/9a2b"
# How long an answer that is to come too late is held back: longer than any stall of a machine.
LATE_SECONDS = 30.0


_OPENED: list[S3FileStore] = []


@pytest.fixture
def stub() -> Iterator[S3Stub]:
    with s3_stub() as found:
        yield found
    while _OPENED:
        _OPENED.pop().close()


def store(stub: S3Stub, **overrides: object) -> S3FileStore:
    values: dict[str, object] = {
        "endpoint": stub.url,
        "region": REGION,
        "bucket": BUCKET,
        "access_key_id": ACCESS_KEY,
        "secret_access_key": SECRET_KEY,
        "clock": FrozenClock(datetime.now(UTC)),
        "timeout_seconds": AMPLE_SECONDS,
        "read_timeout_seconds": AMPLE_SECONDS,
        "sleep": lambda seconds: None,
    }
    _OPENED.append(S3FileStore(**{**values, **overrides}))  # type: ignore[arg-type]
    return _OPENED[-1]


def put(url: str, data: bytes, headers: dict[str, str]) -> httpx.Response:
    """What a browser does with an upload address: the headers given, and the length it computes itself."""
    return httpx.put(url, content=data, headers=headers, timeout=AMPLE_SECONDS)


def test_an_upload_address_takes_exactly_the_declared_bytes_and_type(stub: S3Stub) -> None:
    """FILE-02: path-style, with content-length and content-type signed."""
    files = store(stub)
    signed = files.upload_url(SOURCE, media_type="application/pdf", size=5, expires_in=600)
    assert signed.method == "PUT"
    assert dict(signed.headers) == {"Content-Type": "application/pdf"}
    split = urlsplit(signed.url)
    assert split.path == f"/{BUCKET}/{SOURCE}"
    query = parse_qs(split.query)
    assert query["X-Amz-SignedHeaders"] == ["content-length;content-type;host"]
    assert query["X-Amz-Expires"] == ["600"]
    assert put(signed.url, b"%PDF-", dict(signed.headers)).status_code == 200
    assert stub.objects[SOURCE].data == b"%PDF-"
    for data, headers in ((b"%PDF-1.7 more", dict(signed.headers)), (b"%PDF-", {"Content-Type": "text/plain"})):
        assert put(signed.url, data, headers).status_code == 403
    assert stub.objects[SOURCE].data == b"%PDF-"


def test_an_expired_upload_address_takes_nothing(stub: S3Stub) -> None:
    """FILE-02, T-32: an expired link."""
    files = store(stub, clock=FrozenClock(datetime.now(UTC) - timedelta(seconds=601)))
    signed = files.upload_url(SOURCE, media_type="text/plain", size=2, expires_in=600)
    assert put(signed.url, b"hi", dict(signed.headers)).status_code == 403
    assert signed.expires_at < datetime.now(UTC)


def test_a_download_address_downloads_and_never_displays(stub: S3Stub) -> None:
    """FILE-07: attachment, a safe name and a neutral type, whatever was uploaded."""
    stub.objects[KEY] = StoredObject(b"<script>alert(1)</script>", "text/html")
    signed = store(stub).download_url(KEY, disposition=safe_disposition("page.html"), expires_in=60)
    answered = httpx.get(signed.url, timeout=AMPLE_SECONDS)
    assert (answered.status_code, answered.content) == (200, b"<script>alert(1)</script>")
    assert answered.headers["content-type"] == "application/octet-stream"
    assert answered.headers["content-disposition"] == "attachment; filename=\"page.html\"; filename*=UTF-8''page.html"
    # The response overrides are signed: changing them breaks the address.
    assert httpx.get(signed.url.replace("octet-stream", "html"), timeout=AMPLE_SECONDS).status_code == 403


def test_the_kept_copy_is_a_download_even_where_an_address_cannot_say_so(stub: S3Stub) -> None:
    """FILE-07: not every store follows ``response-content-disposition``, so the object itself says attachment."""
    stub.overrides = False
    files = store(stub)
    stub.objects[SOURCE] = StoredObject(b"<script>alert(1)</script>", "text/html")
    files.copy(SOURCE, KEY, etag=stub.objects[SOURCE].etag, media_type="application/octet-stream")
    signed = files.download_url(KEY, disposition=safe_disposition("page.html"), expires_in=60)
    answered = httpx.get(signed.url, timeout=AMPLE_SECONDS)
    assert answered.headers["content-disposition"] == "attachment"  # no name: that stays in the signed address
    assert answered.headers["content-type"] == "application/octet-stream"
    assert files.served_disposition(signed) == "attachment"


def test_a_download_address_is_followed_as_a_browser_follows_it(stub: S3Stub) -> None:
    files = store(stub)
    stub.objects[KEY] = StoredObject(b"text", "text/plain")
    signed = files.download_url(KEY, disposition=safe_disposition("a.txt"), expires_in=60)
    assert files.served_disposition(signed) == "attachment; filename=\"a.txt\"; filename*=UTF-8''a.txt"
    assert "authorization" not in stub.requests[-1][2]
    del stub.objects[KEY]
    with pytest.raises(ObjectMissingError):
        files.served_disposition(signed)


def test_without_list_bucket_a_missing_object_points_to_the_keys_permissions(stub: S3Stub) -> None:
    """AWS answers 403 for a missing object to a key without s3:ListBucket. That is no proof that it is gone."""
    stub.list_bucket = False
    files = store(stub)
    for call in (
        lambda: files.stat(KEY),
        lambda: files.read(KEY, limit=10),
        lambda: files.copy(SOURCE, KEY, etag='"0"', media_type="text/plain"),
    ):
        with pytest.raises(ProviderRejectedError) as refused:
            call()
        assert "permissions" in str(refused.value)
        assert "s3:ListBucket" in str(refused.value)


def test_stat_reads_size_etag_and_type_and_a_missing_object_is_none(stub: S3Stub) -> None:
    files = store(stub)
    assert files.stat(KEY) is None
    stub.objects[KEY] = StoredObject(b"abc", "text/plain")
    info = files.stat(KEY)
    assert info is not None
    assert (info.size, info.etag, info.media_type) == (3, stub.objects[KEY].etag, "text/plain")


def test_copy_takes_exactly_the_object_whose_etag_was_read(stub: S3Stub) -> None:
    """FILE-03: the copy is conditional on the ETag."""
    files = store(stub)
    stub.objects[SOURCE] = StoredObject(b"first", "text/plain")
    etag = stub.objects[SOURCE].etag
    files.copy(SOURCE, KEY, etag=etag, media_type="text/plain")
    assert stub.objects[KEY].data == b"first"
    stub.objects[SOURCE] = StoredObject(b"other", "text/plain")
    with pytest.raises(ObjectChangedError):
        files.copy(SOURCE, f"{KEY}0", etag=etag, media_type="text/plain")
    assert f"{KEY}0" not in stub.objects
    with pytest.raises(ObjectMissingError):
        files.copy("staging/user/6f1c/none", f"{KEY}1", etag=etag, media_type="text/plain")


def test_the_copy_carries_the_checked_type_and_no_other_header_of_the_upload(stub: S3Stub) -> None:
    """FILE-03, FILE-07: what an uploader added beyond the signed headers does not reach the file that is kept."""
    files = store(stub)
    upload = files.upload_url(SOURCE, media_type="text/plain", size=5, expires_in=600)
    headers = {**dict(upload.headers), "Content-Encoding": "gzip"}
    assert httpx.put(upload.url, content=b"hello", headers=headers, timeout=AMPLE_SECONDS).status_code == 200
    assert stub.objects[SOURCE].content_encoding == "gzip"
    files.copy(SOURCE, KEY, etag=stub.objects[SOURCE].etag, media_type="text/plain")
    assert (stub.objects[KEY].media_type, stub.objects[KEY].content_encoding) == ("text/plain", None)


def test_a_copy_that_fails_inside_a_200_answer_is_an_error(stub: S3Stub) -> None:
    """CopyObject can answer 200 with an XML error in the body."""
    stub.objects[SOURCE] = StoredObject(b"first", "text/plain")
    stub.faults.append(Fault("PUT", code="InternalError", body_in_200=True, times=9))
    with pytest.raises(DependencyUnavailableError):
        store(stub).copy(SOURCE, KEY, etag=stub.objects[SOURCE].etag, media_type="text/plain")
    assert KEY not in stub.objects


@pytest.mark.parametrize("answer", [b"", b"<html>a proxy's own page</html>"], ids=["empty", "another answer"])
def test_a_copy_counts_only_when_the_answer_says_it_was_made(stub: S3Stub, answer: bytes) -> None:
    stub.objects[SOURCE] = StoredObject(b"first", "text/plain")
    stub.faults.append(Fault("PUT", status=200, body=answer, times=9))
    with pytest.raises(DependencyUnavailableError):
        store(stub).copy(SOURCE, KEY, etag=stub.objects[SOURCE].etag, media_type="text/plain")


@pytest.mark.parametrize(("method", "status"), [("GET", 403), ("PUT", 200)], ids=["an error", "a copy's answer"])
def test_an_answer_of_the_store_is_never_unpacked_and_never_read_without_end(
    stub: S3Stub, method: str, status: int
) -> None:
    """A few hundred kilobytes that a Content-Encoding would make a hundred megabytes of stay as they are, and no
    more of them is kept than an answer needs."""
    bomb = gzip.compress(b"<CopyObjectResult>" + b" " * 100_000_000)
    stub.objects[SOURCE] = StoredObject(b"first", "text/plain")
    stub.faults.append(Fault(method, status=status, body=bomb, headers={"Content-Encoding": "gzip"}, times=9))
    files = store(stub)

    def call() -> None:
        if method == "GET":
            files.read(SOURCE, limit=100)
        else:
            files.copy(SOURCE, KEY, etag=stub.objects[SOURCE].etag, media_type="text/plain")

    tracemalloc.start()
    try:
        with pytest.raises((ProviderRejectedError, DependencyUnavailableError)):
            call()
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 5_000_000


@pytest.mark.parametrize(("method", "status"), [("DELETE", 403), ("PUT", 200)], ids=["an error", "a copy's answer"])
def test_an_answer_that_trickles_is_given_up_on_at_the_deadline(
    stub: S3Stub, method: str, status: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A timeout between two bytes never passes; the deadline of the call does. The adapter's clock moves only as the
    answer is taken: each byte of it "takes" 25 of the call's 60 seconds, so the third is the last one."""
    clock = StandingClock()
    monkeypatch.setattr(s3, "time", clock)
    iter_raw = httpx.Response.iter_raw
    taken: list[bytes] = []

    def byte_by_byte(response: httpx.Response, chunk_size: int | None = None) -> Iterator[bytes]:
        for byte in iter_raw(response, chunk_size=1):
            clock.advance(25)
            taken.append(byte)
            yield byte

    monkeypatch.setattr(httpx.Response, "iter_raw", byte_by_byte)
    stub.objects[SOURCE] = StoredObject(b"first", "text/plain")
    answer = b"<CopyObjectResult></CopyObjectResult>"
    stub.faults.append(Fault(method, status=status, body=answer, drip=0.1, times=9))
    files = store(stub, timeout_seconds=60, read_timeout_seconds=60)
    etag = stub.objects[SOURCE].etag

    def call() -> None:
        if method == "DELETE":
            files.delete(SOURCE)
        else:
            files.copy(SOURCE, KEY, etag=etag, media_type="text/plain")

    with pytest.raises(DependencyUnavailableError):
        call()
    assert b"".join(taken) == answer[:3]


def test_read_returns_the_bytes_up_to_the_limit(stub: S3Stub) -> None:
    files = store(stub)
    stub.objects[KEY] = StoredObject(b"0123456789", "text/plain")
    assert files.read(KEY, limit=10) == b"0123456789"
    with pytest.raises(ObjectTooLargeError):
        files.read(KEY, limit=9)
    with pytest.raises(ObjectMissingError):
        files.read(f"{KEY}0", limit=10)


def test_write_and_delete(stub: S3Stub) -> None:
    files = store(stub)
    files.write(KEY, b"probe", media_type="text/plain")
    assert stub.objects[KEY].data == b"probe"
    files.delete(KEY)
    assert KEY not in stub.objects
    files.delete(KEY)  # one that is already gone is deleted


@pytest.mark.parametrize("method", ["DELETE", "GET"])
def test_a_404_that_names_no_missing_key_is_not_taken_for_gone(stub: S3Stub, method: str) -> None:
    """FILE-08: a store says which key is missing (NoSuchKey), and deleting a missing one succeeds. A bare 404 comes
    from somewhere else (an endpoint with the wrong path, a proxy): taken for gone, the queue would forget the object
    and it would stay in the bucket."""
    files = store(stub)
    stub.objects[KEY] = StoredObject(b"kept", "text/plain")
    stub.faults.append(Fault(method, status=404, code=None))
    with pytest.raises(ProviderRejectedError):
        files.delete(KEY) if method == "DELETE" else files.read(KEY, limit=10)
    assert stub.objects[KEY].data == b"kept"


@pytest.mark.parametrize(
    ("fault", "error"),
    [
        (Fault("GET", status=503, code="SlowDown", times=9), DependencyUnavailableError),
        (Fault("GET", status=500, code=None, times=9), DependencyUnavailableError),
        (Fault("GET", status=403, code="AccessDenied"), ProviderRejectedError),
        (Fault("GET", status=404, code="NoSuchBucket"), ProviderRejectedError),
        (Fault("GET", status=301, code="PermanentRedirect"), ProviderRejectedError),
    ],
    ids=["slow-down", "not-xml", "access-denied", "no-bucket", "redirect"],
)
def test_the_stores_errors_become_the_kernels_without_keys_or_addresses(
    stub: S3Stub, caplog: pytest.LogCaptureFixture, fault: Fault, error: type[Exception]
) -> None:
    """FILE-09: XML errors, and answers that are not XML."""
    stub.objects[KEY] = StoredObject(b"secret content", "text/plain")
    stub.faults.append(fault)
    with caplog.at_level(logging.DEBUG), pytest.raises(error) as raised:
        store(stub).read(KEY, limit=100)
    # By the adapter's own name, which a copy that renames the package keeps right.
    logged = "\n".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records if r.name == S3FileStore.__module__)
    assert logged, "the refusal is logged: without a record the lines below would hold of anything"
    for secret in (KEY, stub.url, "secret content", SECRET_KEY, "X-Amz-Signature"):
        assert secret not in logged
        assert secret not in str(raised.value)


def test_a_transient_error_is_retried_within_the_deadline(stub: S3Stub) -> None:
    stub.objects[KEY] = StoredObject(b"abc", "text/plain")
    stub.faults.append(Fault("GET", status=500, times=2))
    assert store(stub).read(KEY, limit=10) == b"abc"
    assert [method for method, _, _ in stub.requests] == ["GET", "GET", "GET"]


def test_a_clock_that_is_off_is_reported_as_such(stub: S3Stub) -> None:
    """The store answers RequestTimeTooSkewed: an operator has to act, and nothing is retried."""
    stub.objects[KEY] = StoredObject(b"abc", "text/plain")
    files = store(stub, clock=FrozenClock(datetime.now(UTC) - timedelta(hours=1)))
    with pytest.raises(ProviderRejectedError, match="clock"):
        files.read(KEY, limit=10)
    assert len(stub.requests) == 1


def test_a_store_that_answers_slowly_is_given_up_on_at_the_deadline(
    stub: S3Stub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The answer comes long after the call's time, and nothing is waited for longer than that time. The first attempt
    uses it all up, so there is no second one."""
    waits = socket_waits(monkeypatch)
    sleeps: list[float] = []
    stub.faults.append(Fault("HEAD", status=0, delay=LATE_SECONDS, times=9))

    with pytest.raises(DependencyUnavailableError):
        store(stub, timeout_seconds=0.3, sleep=sleeps.append).stat(KEY)

    assert waits
    assert round(max(waits), 6) <= 0.3
    assert sleeps == []


def test_a_store_that_cannot_be_reached_is_unavailable() -> None:
    files = S3FileStore(
        endpoint="http://127.0.0.1:1",
        region=REGION,
        bucket=BUCKET,
        access_key_id=ACCESS_KEY,
        secret_access_key=SECRET_KEY,
        clock=FrozenClock(datetime.now(UTC)),
        timeout_seconds=1.0,
        read_timeout_seconds=1.0,
        sleep=lambda seconds: None,
    )
    with pytest.raises(DependencyUnavailableError):
        files.delete(KEY)


def test_an_endpoint_with_a_path_keeps_it_in_the_signed_path(stub: S3Stub) -> None:
    """Some stores serve S3 under a path (Supabase Storage's endpoint ends in /storage/v1/s3)."""
    files = store(stub, endpoint=f"{stub.url}/storage/v1/s3")
    signed = files.upload_url(SOURCE, media_type="text/plain", size=1, expires_in=60)
    assert urlsplit(signed.url).path == f"/storage/v1/s3/{BUCKET}/{SOURCE}"


@pytest.mark.parametrize("endpoint", ["http://files.example.com", "http://10.0.0.2:9000"])
def test_the_store_sends_nothing_in_the_clear_to_another_machine(stub: S3Stub, endpoint: str) -> None:
    """The settings of an application refuse such an endpoint; the adapter refuses it too, for one that has its own."""
    with pytest.raises(ValueError, match="https"):
        store(stub, endpoint=endpoint)


def test_a_store_on_this_machine_is_not_reached_through_the_environments_proxy(
    stub: S3Stub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FILE-09: an ``http`` endpoint is this machine's. Through a proxy a file's bytes and its signed addresses would
    leave it in clear text."""
    with s3_stub() as proxy:  # another server: whatever reaches it went through the proxy the environment names
        for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
            monkeypatch.setenv(name, proxy.url)
        for name in ("NO_PROXY", "no_proxy"):
            monkeypatch.delenv(name, raising=False)
        files = store(stub)
        files.write(KEY, b"a file's bytes", media_type="text/plain")
        assert files.read(KEY, limit=100) == b"a file's bytes"
        assert (
            files.served_disposition(files.download_url(KEY, disposition="attachment", expires_in=60)) == "attachment"
        )
    assert proxy.requests == []


@pytest.mark.parametrize(("endpoint", "read"), [("https://s3.example.com", True), ("http://127.0.0.1:9000", False)])
def test_only_an_https_endpoint_reads_the_environments_proxy(stub: S3Stub, endpoint: str, read: bool) -> None:
    """An ``https`` endpoint keeps the operator's proxy, which can only tunnel it."""
    assert store(stub, endpoint=endpoint)._client.trust_env is read
