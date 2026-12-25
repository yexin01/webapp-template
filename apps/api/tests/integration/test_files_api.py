"""Files over HTTP, from the declaration to the download, and what deletion leaves behind (FILE-01 to FILE-09, T-31,
T-32). The store is the real one of ``mock``, in a folder of the test's own; ``sandbox`` is the S3 adapter against a
stub on the loopback address (``mocked``)."""

from __future__ import annotations

import logging
import subprocess
import threading
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
import psycopg
import pytest

from app.kernel.errors import ConflictError, DependencyUnavailableError, NotFoundError, ProviderRejectedError
from app.kernel.tenancy import Role
from app.modules.files import service as service_module
from app.modules.files.adapters.local import LocalFileStore
from app.modules.files.adapters.repository import PgFileRepository
from app.modules.files.domain import ObjectInfo
from app.modules.files.ports import ObjectMissingError
from app.modules.identity.domain import ExternalMembership
from tests.claim_plans import only_nested_loops
from tests.conftest import Harness, superuser_query
from tests.deadlines import StandingClock
from tests.files_documents import pdf
from tests.files_s3_stub import ACCESS_KEY, BUCKET, REGION, SECRET_KEY, Fault, S3Stub, s3_stub

pytestmark = pytest.mark.db

CRON_SECRET = "cron-secret-test_only-0123456789abcdef0123"  # test-only value
ACME = "org_acme"
OTHER = "org_other"
FILES = "/api/v1/files"
ORG_FILES = f"/api/v1/orgs/{ACME}/files"
TEXT = b"Quarterly plan.\nShip the files pack."


@pytest.fixture(name="new_harness")
def new_harness_fixture(make_harness: Callable[..., Harness], tmp_path: Path) -> Callable[..., Harness]:
    def factory(settings_overrides: dict[str, Any] | None = None, **overrides: Any) -> Harness:
        settings = {
            "cron_secret": CRON_SECRET,
            "files_local_dir": str(tmp_path / "store"),
            "job_min_spacing_seconds": 0,  # tests run the sweep again at once
        }
        h = make_harness(settings_overrides={**settings, **(settings_overrides or {})}, **overrides)
        h.clock.current = datetime.now(UTC)  # the database reads real time, and addresses are compared with both
        return h

    return factory


@pytest.fixture(name="h")
def h_fixture(new_harness: Callable[..., Harness]) -> Harness:
    return new_harness()


@pytest.fixture(name="alice")
def alice_fixture(h: Harness) -> dict[str, str]:
    return h.login("user_alice")


@pytest.fixture(name="acme")
def acme_fixture(h: Harness) -> dict[str, dict[str, str]]:
    """Alice administers Acme and Bob is a member of it; Carol belongs to another organization."""
    h.directory.set("user_alice", [ExternalMembership(ACME, Role.ADMIN)])
    h.directory.set("user_bob", [ExternalMembership(ACME, Role.MEMBER)])
    h.directory.set("user_carol", [ExternalMembership(OTHER, Role.ADMIN)])
    people = {name: h.login(f"user_{name}") for name in ("alice", "bob", "carol")}
    for headers in (people["alice"], people["bob"]):
        assert h.client.get(ORG_FILES, headers=headers).status_code == 200
    return people


# -- Helpers -------------------------------------------------------------------------------------------------------


def declare(
    h: Harness,
    headers: dict[str, str],
    *,
    base: str = FILES,
    name: str = "plan.txt",
    media_type: str = "text/plain",
    content: bytes = TEXT,
) -> dict[str, Any]:
    r = h.client.post(base, json={"name": name, "media_type": media_type, "size_bytes": len(content)}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def send(h: Harness, upload: dict[str, Any], content: bytes, **changed: str) -> httpx.Response:
    """The browser's own request to the local store: the address carries the permission, and there is no session."""
    address = urlsplit(upload["url"])
    return h.client.put(f"{address.path}?{address.query}", content=content, headers={**upload["headers"], **changed})


def follow(h: Harness, url: str) -> httpx.Response:
    address = urlsplit(url)
    return h.client.get(f"{address.path}?{address.query}")


def put_file(
    h: Harness,
    headers: dict[str, str],
    *,
    base: str = FILES,
    name: str = "plan.txt",
    media_type: str = "text/plain",
    content: bytes = TEXT,
) -> dict[str, Any]:
    """Declare, send and complete; the text is read after the response."""
    created = declare(h, headers, base=base, name=name, media_type=media_type, content=content)
    assert send(h, created["upload"], content).status_code == 200
    r = h.client.post(f"{base}/{created['file']['id']}/complete", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def status_of(h: Harness, headers: dict[str, str], file_id: str, base: str = FILES) -> tuple[str, str | None]:
    body = h.client.get(f"{base}/{file_id}", headers=headers).json()
    return body["status"], body["code"]


def stored(tmp_path: Path) -> list[str]:
    """The keys of the objects in the local store."""
    root = tmp_path / "store" / "objects"
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


def key_of(h: Harness, file_id: str) -> str:
    return superuser_query(h.database_url, "SELECT object_key FROM app.files WHERE id = %s", (file_id,))[0][0]


def queued(h: Harness) -> list[str]:
    return [r[0] for r in superuser_query(h.database_url, "SELECT object_key FROM app.file_deletions ORDER BY 1")]


def events(h: Harness, event_type: str) -> list[dict[str, Any]]:
    rows = superuser_query(
        h.database_url, "SELECT payload FROM app.outbox WHERE event_type = %s ORDER BY occurred_at", (event_type,)
    )
    return [row[0] for row in rows]


def logged(caplog: pytest.LogCaptureFixture) -> set[str]:
    return {record.getMessage() for record in caplog.records}


def count(h: Harness, table: str) -> int:
    return int(superuser_query(h.database_url, f"SELECT count(*) FROM app.{table}")[0][0])


def run_job(h: Harness, name: str) -> dict[str, Any]:
    r = h.client.get(f"/api/v1/jobs/{name}", headers={"Authorization": f"Bearer {CRON_SECRET}"})
    assert r.status_code == 200, r.text
    return r.json()["summary"]


def sweep_everything_queued(h: Harness) -> dict[str, Any]:
    """The sweep as it runs once every queued deletion is due (they wait for upload addresses to expire)."""
    superuser_query(h.database_url, "UPDATE app.file_deletions SET not_before = now()")
    return run_job(h, "sweep-files")


# -- The three steps -----------------------------------------------------------------------------------------------


def test_bytes_go_to_the_store_and_the_text_is_read_after_the_response(
    h: Harness, alice: dict[str, str], tmp_path: Path
) -> None:
    """FILE-01 to FILE-03, FILE-06, FILE-07, FILE-09: the declaration answers a signed address, the bytes go there,
    the completion records them, the outbox handler reads their text, the download is an attachment of a neutral
    type, and the events carry identifiers only."""
    created = declare(h, alice)
    file_id = created["file"]["id"]
    assert created["file"]["status"] == "pending"
    upload = created["upload"]
    assert upload["method"] == "PUT"
    assert upload["url"].startswith("http://localhost:3000/api/v1/file-store?token=")
    assert datetime.fromisoformat(upload["expires_at"]) <= h.clock.now() + timedelta(seconds=600)

    assert send(h, upload, TEXT).status_code == 200
    completed = h.client.post(f"{FILES}/{file_id}/complete", headers=alice)
    assert completed.status_code == 200
    assert completed.json()["status"] == "processing"

    ready = h.client.get(f"{FILES}/{file_id}", headers=alice).json()
    assert (ready["status"], ready["code"], ready["detected_type"]) == ("ready", None, "text/plain")
    assert ready["characters"] == len(TEXT)
    text = h.client.get(f"{FILES}/{file_id}/text", headers=alice)
    assert text.status_code == 200
    assert text.json() == {"items": [{"position": 1, "label": "Document", "text": TEXT.decode()}], "next_cursor": None}

    link = h.client.post(f"{FILES}/{file_id}/download", headers=alice)
    assert link.status_code == 200
    got = follow(h, link.json()["url"])
    assert got.status_code == 200
    assert got.content == TEXT
    assert got.headers["content-type"] == "application/octet-stream"
    assert got.headers["content-disposition"] == "attachment; filename=\"plan.txt\"; filename*=UTF-8''plan.txt"
    assert got.headers["x-content-type-options"] == "nosniff"

    # Only the checked copy is left; the object the address wrote went with the completion.
    assert stored(tmp_path) == [key_of(h, file_id)]
    assert stored(tmp_path)[0].startswith("files/user/")
    for event_type in ("files.uploaded", "files.file_ready"):
        [payload] = events(h, event_type)
        assert set(payload) == {"file_id", "user_id", "org_id"}
        assert payload["file_id"] == file_id
        assert payload["org_id"] is None
    # One pass after the completion's response ran the whole chain: a subscriber of files.file_ready needs no job.
    assert [row["status"] for row in outbox_of(h, "files.file_ready")] == ["processed"]


def test_completing_twice_is_one_completion(h: Harness, alice: dict[str, str]) -> None:
    """FILE-03: finished twice."""
    file = put_file(h, alice)
    again = h.client.post(f"{FILES}/{file['id']}/complete", headers=alice)
    assert again.status_code == 200
    assert again.json()["status"] == "ready"
    assert len(events(h, "files.uploaded")) == 1
    assert len(events(h, "files.file_ready")) == 1
    assert count(h, "file_parts") == 1


def test_an_upload_address_that_is_still_valid_cannot_change_a_completed_file(
    h: Harness, alice: dict[str, str], tmp_path: Path
) -> None:
    """FILE-03, T-32: the address writes a staging key, so what it writes later is not the file; the sweep removes it
    once the address has expired."""
    created = declare(h, alice)
    file_id = created["file"]["id"]
    assert send(h, created["upload"], TEXT).status_code == 200
    assert h.client.post(f"{FILES}/{file_id}/complete", headers=alice).status_code == 200

    assert send(h, created["upload"], TEXT.upper()).status_code == 200  # the store takes it, under the staging key
    link = h.client.post(f"{FILES}/{file_id}/download", headers=alice).json()
    assert follow(h, link["url"]).content == TEXT
    assert h.client.get(f"{FILES}/{file_id}/text", headers=alice).json()["items"][0]["text"] == TEXT.decode()
    assert len(stored(tmp_path)) == 2

    assert sweep_everything_queued(h)["objects_deleted"] >= 1
    assert stored(tmp_path) == [key_of(h, file_id)]


def test_an_object_replaced_between_the_check_and_the_copy_is_not_taken(
    h: Harness, alice: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FILE-03: the copy takes only the object whose ETag was checked. The next completion takes what is there then,
    and nothing that the refused one queued can delete it."""
    created = declare(h, alice)
    file_id = created["file"]["id"]
    assert send(h, created["upload"], TEXT).status_code == 200
    check = LocalFileStore.stat

    def check_then_replace(store: LocalFileStore, key: str) -> ObjectInfo | None:
        info = check(store, key)
        if key.startswith("staging/"):
            store.write(key, TEXT.upper(), media_type="text/plain")
        return info

    with monkeypatch.context() as patch:
        patch.setattr(LocalFileStore, "stat", check_then_replace)
        refused = h.client.post(f"{FILES}/{file_id}/complete", headers=alice)
    assert refused.status_code == 409
    assert status_of(h, alice, file_id) == ("pending", None)
    assert [k for k in stored(tmp_path) if k.startswith("files/")] == []

    assert h.client.post(f"{FILES}/{file_id}/complete", headers=alice).status_code == 200
    assert status_of(h, alice, file_id) == ("ready", None)
    sweep_everything_queued(h)
    link = h.client.post(f"{FILES}/{file_id}/download", headers=alice).json()
    assert follow(h, link["url"]).content == TEXT.upper()


def after_the_copy(monkeypatch: pytest.MonkeyPatch, happens: Callable[[], object]) -> None:
    """Run ``happens`` between a completion's copy and the transaction that would keep it."""
    copy = LocalFileStore.copy

    def copy_then(store: LocalFileStore, source: str, target: str, *, etag: str, media_type: str) -> None:
        copy(store, source, target, etag=etag, media_type=media_type)
        happens()

    monkeypatch.setattr(LocalFileStore, "copy", copy_then)


def kept(tmp_path: Path) -> list[str]:
    return [key for key in stored(tmp_path) if key.startswith("files/")]


def test_two_completions_at_once_are_one(
    h: Harness, alice: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FILE-03: both have copied before either commits. One row, one event, and one object stays."""
    created = declare(h, alice)
    file_id = UUID(created["file"]["id"])
    assert send(h, created["upload"], TEXT).status_code == 200
    ctx = h.context("user_alice")
    both = threading.Barrier(2)
    after_the_copy(monkeypatch, lambda: both.wait(timeout=10))
    service = h.container.files.service
    outcomes: list[str] = []
    threads = [threading.Thread(target=lambda: outcomes.append(service.complete(ctx, file_id).status)) for _ in "ab"]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert outcomes == ["processing", "processing"]
    assert len(events(h, "files.uploaded")) == 1
    assert kept(tmp_path) == [key_of(h, str(file_id))]
    sweep_everything_queued(h)
    assert stored(tmp_path) == [key_of(h, str(file_id))]
    assert queued(h) == []


def test_a_delete_between_the_copy_and_the_commit_leaves_nothing(
    h: Harness, alice: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FILE-03, FILE-08: the completion answers that there is no file, and takes its copy with it."""
    created = declare(h, alice)
    file_id = UUID(created["file"]["id"])
    assert send(h, created["upload"], TEXT).status_code == 200
    ctx = h.context("user_alice")
    after_the_copy(monkeypatch, lambda: h.container.files.service.delete(ctx, file_id, "req"))
    assert h.client.post(f"{FILES}/{file_id}/complete", headers=alice).status_code == 404
    assert count(h, "files") == 0
    assert events(h, "files.uploaded") == []
    assert stored(tmp_path) == []
    sweep_everything_queued(h)
    assert queued(h) == []


def test_a_member_removed_during_the_completion_leaves_no_copy(
    h: Harness, acme: dict[str, dict[str, str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FILE-03, TEN-07: membership is read again, under a lock, in the transaction that would keep the file."""
    bob = acme["bob"]
    created = declare(h, bob, base=ORG_FILES)
    file_id = created["file"]["id"]
    assert send(h, created["upload"], TEXT).status_code == 200
    remove = (
        "DELETE FROM app.organization_memberships WHERE user_id = "
        "(SELECT id FROM app.users WHERE clerk_user_id = 'user_bob')"
    )
    after_the_copy(monkeypatch, lambda: superuser_query(h.database_url, remove))
    assert h.client.post(f"{ORG_FILES}/{file_id}/complete", headers=bob).status_code == 404
    assert superuser_query(h.database_url, "SELECT status FROM app.files")[0][0] == "pending"
    assert events(h, "files.uploaded") == []
    sweep_everything_queued(h)  # the key the copy went to was queued before the copy
    assert kept(tmp_path) == []


def test_a_completion_before_the_bytes_arrive_changes_nothing(h: Harness, alice: dict[str, str]) -> None:
    """FILE-03: completed before its bytes arrived, and after the address expired."""
    file_id = declare(h, alice)["file"]["id"]
    early = h.client.post(f"{FILES}/{file_id}/complete", headers=alice)
    assert early.status_code == 409
    assert "have not arrived" in early.json()["detail"]
    h.clock.advance(seconds=601)
    late = h.client.post(f"{FILES}/{file_id}/complete", headers=alice)
    assert late.status_code == 409
    assert "expired" in late.json()["detail"]
    assert status_of(h, alice, file_id) == ("pending", None)
    assert events(h, "files.uploaded") == []


@pytest.mark.parametrize(
    ("content", "media_type"),
    [(TEXT + b"!", "text/plain"), (TEXT, "text/html")],
    ids=["another size", "another type"],
)
def test_what_arrived_must_be_what_was_declared(
    h: Harness, alice: dict[str, str], tmp_path: Path, content: bytes, media_type: str
) -> None:
    """FILE-03: a store that took something else than the address was signed for does not get it accepted."""
    file_id = declare(h, alice)["file"]["id"]
    store = h.container.files.service._store
    store.write(key_of(h, file_id), content, media_type=media_type)
    r = h.client.post(f"{FILES}/{file_id}/complete", headers=alice)
    assert r.status_code == 409
    assert "not the declared file" in r.json()["detail"]
    assert stored(tmp_path) == []
    assert status_of(h, alice, file_id) == ("pending", None)


# -- The local store's route (mock) --------------------------------------------------------------------------------


def test_the_local_route_takes_only_what_its_address_was_signed_for(h: Harness, alice: dict[str, str]) -> None:
    """FILE-02: another type or size, a changed or another kind of token and an expired address are all refused."""
    upload = declare(h, alice)["upload"]
    address = urlsplit(upload["url"])
    target = f"{address.path}?{address.query}"
    assert send(h, upload, TEXT, **{"Content-Type": "text/html"}).status_code == 403
    assert send(h, upload, TEXT + b"!").status_code == 403
    assert send(h, upload, TEXT[:-1]).status_code == 403
    tampered = target[:-4] + ("0000" if not target.endswith("0000") else "1111")
    assert h.client.put(tampered, content=TEXT, headers=upload["headers"]).status_code == 403
    assert h.client.put(address.path, content=TEXT, headers=upload["headers"]).status_code == 403
    assert h.client.get(target).status_code == 403  # an upload address downloads nothing
    h.clock.advance(seconds=600)
    assert send(h, upload, TEXT).status_code == 403


def test_a_download_address_expires(h: Harness, alice: dict[str, str]) -> None:
    """FILE-07: the link works until it expires, and then not at all."""
    file = put_file(h, alice)
    link = h.client.post(f"{FILES}/{file['id']}/download", headers=alice).json()
    h.clock.advance(seconds=599)
    assert follow(h, link["url"]).status_code == 200
    h.clock.advance(seconds=1)
    assert follow(h, link["url"]).status_code == 403


def test_a_file_larger_than_todays_limit_is_still_downloaded_in_mock(new_harness: Callable[..., Harness]) -> None:
    """FILE-07: a lower FILES_MAX_BYTES bounds new uploads, not what is already kept."""
    content = b"x" * 4_000
    before = new_harness()
    file_id = put_file(before, before.login("user_alice"), content=content)["id"]
    h = new_harness(settings_overrides={"files_max_bytes": 1_024})
    link = h.client.post(f"{FILES}/{file_id}/download", headers=h.login("user_alice"))
    assert link.status_code == 200
    assert follow(h, link.json()["url"]).content == content


def test_the_body_limit_is_raised_for_uploads_only(new_harness: Callable[..., Harness]) -> None:
    """FILE-05: the local route takes up to FILES_MAX_BYTES, past the 1 MB that every other request has."""
    h = new_harness(settings_overrides={"files_max_bytes": 2_000_000})
    alice = h.login("user_alice")
    large = b"x" * 1_500_000
    upload = declare(h, alice, content=large)["upload"]
    assert send(h, upload, large).status_code == 200
    address = urlsplit(upload["url"])
    target = f"{address.path}?{address.query}"
    assert h.client.put(target, content=b"x" * 2_000_001, headers=upload["headers"]).status_code == 413
    assert h.client.post(address.path, content=large).status_code == 413
    assert h.client.post("/api/v1/projects", content=large, headers=alice).status_code == 413


# -- sandbox: the S3 adapter against a stub on the loopback address (mocked) ----------------------------------------


@pytest.fixture(name="stub")
def stub_fixture() -> Any:
    with s3_stub() as found:
        yield found


def sandbox(new_harness: Callable[..., Harness], stub: S3Stub) -> Harness:
    return new_harness(
        settings_overrides={
            "files_mode": "sandbox",
            "files_s3_endpoint": stub.url,
            "files_s3_region": REGION,
            "files_s3_bucket": BUCKET,
            "files_s3_access_key_id": ACCESS_KEY,
            "files_s3_secret_access_key": SECRET_KEY,
        }
    )


def test_in_sandbox_the_browser_talks_to_the_store_and_the_api_sees_no_file(
    new_harness: Callable[..., Harness], stub: S3Stub
) -> None:
    """FILE-01, FILE-02, FILE-07, FILE-08 (mocked): the addresses point at the store, which checks their signatures;
    the API has no upload route; deleting removes the object after the response."""
    h = sandbox(new_harness, stub)
    alice = h.login("user_alice")
    created = declare(h, alice)
    upload = created["upload"]
    assert upload["url"].startswith(f"{stub.url}/{BUCKET}/staging/user/")
    with httpx.Client(trust_env=False) as browser:
        assert browser.put(upload["url"], content=TEXT, headers=upload["headers"]).status_code == 200
        file_id = created["file"]["id"]
        assert h.client.post(f"{FILES}/{file_id}/complete", headers=alice).status_code == 200
        assert status_of(h, alice, file_id) == ("ready", None)
        link = h.client.post(f"{FILES}/{file_id}/download", headers=alice).json()
        got = browser.get(link["url"])
    assert got.content == TEXT
    assert got.headers["content-type"] == "application/octet-stream"
    assert got.headers["content-disposition"].startswith("attachment;")
    assert list(stub.objects) == [key_of(h, file_id)]
    kept = stub.objects[key_of(h, file_id)]  # as stored, for a store that answers what it stored
    assert (kept.media_type, kept.content_disposition) == ("application/octet-stream", "attachment")
    assert h.client.put("/api/v1/file-store?token=x", content=TEXT).status_code == 404

    assert h.client.delete(f"{FILES}/{file_id}", headers=alice).status_code == 204
    assert stub.objects == {}
    assert [k for k in queued(h) if k.startswith("files/")] == []  # the staging key waits for its address to expire


def test_a_key_without_list_bucket_is_named_and_nothing_is_taken_for_gone(
    new_harness: Callable[..., Harness], stub: S3Stub
) -> None:
    """FILE-03 (mocked): on AWS such a key gets 403 for bytes that have not arrived. The upload stays as it is."""
    stub.list_bucket = False
    h = sandbox(new_harness, stub)
    alice = h.login("user_alice")
    file_id = declare(h, alice)["file"]["id"]
    refused = h.client.post(f"{FILES}/{file_id}/complete", headers=alice)
    assert refused.status_code == 503
    assert "s3:ListBucket" in refused.json()["detail"]
    assert status_of(h, alice, file_id) == ("pending", None)


@pytest.mark.parametrize(
    "fault",
    [
        Fault("HEAD", status=403, code=None),
        Fault("HEAD", status=500),
        Fault("PUT", status=403, code="RequestTimeTooSkewed"),
    ],
    ids=["no access", "an outage", "a clock that is off"],
)
def test_a_store_that_fails_leaves_the_upload_to_be_completed_again(
    new_harness: Callable[..., Harness], stub: S3Stub, fault: Fault
) -> None:
    """FILE-03 (mocked): an outage, a refusal or a clock that is off answers 503 and changes nothing."""
    h = sandbox(new_harness, stub)
    alice = h.login("user_alice")
    created = declare(h, alice)
    with httpx.Client(trust_env=False) as browser:
        assert browser.put(created["upload"]["url"], content=TEXT, headers=created["upload"]["headers"]).is_success
    file_id = created["file"]["id"]
    fault.times = 3  # past the adapter's retries
    stub.faults.append(fault)
    r = h.client.post(f"{FILES}/{file_id}/complete", headers=alice)
    assert r.status_code == 503, r.text
    assert status_of(h, alice, file_id) == ("pending", None)
    assert events(h, "files.uploaded") == []
    stub.faults.clear()
    assert h.client.post(f"{FILES}/{file_id}/complete", headers=alice).status_code == 200
    assert status_of(h, alice, file_id) == ("ready", None)


# -- disabled -------------------------------------------------------------------------------------------------------


def test_disabled_refuses_what_needs_the_store_and_keeps_the_rest(
    new_harness: Callable[..., Harness], tmp_path: Path
) -> None:
    """FILE-01 (ENV-02): no address is signed and no byte moves; what was stored can still be listed, read and
    deleted, and its object waits in the queue for a store."""
    on = new_harness()
    alice = on.login("user_alice")
    ready = put_file(on, alice)
    pending = declare(on, alice)["file"]["id"]

    ready_key = key_of(on, ready["id"])
    assert on.client.get(FILES, headers=alice).json()["available"] is True

    off = new_harness(settings_overrides={"files_mode": "disabled"})
    alice = off.login("user_alice")
    body = {"name": "a.txt", "media_type": "text/plain", "size_bytes": 1}
    for r in (
        off.client.post(FILES, json=body, headers=alice),
        off.client.post(f"{FILES}/{pending}/complete", headers=alice),
        off.client.post(f"{FILES}/{ready['id']}/download", headers=alice),
    ):
        assert (r.status_code, r.json()["code"]) == (503, "NOT_CONFIGURED"), r.text
    listed = off.client.get(FILES, headers=alice).json()
    assert len(listed["items"]) == 2
    assert listed["available"] is False  # the page says so instead of offering an upload
    assert off.client.get(f"{FILES}/{ready['id']}/text", headers=alice).json()["items"]
    assert off.client.delete(f"{FILES}/{ready['id']}", headers=alice).status_code == 204
    assert ready_key in queued(off)
    summary = sweep_everything_queued(off)
    assert summary["objects_deleted"] == 0
    assert summary["objects_failed"] >= 1
    assert ready_key in queued(off)
    assert [e["status"] for e in outbox_of(off, "files.file_deleted")] == ["processed"]


def test_an_upload_still_to_be_read_waits_while_files_are_off_and_is_read_when_they_are_on(
    new_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A store that is turned off is not a file that cannot be read: nothing is tried, no attempt is counted and
    nobody is told the upload failed."""
    on = new_harness(settings_overrides={"outbox_max_attempts": 2})
    alice = on.login("user_alice")

    def down(store: LocalFileStore, key: str, *, limit: int) -> bytes:
        raise DependencyUnavailableError("down")

    with monkeypatch.context() as broken:
        broken.setattr(LocalFileStore, "read", down)
        file = put_file(on, alice)
    assert status_of(on, alice, file["id"]) == ("processing", None)

    off = new_harness(settings_overrides={"files_mode": "disabled", "outbox_max_attempts": 2})
    alice = off.login("user_alice")
    caplog.clear()
    for _ in range(3):
        off.clock.advance(seconds=3_700)
        run_job(off, "drain-outbox")
    assert status_of(off, alice, file["id"]) == ("processing", None)
    assert outbox_of(off, "files.uploaded") == [{"status": "pending", "attempts": 1}]
    assert "outbox_handler_failed" not in logged(caplog)

    again = new_harness(settings_overrides={"outbox_max_attempts": 2})
    alice = again.login("user_alice")
    again.clock.advance(seconds=4 * 3_700)
    run_job(again, "drain-outbox")
    assert status_of(again, alice, file["id"]) == ("ready", None)


def outbox_of(h: Harness, event_type: str) -> list[dict[str, Any]]:
    rows = superuser_query(
        h.database_url, "SELECT status, attempts FROM app.outbox WHERE event_type = %s", (event_type,)
    )
    return [{"status": status, "attempts": attempts} for status, attempts in rows]


# -- Extraction through the handler ---------------------------------------------------------------------------------


def test_a_pdf_without_a_text_layer_is_unsupported(h: Harness, alice: dict[str, str]) -> None:
    """FILE-06: a scanned PDF ends as unsupported with code no_text, and nothing says it is ready."""
    file = put_file(h, alice, name="scan.pdf", media_type="application/pdf", content=pdf(["", ""]))
    assert status_of(h, alice, file["id"]) == ("unsupported", "no_text")
    assert h.client.get(f"{FILES}/{file['id']}/text", headers=alice).json() == {"items": [], "next_cursor": None}
    assert events(h, "files.file_ready") == []


def test_the_handler_run_twice_changes_nothing(h: Harness, alice: dict[str, str]) -> None:
    """FILE-06: a redelivered files.uploaded finds the file finished."""
    put_file(h, alice)
    superuser_query(
        h.database_url,
        "UPDATE app.outbox SET status = 'pending', attempts = 0, available_at = now() - interval '1 minute', "
        "processed_at = NULL WHERE event_type = 'files.uploaded'",
    )
    assert run_job(h, "drain-outbox")["processed"] == 1
    assert [r["status"] for r in outbox_of(h, "files.uploaded")] == ["processed"]
    assert count(h, "file_parts") == 1
    assert len(events(h, "files.file_ready")) == 1


@pytest.mark.parametrize("when", ["before the handler runs", "while the handler reads"])
def test_a_file_deleted_around_its_extraction_leaves_no_text(
    h: Harness, alice: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, when: str
) -> None:
    """FILE-06, FILE-08: a delete between the upload and the handler, or while the file is being read."""

    def delete_the_file(file_id: UUID) -> None:
        superuser_query(h.database_url, "DELETE FROM app.files WHERE id = %s", (file_id,))

    if when == "before the handler runs":
        begin = PgFileRepository.begin_processing

        def delete_then_begin(repo: PgFileRepository, file_id: UUID) -> bool:
            delete_the_file(file_id)
            return begin(repo, file_id)

        monkeypatch.setattr(PgFileRepository, "begin_processing", delete_then_begin)
    else:
        read = LocalFileStore.read

        def read_then_delete(store: LocalFileStore, key: str, *, limit: int) -> bytes:
            data = read(store, key, limit=limit)
            delete_the_file(UUID(key.split("/")[3]))
            return data

        monkeypatch.setattr(LocalFileStore, "read", read_then_delete)
    put_file(h, alice)
    assert count(h, "files") == 0
    assert count(h, "file_parts") == 0
    assert events(h, "files.file_ready") == []
    assert [r["status"] for r in outbox_of(h, "files.uploaded")] == ["processed"]
    sweep_everything_queued(h)
    assert stored(tmp_path) == []


@pytest.mark.parametrize(
    ("error", "code"),
    [(ObjectMissingError(), "object_missing")],
    ids=["the object is gone"],
)
def test_an_object_that_is_gone_when_it_is_read_fails_the_file(
    h: Harness, alice: dict[str, str], monkeypatch: pytest.MonkeyPatch, error: Exception, code: str
) -> None:
    """FILE-06: an object deleted or lost between completion and extraction."""

    def gone(store: LocalFileStore, key: str, *, limit: int) -> bytes:
        raise error

    monkeypatch.setattr(LocalFileStore, "read", gone)
    file = put_file(h, alice)
    assert status_of(h, alice, file["id"]) == ("failed", code)


def test_an_extraction_that_keeps_failing_is_retried_and_then_marked_failed(
    new_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """FILE-06: a store that fails is retried by the outbox, with a warning rather than an error of this application;
    on the last attempt the file says processing_failed."""
    h = new_harness(settings_overrides={"outbox_max_attempts": 2})
    alice = h.login("user_alice")

    def down(store: LocalFileStore, key: str, *, limit: int) -> bytes:
        raise DependencyUnavailableError("down")

    monkeypatch.setattr(LocalFileStore, "read", down)
    file = put_file(h, alice)
    assert status_of(h, alice, file["id"]) == ("processing", None)
    assert logged(caplog) >= {"outbox_handler_retry"}
    assert "outbox_handler_failed" not in logged(caplog)
    h.clock.advance(seconds=3_600)
    run_job(h, "drain-outbox")
    assert status_of(h, alice, file["id"]) == ("failed", "processing_failed")
    assert events(h, "files.file_ready") == []


def test_where_no_child_can_be_started_the_file_waits_and_is_then_marked_failed(
    new_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """FILE-06, T-31: nothing is parsed in the API's process. The outbox tries again, and the last attempt says
    processing_failed."""
    h = new_harness(settings_overrides={"outbox_max_attempts": 2})
    alice = h.login("user_alice")

    def refuse(*args: Any, **kwargs: Any) -> None:
        raise OSError("fork not permitted")

    monkeypatch.setattr(subprocess, "run", refuse)
    file = put_file(h, alice)
    assert status_of(h, alice, file["id"]) == ("processing", None)
    assert logged(caplog) >= {"files_extraction_no_child", "outbox_handler_retry"}
    assert "outbox_handler_failed" not in logged(caplog)
    h.clock.advance(seconds=3_600)
    run_job(h, "drain-outbox")
    assert status_of(h, alice, file["id"]) == ("failed", "processing_failed")
    assert count(h, "file_parts") == 0
    assert events(h, "files.file_ready") == []


def test_a_processing_that_died_is_marked_failed_by_the_sweep(
    h: Harness, alice: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """FILE-06: a row whose processing died (its events gone or dead) does not stay processing for ever."""

    def down(store: LocalFileStore, key: str, *, limit: int) -> bytes:
        raise DependencyUnavailableError("down")

    monkeypatch.setattr(LocalFileStore, "read", down)
    file = put_file(h, alice)
    superuser_query(h.database_url, "DELETE FROM app.outbox")
    assert run_job(h, "sweep-files")["files_stalled"] == 0
    superuser_query(
        h.database_url, "UPDATE app.files SET completed_at = now() - interval '3 days', processing_at = NULL"
    )
    assert run_job(h, "sweep-files")["files_stalled"] == 1
    assert status_of(h, alice, file["id"]) == ("failed", "processing_failed")


def test_the_sweep_takes_no_more_rows_at_once_than_its_batch(
    h: Harness, alice: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each batch of the sweep is a transaction of its own; past its limit, one statement would take the whole
    backlog (``tests/claim_plans.py``)."""

    def down(store: LocalFileStore, key: str, *, limit: int) -> bytes:
        raise DependencyUnavailableError("down")

    monkeypatch.setattr(LocalFileStore, "read", down)
    for name in ("one.txt", "two.txt"):
        put_file(h, alice, name=name)  # read by nobody: they stay processing
    for name in ("three.txt", "four.txt"):
        declare(h, alice, name=name)  # never sent
    superuser_query(h.database_url, "DELETE FROM app.outbox")
    superuser_query(
        h.database_url,
        "UPDATE app.files SET completed_at = now() - interval '3 days', processing_at = NULL "
        "WHERE status = 'processing'",
    )
    with psycopg.connect(h.database_url) as conn:
        only_nested_loops(conn)
        repository = PgFileRepository(conn)
        assert repository.delete_unfinished_uploads(0, 1) == 1
        assert len(repository.fail_stalled(3600, 1)) == 1


def test_a_page_of_text_continues_where_it_ended(h: Harness, alice: dict[str, str]) -> None:
    """FILE-06: parts of a document, a page at a time."""
    content = pdf(["First page", "Second page", "Third page"])
    file = put_file(h, alice, name="three.pdf", media_type="application/pdf", content=content)
    url = f"{FILES}/{file['id']}/text"
    first = h.client.get(url, params={"limit": 2}, headers=alice).json()
    assert [(p["position"], p["label"], p["text"]) for p in first["items"]] == [
        (1, "Page 1", "First page"),
        (2, "Page 2", "Second page"),
    ]
    assert first["next_cursor"] == "2"
    second = h.client.get(url, params={"limit": 2, "cursor": "2"}, headers=alice).json()
    assert [p["label"] for p in second["items"]] == ["Page 3"]
    assert second["next_cursor"] is None
    for cursor in ("x", "-1", "1" * 11, "\u0662"):
        r = h.client.get(url, params={"cursor": cursor}, headers=alice)
        assert r.status_code == 400, cursor


# -- Declaring ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "status"),
    [
        ({"name": "../../etc/passwd"}, 400),
        ({"name": "a\\b.txt"}, 400),
        ({"name": "invoice\u202etxt.exe"}, 400),
        ({"name": "line\nbreak.txt"}, 400),
        ({"name": "n" * 300}, 400),
        ({"name": "   "}, 422),
        ({"name": ""}, 422),
        ({"size_bytes": 0}, 422),
        ({"size_bytes": 20_000_001}, 400),
        ({"media_type": "image/png"}, 400),
        ({"media_type": "text/plain\r\nx-evil: 1"}, 400),
        ({"media_type": "application/vnd.ms-word.document.macroEnabled.12"}, 400),
    ],
)
def test_a_declaration_that_breaks_a_rule_stores_nothing(
    h: Harness, alice: dict[str, str], change: dict[str, Any], status: int
) -> None:
    """FILE-05, FILE-09: paths, control characters, right-to-left overrides, 300 characters, an empty file, a file
    too large or of a type no text comes out of; the answer never quotes the name."""
    body = {"name": "plan.txt", "media_type": "text/plain", "size_bytes": 10, **change}
    r = h.client.post(FILES, json=body, headers=alice)
    assert r.status_code == status, r.text
    if "name" in change and change["name"].strip():
        assert change["name"] not in r.text
    assert count(h, "files") == 0


def test_an_owner_over_the_quota_is_refused(new_harness: Callable[..., Harness]) -> None:
    """FILE-05: the total of an owner's files, pending ones too, is bounded."""
    h = new_harness(settings_overrides={"files_max_total_bytes_per_owner": 2_000, "files_max_bytes": 1_500})
    alice = h.login("user_alice")
    declare(h, alice, content=b"x" * 1_500)
    r = h.client.post(FILES, json={"name": "b.txt", "media_type": "text/plain", "size_bytes": 501}, headers=alice)
    assert r.status_code == 409
    assert "Delete some first" in r.json()["detail"]
    declare(h, alice, content=b"x" * 500)  # exactly the limit
    declare(h, h.login("user_bob"), content=b"x" * 1_500)  # another owner's room is their own


@pytest.mark.parametrize("last_of", ["the quota", "the uploads under way"])
def test_two_declarations_at_once_cannot_both_take_the_last_of_it(
    new_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch, last_of: str
) -> None:
    """FILE-05: the quota and the uploads under way are counted under a lock of the owner's."""
    quota = 1_500 if last_of == "the quota" else 1_000_000
    h = new_harness(settings_overrides={"files_max_total_bytes_per_owner": quota, "files_max_bytes": 1_500})
    ctx = h.context("user_alice")
    both = threading.Barrier(2)
    if last_of == "the uploads under way":
        monkeypatch.setattr(service_module, "MAX_PENDING_UPLOADS", 1)
    name = "used_bytes" if last_of == "the quota" else "pending_uploads"
    counted = getattr(PgFileRepository, name)

    def count_then_wait(repo: PgFileRepository, *args: Any) -> int:
        found = counted(repo, *args)
        with suppress(threading.BrokenBarrierError):
            both.wait(timeout=1)  # without the lock both get here with nothing counted yet
        return found

    monkeypatch.setattr(PgFileRepository, name, count_then_wait)
    service = h.container.files.service
    outcomes: list[str] = []

    def declare_one() -> None:
        try:
            service.create(ctx, "a.txt", "text/plain", 1_000)
            outcomes.append("created")
        except ConflictError:
            outcomes.append("refused")

    threads = [threading.Thread(target=declare_one) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert sorted(outcomes) == ["created", "refused"]
    assert count(h, "files") == 1


def test_a_user_has_at_most_fifty_uploads_under_way(new_harness: Callable[..., Harness]) -> None:
    """FILE-05: declarations of bytes that never come cannot pile up, whatever their size. A finished or deleted
    upload makes room."""
    h = new_harness(settings_overrides={"files_uploads_per_user_per_minute": 1_000})
    h.directory.set("user_alice", [ExternalMembership(ACME, Role.ADMIN)])
    h.directory.set("user_bob", [ExternalMembership(ACME, Role.MEMBER)])
    alice, bob = h.login("user_alice"), h.login("user_bob")
    first = declare(h, alice, base=ORG_FILES, content=b"x")
    second = declare(h, alice, base=ORG_FILES, content=b"x")["file"]["id"]
    for _ in range(48):
        declare(h, alice, base=ORG_FILES, content=b"x")

    one = {"name": "a.txt", "media_type": "text/plain", "size_bytes": 1}
    refused = h.client.post(ORG_FILES, json=one, headers=alice)
    assert refused.status_code == 409
    assert "50 uploads under way" in refused.json()["detail"]
    assert count(h, "files") == 50

    declare(h, bob, base=ORG_FILES)  # a user's own uploads, not the organization's
    assert h.client.delete(f"{ORG_FILES}/{second}", headers=alice).status_code == 204
    declare(h, alice, base=ORG_FILES, content=b"x")
    assert h.client.post(ORG_FILES, json=one, headers=alice).status_code == 409
    assert send(h, first["upload"], b"x").status_code == 200
    assert h.client.post(f"{ORG_FILES}/{first['file']['id']}/complete", headers=alice).status_code == 200
    declare(h, alice, base=ORG_FILES, content=b"x")  # a completed upload is not under way


def test_a_user_has_a_limit_of_uploads_a_minute(new_harness: Callable[..., Harness]) -> None:
    """FILE-05: uploads per user per minute, across their organizations and personal space."""
    h = new_harness(settings_overrides={"files_uploads_per_user_per_minute": 2})
    alice = h.login("user_alice")
    declare(h, alice)
    declare(h, alice)
    r = h.client.post(FILES, json={"name": "c.txt", "media_type": "text/plain", "size_bytes": 1}, headers=alice)
    assert r.status_code == 429
    declare(h, h.login("user_bob"))


def test_an_upload_whose_address_expired_is_no_longer_under_way(new_harness: Callable[..., Harness]) -> None:
    """FILE-05: an expired address takes no bytes, so its upload holds none of the fifty places. Its declared size
    stays in the owner's total until the job removes it."""
    overrides = {"files_uploads_per_user_per_minute": 1_000, "files_max_total_bytes_per_owner": 1_024}
    h = new_harness(settings_overrides=overrides)
    alice = h.login("user_alice")
    for _ in range(50):
        declare(h, alice, content=b"x" * 20)
    one = {"name": "a.txt", "media_type": "text/plain", "size_bytes": 1}
    assert h.client.post(FILES, json=one, headers=alice).status_code == 409

    h.clock.advance(seconds=601)  # past FILES_URL_TTL_SECONDS
    alice = h.login("user_alice")
    declare(h, alice, content=b"x")
    full = h.client.post(FILES, json={**one, "size_bytes": 24}, headers=alice)  # 1,001 bytes are declared
    assert full.status_code == 409
    assert "Not enough space" in full.json()["detail"]


def test_a_user_declares_at_most_the_days_number_of_uploads(new_harness: Callable[..., Harness]) -> None:
    """FILE-05: each declaration gives an address that takes bytes, whether its file is kept or not. The day's bound
    limits what declaring, deleting and then sending, over and over, can leave in the store until the job runs. A
    declaration refused for another reason counts, as for the minute's limit."""
    h = new_harness(settings_overrides={"files_uploads_per_user_per_minute": 1_000})
    service, ctx = h.container.files.service, h.context("user_alice")
    for _ in range(500):
        with suppress(ConflictError):  # past fifty under way
            service.create(ctx, "a.txt", "text/plain", 1)

    one = {"name": "a.txt", "media_type": "text/plain", "size_bytes": 1}
    refused = h.client.post(FILES, json=one, headers=h.login("user_alice"))
    assert refused.status_code == 429
    rest_of_the_day = 86_400 - int(h.clock.now().timestamp()) % 86_400  # a day's window, not a minute's
    assert refused.headers["retry-after"] == str(rest_of_the_day)
    declare(h, h.login("user_bob"))


@pytest.mark.parametrize("base", [FILES, ORG_FILES], ids=["personal", "organization"])
def test_a_completion_counts_as_a_write_of_the_user(new_harness: Callable[..., Harness], base: str) -> None:
    """FILE-05, SEC-09: completing asks the store, so it has the same bound per user as every other write."""
    h = new_harness(settings_overrides={"writes_per_user_per_minute": 2})
    h.directory.set("user_alice", [ExternalMembership(ACME, Role.ADMIN)])
    alice = h.login("user_alice")
    file = f"{base}/{declare(h, alice, base=base)['file']['id']}"  # the first write
    assert h.client.post(f"{file}/complete", headers=alice).status_code == 409  # the second: nothing has arrived
    refused = h.client.post(f"{file}/complete", headers=alice)
    assert refused.status_code == 429
    assert refused.headers["retry-after"]


def test_a_repeated_declaration_with_one_idempotency_key_is_one_file(h: Harness, alice: dict[str, str]) -> None:
    """A retried create answers the same file and address."""
    body = {"name": "plan.txt", "media_type": "text/plain", "size_bytes": len(TEXT)}
    headers = {**alice, "Idempotency-Key": str(uuid4())}
    first = h.client.post(FILES, json=body, headers=headers)
    second = h.client.post(FILES, json=body, headers=headers)
    assert (first.status_code, second.status_code) == (201, 201)
    assert first.json() == second.json()
    assert count(h, "files") == 1


def test_names_addresses_and_contents_stay_out_of_the_logs(
    h: Harness, alice: dict[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    """FILE-09: over a whole upload, download and delete, with a refused completion among them."""
    caplog.set_level(logging.DEBUG)
    secret_name = "salaries-of-everyone.txt"
    content = b"the content nobody may log"
    file_id = declare(h, alice, name=secret_name, content=content)["file"]["id"]
    h.client.post(f"{FILES}/{file_id}/complete", headers=alice)  # refused: nothing has arrived
    file = put_file(h, alice, name=secret_name, content=content)
    link = h.client.post(f"{FILES}/{file['id']}/download", headers=alice).json()
    follow(h, link["url"])
    h.client.delete(f"{FILES}/{file['id']}", headers=alice)
    logged = "\n".join(
        f"{r.getMessage()} {r.__dict__}"
        for r in caplog.records
        if not (r.name == "httpx" and "http://testserver/" in r.getMessage())  # the test's own client, not the app
    )
    assert logged  # something was logged, or this test shows nothing
    for private in (secret_name, content.decode(), urlsplit(link["url"]).query):
        assert private not in logged


# -- Whose files ----------------------------------------------------------------------------------------------------


def test_one_owners_files_are_not_found_by_another(h: Harness, acme: dict[str, dict[str, str]]) -> None:
    """FILE-04, T-32: another user's or another organization's file answers 404 on every route, and lists show
    nothing of it."""
    alice, bob, carol = acme["alice"], acme["bob"], acme["carol"]
    mine = put_file(h, alice)["id"]
    ours = put_file(h, alice, base=ORG_FILES)["id"]
    pending = declare(h, alice, base=ORG_FILES)["file"]["id"]

    def attempts(headers: dict[str, str], base: str, file_id: str) -> list[int]:
        url = f"{base}/{file_id}"
        return [
            h.client.get(url, headers=headers).status_code,
            h.client.get(f"{url}/text", headers=headers).status_code,
            h.client.post(f"{url}/download", headers=headers).status_code,
            h.client.post(f"{url}/complete", headers=headers).status_code,
            h.client.delete(url, headers=headers).status_code,
        ]

    nothing = [404] * 5
    assert attempts(bob, FILES, mine) == nothing  # another user's personal file
    assert attempts(alice, FILES, ours) == nothing  # an organization's file, outside it
    assert attempts(alice, ORG_FILES, mine) == nothing  # a personal file, in an organization
    assert attempts(carol, FILES, ours) == nothing
    assert attempts(carol, f"/api/v1/orgs/{OTHER}/files", pending) == nothing  # another organization's member
    assert attempts(carol, ORG_FILES, ours) == nothing  # not a member at all
    assert h.client.get(ORG_FILES, headers=carol).status_code == 404
    assert h.client.get(FILES, headers=bob).json()["items"] == []
    listed = [item["id"] for item in h.client.get(ORG_FILES, headers=bob).json()["items"]]
    assert sorted(listed) == sorted([ours, pending])
    assert count(h, "files") == 3


def test_a_member_deletes_what_they_uploaded_and_an_admin_any_file(
    h: Harness, acme: dict[str, dict[str, str]], tmp_path: Path
) -> None:
    """FILE-04: the delete permission, what the page is told (``can``, ``can_delete``), and the audit (NT-07)."""
    alice, bob = acme["alice"], acme["bob"]
    of_alice = put_file(h, alice, base=ORG_FILES)["id"]
    of_bob = put_file(h, bob, base=ORG_FILES)["id"]
    second_of_bob = declare(h, bob, base=ORG_FILES)["file"]["id"]
    assert stored(tmp_path)[0].startswith("files/org/")

    seen = h.client.get(ORG_FILES, headers=bob).json()
    assert seen["can"] == {"create": True, "delete": False}
    assert {item["id"]: item["can_delete"] for item in seen["items"]} == {
        of_alice: False,
        of_bob: True,
        second_of_bob: True,
    }
    assert h.client.get(ORG_FILES, headers=alice).json()["can"] == {"create": True, "delete": True}

    refused = h.client.delete(f"{ORG_FILES}/{of_alice}", headers=bob)
    assert refused.status_code == 403
    assert h.client.delete(f"{ORG_FILES}/{of_bob}", headers=alice).status_code == 204
    assert h.client.delete(f"{ORG_FILES}/{second_of_bob}", headers=bob).status_code == 204
    assert h.client.delete(f"{ORG_FILES}/{of_bob}", headers=alice).status_code == 404
    audit = superuser_query(
        h.database_url, "SELECT target_id, outcome FROM app.audit_log WHERE action = 'file:delete' ORDER BY id"
    )
    assert audit == [(of_alice, "denied"), (of_bob, "succeeded"), (second_of_bob, "succeeded")]
    assert [item["id"] for item in h.client.get(ORG_FILES, headers=alice).json()["items"]] == [of_alice]


# -- Nothing left behind --------------------------------------------------------------------------------------------


def test_deleting_removes_the_text_and_then_the_object(h: Harness, alice: dict[str, str], tmp_path: Path) -> None:
    """FILE-08: the row and its parts go in the request, the object right after the response, and the event says so."""
    file = put_file(h, alice)
    assert h.client.delete(f"{FILES}/{file['id']}", headers=alice).status_code == 204
    assert count(h, "files") == 0
    assert count(h, "file_parts") == 0
    assert stored(tmp_path) == []
    [payload] = events(h, "files.file_deleted")
    assert payload["file_id"] == file["id"]
    assert [r["status"] for r in outbox_of(h, "files.file_deleted")] == ["processed"]


def test_a_delete_with_the_address_still_valid_is_swept_again(
    h: Harness, alice: dict[str, str], tmp_path: Path
) -> None:
    """FILE-08: bytes sent after a pending file was deleted are deleted too, once the address has expired."""
    created = declare(h, alice)
    file_id = created["file"]["id"]
    assert h.client.delete(f"{FILES}/{file_id}", headers=alice).status_code == 204
    assert send(h, created["upload"], TEXT).status_code == 200
    assert len(stored(tmp_path)) == 1
    [(waits,)] = superuser_query(h.database_url, "SELECT bool_and(not_before > now()) FROM app.file_deletions")
    assert waits
    sweep_everything_queued(h)
    assert stored(tmp_path) == []
    assert queued(h) == []


def test_two_deletes_at_once_are_one_deletion(
    h: Harness, alice: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """FILE-08: one succeeds, the other finds nothing, and one event is recorded."""
    file_id = UUID(put_file(h, alice)["id"])
    ctx = h.context("user_alice")
    both = threading.Barrier(2)
    read = PgFileRepository.get

    def read_then_wait(repo: PgFileRepository, context: Any, wanted: UUID) -> Any:
        found = read(repo, context, wanted)
        with suppress(threading.BrokenBarrierError):
            both.wait(timeout=5)
        return found

    monkeypatch.setattr(PgFileRepository, "get", read_then_wait)
    service = h.container.files.service
    outcomes: list[str] = []

    def delete_it() -> None:
        try:
            service.delete(ctx, file_id, "req")
            outcomes.append("deleted")
        except NotFoundError:
            outcomes.append("not found")

    threads = [threading.Thread(target=delete_it) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert sorted(outcomes) == ["deleted", "not found"]
    assert len(events(h, "files.file_deleted")) == 1


@pytest.mark.parametrize("owner", ["a user", "an organization"])
def test_removing_the_owner_queues_every_object(
    h: Harness, acme: dict[str, dict[str, str]], tmp_path: Path, owner: str
) -> None:
    """FILE-08: a row that goes by a cascade queues its object in the same transaction."""
    alice = acme["alice"]
    if owner == "a user":
        dan = h.login("user_dan")
        put_file(h, dan)
        declare(h, dan)
        statement = "DELETE FROM app.users WHERE clerk_user_id = 'user_dan'"
    else:
        put_file(h, alice, base=ORG_FILES)
        statement = f"DELETE FROM app.organizations WHERE clerk_org_id = '{ACME}'"
    assert len(stored(tmp_path)) == 1
    superuser_query(h.database_url, statement)
    assert count(h, "files") == 0
    assert count(h, "file_parts") == 0
    assert any(key.startswith("files/") for key in queued(h))
    sweep_everything_queued(h)
    assert stored(tmp_path) == []
    assert queued(h) == []


def test_an_upload_never_completed_goes_after_a_day(h: Harness, alice: dict[str, str], tmp_path: Path) -> None:
    """FILE-08: the daily job deletes abandoned uploads and what they left in the store."""
    created = declare(h, alice)
    assert send(h, created["upload"], TEXT).status_code == 200
    kept = declare(h, alice)["file"]["id"]
    superuser_query(
        h.database_url,
        "UPDATE app.files SET created_at = now() - interval '25 hours', "
        "upload_expires_at = now() - interval '24 hours' WHERE id = %s",
        (created["file"]["id"],),
    )
    summary = run_job(h, "sweep-files")
    assert summary["uploads_abandoned"] == 1
    assert summary["objects_deleted"] == 1
    assert stored(tmp_path) == []
    assert [item["id"] for item in h.client.get(FILES, headers=alice).json()["items"]] == [kept]


@pytest.mark.parametrize("budget", [60.0, 0.0], ids=["time left", "no time left"])
def test_the_sweep_takes_batch_after_batch_until_its_time_is_up(
    h: Harness, alice: dict[str, str], monkeypatch: pytest.MonkeyPatch, budget: float
) -> None:
    """FILE-08: one batch a day would fall behind for good. With no time left, each kind still gets one batch."""
    for _ in range(6):
        declare(h, alice)
    old = "now() - interval '3 days'"
    superuser_query(h.database_url, f"UPDATE app.files SET created_at = {old}")
    superuser_query(
        h.database_url,
        f"UPDATE app.files SET status = 'processing', completed_at = {old}, "
        "object_key = 'files/user/' || owner_user_id::text || '/' || id::text "
        "WHERE id IN (SELECT id FROM app.files ORDER BY id LIMIT 3)",
    )
    monkeypatch.setattr(service_module, "_SWEEP_BATCH", 1)
    monkeypatch.setattr(service_module, "TIME_BUDGET_SECONDS", budget)
    summary = run_job(h, "sweep-files")
    batches = 3 if budget else 1
    assert (summary["uploads_abandoned"], summary["files_stalled"]) == (batches, batches)


def queue_due(h: Harness, number: int) -> None:
    for _ in range(number):
        superuser_query(
            h.database_url,
            "INSERT INTO app.file_deletions (file_id, object_key, not_before) "
            "VALUES (%s, %s, now() - interval '1 hour')",
            (uuid4(), f"files/user/{uuid4()}/{uuid4()}"),
        )


def due(h: Harness) -> int:
    rows = superuser_query(h.database_url, "SELECT count(*) FROM app.file_deletions WHERE not_before <= now()")
    return int(rows[0][0])


def stopped_clock(monkeypatch: pytest.MonkeyPatch) -> StandingClock:
    """In place of the service's ``time``: a clock that only the test moves, so what the machine takes between two of
    the service's readings counts for nothing."""
    clock = StandingClock()
    monkeypatch.setattr(service_module, "time", clock)
    return clock


def test_reading_an_upload_clears_a_few_of_the_deletions_that_are_due(
    h: Harness, alice: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """FILE-08: the queue shrinks while the feature is used, ten at a time, so the daily job has only the tail."""
    stopped_clock(monkeypatch)  # the bound on the time is the next test's: here only the count stops the clearing
    queue_due(h, 15)
    file = put_file(h, alice)
    assert status_of(h, alice, file["id"]) == ("ready", None)
    assert due(h) == 5


def test_clearing_deletions_has_a_time_bound(
    h: Harness, alice: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """FILE-08: no deletion is started once the time for them is up, so a slow store does not hold the pass."""
    queue_due(h, 6)
    clock = stopped_clock(monkeypatch)
    remove = LocalFileStore.delete

    def slow(store: LocalFileStore, key: str) -> None:
        if key.startswith("files/user/"):
            clock.advance(0.2)  # what the store took, by the service's clock
        remove(store, key)

    monkeypatch.setattr(LocalFileStore, "delete", slow)
    monkeypatch.setattr(service_module, "_CLEARING_SECONDS", 0.3)
    put_file(h, alice)
    assert due(h) == 4  # two were started, at 0 s and at 0.2 s; at 0.4 s the 0.3 s were up


@pytest.mark.parametrize("failure", [RuntimeError("broken"), DependencyUnavailableError("down")], ids=["a bug", "down"])
def test_a_failure_to_clear_deletions_never_fails_the_reading(
    h: Harness,
    alice: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    failure: Exception,
) -> None:
    queue_due(h, 2)
    remove = LocalFileStore.delete

    def fail(store: LocalFileStore, key: str) -> None:
        if not key.startswith("staging/"):
            raise failure
        remove(store, key)

    monkeypatch.setattr(LocalFileStore, "delete", fail)
    file = put_file(h, alice)
    assert status_of(h, alice, file["id"]) == ("ready", None)
    assert [r["status"] for r in outbox_of(h, "files.uploaded")] == ["processed"]
    assert len([key for key in queued(h) if key.startswith("files/user/")]) >= 2
    assert not {"outbox_handler_failed", "outbox_handler_retry"} & logged(caplog)


def test_an_object_that_cannot_be_deleted_is_tried_again_later(
    h: Harness,
    alice: dict[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """FILE-08: a store that refuses keeps the deletion queued, and its refusal stays an error: an operator has to
    act."""
    file = put_file(h, alice)
    remove = LocalFileStore.delete

    def refuse(store: LocalFileStore, key: str) -> None:
        raise ProviderRejectedError("refused")

    monkeypatch.setattr(LocalFileStore, "delete", refuse)
    final = key_of(h, file["id"])
    assert h.client.delete(f"{FILES}/{file['id']}", headers=alice).status_code == 204
    assert stored(tmp_path) == [final]
    assert final in queued(h)
    assert "outbox_handler_failed" in logged(caplog)
    summary = sweep_everything_queued(h)
    assert (summary["objects_deleted"], summary["objects_failed"]) == (0, len(queued(h)))
    monkeypatch.setattr(LocalFileStore, "delete", remove)
    assert run_job(h, "sweep-files")["objects_deleted"] == 0  # not due yet
    assert sweep_everything_queued(h)["objects_failed"] == 0
    assert stored(tmp_path) == []
    assert queued(h) == []


def test_a_deletion_while_the_store_is_down_is_retried_soon(
    h: Harness,
    alice: dict[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """FILE-08: a store that is down or slow has the deletion tried again by the outbox, with a warning, and the
    object goes as soon as it answers, without waiting for the daily job."""
    file = put_file(h, alice)
    final = key_of(h, file["id"])
    remove = LocalFileStore.delete

    def down(store: LocalFileStore, key: str) -> None:
        raise DependencyUnavailableError("down")

    monkeypatch.setattr(LocalFileStore, "delete", down)
    assert h.client.delete(f"{FILES}/{file['id']}", headers=alice).status_code == 204
    assert stored(tmp_path) == [final]
    assert outbox_of(h, "files.file_deleted") == [{"status": "pending", "attempts": 1}]
    assert logged(caplog) >= {"outbox_handler_retry"}
    assert "outbox_handler_failed" not in logged(caplog)

    monkeypatch.setattr(LocalFileStore, "delete", remove)
    h.clock.advance(seconds=3_600)
    run_job(h, "drain-outbox")
    assert stored(tmp_path) == []
    assert final not in queued(h)


def test_reading_for_another_module_gives_parts_owner_and_hash(h: Harness, alice: dict[str, str]) -> None:
    """FILE-09: what a worker of another module reads, and None for a file that is not ready or is gone."""
    ready = UUID(put_file(h, alice)["id"])
    pending = UUID(declare(h, alice)["file"]["id"])
    service = h.container.files.service
    ctx = h.context("user_alice")
    found = service.read_text(ready)
    assert found is not None
    assert (found.owner_user_id, found.org_id, found.name) == (ctx.user_id, None, "plan.txt")
    assert [p.text for p in found.parts] == [TEXT.decode()]
    assert len(found.sha256) == 64
    assert service.read_text(pending) is None
    assert service.read_text(uuid4()) is None
    assert service.get(ctx, ready).status == "ready"
    assert [f.id for f in service.list(ctx, 10, None)] == [pending, ready]
    with pytest.raises(NotFoundError):
        service.get(h.context("user_bob"), ready)
