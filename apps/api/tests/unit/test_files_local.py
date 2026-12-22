"""The local store of ``mock`` (FILE-01, FILE-02, FILE-03, FILE-07, T-32): a folder behind addresses it signs itself,
with the same promises as the S3 adapter's presigned ones. The signed route is tested with the API
(tests/integration/test_files_api.py)."""

from __future__ import annotations

import os
import stat
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from app.modules.files.adapters.local import LocalFileStore
from app.modules.files.ports import Grant, ObjectChangedError, ObjectMissingError, ObjectTooLargeError
from tests.frozen_clock import FrozenClock

PUBLIC = "http://localhost:3000/api/v1/file-store"
KEY = "staging/user/00000000-0000-4000-8000-000000000001/00000000-0000-4000-8000-000000000002"
FINAL = "files/user/00000000-0000-4000-8000-000000000001/00000000-0000-4000-8000-000000000002/0a1b2c"
PDF = "application/pdf"


def make_store(directory: Path, clock: FrozenClock | None = None) -> LocalFileStore:
    return LocalFileStore(directory=directory, public_url=PUBLIC, clock=clock or FrozenClock())


def token_of(url: str) -> str:
    assert url.startswith(f"{PUBLIC}?token=")
    [token] = parse_qs(urlsplit(url).query)["token"]
    return token


def test_an_upload_address_grants_one_key_type_and_size_until_it_expires(tmp_path: Path) -> None:
    """FILE-02."""
    clock = FrozenClock()
    store = make_store(tmp_path, clock)
    signed = store.upload_url(KEY, media_type=PDF, size=123, expires_in=600)
    assert signed.method == "PUT"
    assert signed.headers == (("Content-Type", PDF),)
    assert (signed.expires_at - clock.now()).total_seconds() == 600
    token = token_of(signed.url)
    assert store.granted("PUT", token) == Grant(key=KEY, media_type=PDF, size=123)

    clock.advance(seconds=599)
    assert store.granted("PUT", token) is not None
    clock.advance(seconds=1)
    assert store.granted("PUT", token) is None


def test_a_download_address_grants_a_download_with_its_disposition(tmp_path: Path) -> None:
    """FILE-07."""
    store = make_store(tmp_path)
    disposition = "attachment; filename=\"a.pdf\"; filename*=UTF-8''a.pdf"
    signed = store.download_url(FINAL, disposition=disposition, expires_in=60)
    assert signed.method == "GET"
    assert signed.headers == ()
    assert store.granted("GET", token_of(signed.url)) == Grant(key=FINAL, disposition=disposition)


def test_an_address_is_only_good_for_what_it_was_signed_for(tmp_path: Path) -> None:
    """T-32: no method, key or size can be changed, and another folder's secret signs nothing here."""
    store = make_store(tmp_path / "one")
    token = token_of(store.upload_url(KEY, media_type=PDF, size=123, expires_in=600).url)
    download = token_of(store.download_url(KEY, disposition="attachment", expires_in=600).url)
    assert store.granted("GET", token) is None  # an upload address does not read
    assert store.granted("PUT", download) is None  # a download address does not write
    payload, signature = token.split(".")
    assert store.granted("PUT", f"{payload}.{signature[:-1]}{'0' if signature[-1] != '0' else '1'}") is None
    other = token_of(store.upload_url(FINAL, media_type=PDF, size=999, expires_in=600).url).split(".")[0]
    assert store.granted("PUT", f"{other}.{signature}") is None  # another payload under this signature
    assert make_store(tmp_path / "two").granted("PUT", token) is None
    for junk in ("", ".", "a.b", "é.é", "x" * 10_000, payload, f"{payload}."):
        assert store.granted("PUT", junk) is None, junk[:20]


def test_processes_that_share_the_folder_share_the_secret(tmp_path: Path) -> None:
    """A reloaded or second API process accepts an address the first signed (FILE-01)."""
    signed = make_store(tmp_path).upload_url(KEY, media_type=PDF, size=1, expires_in=600)
    assert make_store(tmp_path).granted("PUT", token_of(signed.url)) is not None


def test_objects_are_written_read_and_deleted(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    assert store.stat(KEY) is None
    store.write(KEY, b"hello\nworld", media_type=PDF)
    info = store.stat(KEY)
    assert info is not None
    assert (info.size, info.media_type) == (11, PDF)
    assert store.read(KEY, limit=11) == b"hello\nworld"
    with pytest.raises(ObjectTooLargeError):
        store.read(KEY, limit=10)
    store.delete(KEY)
    store.delete(KEY)  # one that is gone is deleted
    assert store.stat(KEY) is None
    with pytest.raises(ObjectMissingError):
        store.read(KEY, limit=100)


def test_a_copy_takes_exactly_the_object_that_was_seen(tmp_path: Path) -> None:
    """FILE-03: a later upload to the staging key changes neither the copy nor what a stale ETag copies."""
    store = make_store(tmp_path)
    store.write(KEY, b"first", media_type=PDF)
    seen = store.stat(KEY)
    assert seen is not None
    store.write(KEY, b"other", media_type=PDF)  # the same size, other bytes
    with pytest.raises(ObjectChangedError):
        store.copy(KEY, FINAL, etag=seen.etag, media_type=PDF)
    assert store.stat(FINAL) is None

    now = store.stat(KEY)
    assert now is not None
    store.copy(KEY, FINAL, etag=now.etag, media_type=PDF)
    store.write(KEY, b"later", media_type=PDF)
    assert store.read(FINAL, limit=100) == b"other"
    copied = store.stat(FINAL)
    assert copied is not None
    assert copied.media_type == PDF
    store.delete(KEY)
    with pytest.raises(ObjectMissingError):
        store.copy(KEY, FINAL, etag=now.etag, media_type=PDF)


@pytest.mark.parametrize(
    "key",
    ["", "../x", "files/../../x", "/etc/passwd", "files//a", "files/a/", "Files/A", "files/a.b", "files\\a", "a\x00b"],
)
def test_no_key_leaves_the_folder(tmp_path: Path, key: str) -> None:
    """T-32: keys are made of identifiers; anything else is refused before it reaches the file system."""
    store = make_store(tmp_path / "store")
    with pytest.raises(ValueError, match="key"):
        store.write(key, b"x", media_type=PDF)
    with pytest.raises(ValueError, match="key"):
        store.read(key, limit=10)
    with pytest.raises(ValueError, match="key"):
        store.delete(key)
    assert not (tmp_path / "x").exists()


def test_the_folder_and_the_secret_are_the_users_own(tmp_path: Path) -> None:
    """Another user of the machine reads neither the files nor the secret that signs addresses (T-32)."""
    directory = tmp_path / "store"
    directory.mkdir(mode=0o755)
    store = make_store(directory)
    store.write(KEY, b"x", media_type=PDF)
    store.upload_url(KEY, media_type=PDF, size=1, expires_in=60)
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert stat.S_IMODE((directory / "secret").stat().st_mode) == 0o600
    assert not list((directory / "tmp").iterdir())


def test_nothing_is_made_before_it_is_used(tmp_path: Path) -> None:
    make_store(tmp_path / "store")
    assert not (tmp_path / "store").exists()


def test_a_folder_that_is_a_link_is_refused(tmp_path: Path) -> None:
    """A link planted where the folder should be would receive every upload (T-32)."""
    (tmp_path / "elsewhere").mkdir()
    os.symlink(tmp_path / "elsewhere", tmp_path / "store")
    with pytest.raises(ValueError, match="FILES_LOCAL_DIR"):
        make_store(tmp_path / "store").write(KEY, b"x", media_type=PDF)
    assert not list((tmp_path / "elsewhere").iterdir())
