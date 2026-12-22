"""The /integrations check of files (FILE-01, FILE-03, FILE-06): it writes, reads, copies and deletes one small object,
fails on a store that ignores conditional copies, and reads one small text in the process that reads files."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from app.kernel.diagnostics import IntegrationInfo, IntegrationKey, IntegrationMode, Outcome
from app.kernel.errors import ProviderRejectedError
from app.kernel.tenancy import ContextKind, TenantContext
from app.modules.files.adapters.extraction import extract
from app.modules.files.adapters.extractor import ChildProcessExtractor
from app.modules.files.adapters.local import LocalFileStore
from app.modules.files.domain import Extraction, FileCode, unreadable
from app.modules.files.ports import ExtractionError, ExtractionPostponedError, Extractor, FileStore
from app.modules.files.probe import FilesProbe
from tests.files_s3_stub import s3_stub
from tests.unit.test_files_s3 import store as s3_store

INFO = IntegrationInfo(IntegrationKey.FILES, "S3-compatible store", IntegrationMode.SANDBOX, ())


class _Reads:
    """An extractor that reads in the test's own process, or answers what it is told to."""

    def __init__(self, answer: Extraction | Exception | None = None) -> None:
        self.answer = answer
        self.read: list[bytes] = []

    def extract(self, data: bytes, declared_type: str) -> Extraction:
        self.read.append(data)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer or extract(data, declared_type)


class _Now:
    def now(self) -> datetime:
        return datetime.now(UTC)


@pytest.fixture(name="local")
def local_fixture(tmp_path: Path) -> LocalFileStore:
    return LocalFileStore(directory=tmp_path / "store", public_url="http://localhost/x", clock=_Now())


@pytest.fixture(name="ctx")
def ctx_fixture() -> TenantContext:
    return TenantContext(uuid4(), "user_alice", ContextKind.PERSONAL)


def check(store: FileStore, ctx: TenantContext, extractor: Extractor | None = None) -> tuple[Outcome, str | None]:
    verdict = FilesProbe(INFO, store, extractor or _Reads()).check(ctx)
    return verdict.outcome, verdict.error_code


def left_behind(tmp_path: Path) -> list[str]:
    return [p.name for p in (tmp_path / "store" / "objects").rglob("*") if p.is_file()]


def test_a_working_store_passes_and_keeps_nothing(local: LocalFileStore, ctx: TenantContext, tmp_path: Path) -> None:
    assert check(local, ctx) == (Outcome.PASSED, None)
    assert left_behind(tmp_path) == []


def test_an_s3_compatible_store_passes(ctx: TenantContext) -> None:
    with s3_stub() as stub:
        store = s3_store(stub)
        try:
            assert check(store, ctx) == (Outcome.PASSED, None)
        finally:
            store.close()
        assert stub.objects == {}


@pytest.mark.parametrize(
    ("answers", "expected"),
    [
        ({"list_bucket": False}, (Outcome.FAILED, "missing_object_refused")),
        ({"overrides": False}, (Outcome.PASSED, None)),  # the object itself says attachment
        ({"dispositions": False}, (Outcome.FAILED, "download_not_attachment")),
    ],
    ids=["no s3:ListBucket", "no override", "no disposition"],
)
def test_the_check_tells_how_a_store_differs(
    ctx: TenantContext, answers: dict[str, bool], expected: tuple[Outcome, str | None]
) -> None:
    """FILE-01, FILE-07 (mocked)."""
    with s3_stub() as stub:
        for name, value in answers.items():
            setattr(stub, name, value)
        store = s3_store(stub)
        try:
            assert check(store, ctx) == expected
        finally:
            store.close()
        assert stub.objects == {}


@pytest.mark.parametrize("served", [None, "inline", 'inline; filename="attachment.txt"'])
def test_a_download_that_is_not_an_attachment_fails_the_check(
    local: LocalFileStore, ctx: TenantContext, monkeypatch: pytest.MonkeyPatch, served: str | None
) -> None:
    monkeypatch.setattr(local, "served_disposition", lambda address: served)
    verdict = FilesProbe(INFO, local, _Reads()).check(ctx)
    assert (verdict.outcome, verdict.error_code) == (Outcome.FAILED, "download_not_attachment")
    assert "Content-Disposition: attachment" in verdict.summary


@pytest.mark.parametrize(
    ("fault", "code"),
    [("ignores the condition", "conditional_copy"), ("loses bytes", "content_differs"), ("keeps", "not_deleted")],
)
def test_a_store_that_breaks_a_promise_fails_and_says_which(
    local: LocalFileStore, ctx: TenantContext, monkeypatch: pytest.MonkeyPatch, fault: str, code: str
) -> None:
    if fault == "ignores the condition":
        copy = local.copy

        def unconditional(source: str, target: str, *, etag: str, media_type: str) -> None:
            copy(source, target, etag=local.stat(source).etag, media_type=media_type)  # type: ignore[union-attr]

        monkeypatch.setattr(local, "copy", unconditional)
    elif fault == "loses bytes":
        monkeypatch.setattr(local, "read", lambda key, *, limit: b"")
    else:
        monkeypatch.setattr(local, "delete", lambda key: None)
    assert check(local, ctx) == (Outcome.FAILED, code)


def test_a_store_that_refuses_the_keys_is_reported_by_the_error(
    local: LocalFileStore, ctx: TenantContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The kernel's checks turn a provider error into a failed verdict."""

    def refuse(key: str, data: bytes, *, media_type: str) -> None:
        raise ProviderRejectedError("refused")

    monkeypatch.setattr(local, "write", refuse)
    with pytest.raises(ProviderRejectedError):
        check(local, ctx)


def test_the_check_reads_a_small_text_in_the_process_that_reads_files(
    local: LocalFileStore, ctx: TenantContext
) -> None:
    """FILE-06: a deployment that cannot start the process is told before a user's file waits and fails."""
    reads = _Reads()
    assert check(local, ctx, reads) == (Outcome.PASSED, None)
    [text] = reads.read
    assert 0 < len(text) < 1_000
    assert check(local, ctx, ChildProcessExtractor(timeout_seconds=60)) == (Outcome.PASSED, None)


@pytest.mark.parametrize(
    "answer",
    [
        ExtractionPostponedError("no child"),
        ExtractionError("no answer"),
        unreadable(FileCode.TOO_SLOW, None),
        unreadable(FileCode.TOO_LARGE, None),
    ],
    ids=["no process", "no answer", "too slow", "out of memory"],
)
def test_a_store_that_works_with_no_text_to_be_read_fails_the_check(
    local: LocalFileStore, ctx: TenantContext, answer: Extraction | Exception
) -> None:
    verdict = FilesProbe(INFO, local, _Reads(answer)).check(ctx)
    assert (verdict.outcome, verdict.error_code) == (Outcome.FAILED, "extraction_unavailable")
    assert "text" in verdict.summary


def test_both_faults_are_named(local: LocalFileStore, ctx: TenantContext, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(local, "read", lambda key, *, limit: b"")
    verdict = FilesProbe(INFO, local, _Reads(ExtractionPostponedError("no child"))).check(ctx)
    assert (verdict.outcome, verdict.error_code) == (Outcome.FAILED, "content_differs")
    assert "text" in verdict.summary


@pytest.mark.parametrize("failing", ["the copy", "the object"])
def test_a_delete_that_fails_skips_no_other_and_says_why(
    local: LocalFileStore, ctx: TenantContext, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, failing: str
) -> None:
    """The refusal reaches the kernel's checks with its own message, which names the key's permissions."""
    remove = local.delete

    def refuse_one(key: str) -> None:
        if key.endswith("-copy") == (failing == "the copy"):
            raise ProviderRejectedError("check the key's permissions on the bucket")
        remove(key)

    monkeypatch.setattr(local, "delete", refuse_one)
    with pytest.raises(ProviderRejectedError, match="permissions"):
        check(local, ctx)
    assert len(left_behind(tmp_path)) == 1  # the one that refused; the other was deleted
    monkeypatch.setattr(local, "read", lambda key, *, limit: b"")
    assert check(local, ctx) == (Outcome.FAILED, "content_differs")  # what was wrong first is what is said


def test_a_key_without_list_bucket_is_told_so(
    local: LocalFileStore, ctx: TenantContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FILE-01: on AWS a missing object answers 403, not 404, to a key without s3:ListBucket."""
    stat = local.stat

    def refuse_missing(key: str) -> object:
        found = stat(key)
        if found is None:
            raise ProviderRejectedError("refused")
        return found

    monkeypatch.setattr(local, "stat", refuse_missing)
    verdict = FilesProbe(INFO, local, _Reads()).check(ctx)
    assert (verdict.outcome, verdict.error_code) == (Outcome.FAILED, "missing_object_refused")
    assert "s3:ListBucket" in verdict.summary
    assert "403" in verdict.summary
