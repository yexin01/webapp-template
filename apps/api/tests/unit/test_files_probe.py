"""The /integrations check of a store (FILE-01, FILE-03): it writes, reads, copies and deletes one small object, and
fails on a store that ignores conditional copies."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from app.kernel.diagnostics import IntegrationInfo, IntegrationKey, IntegrationMode, Outcome
from app.kernel.errors import ProviderRejectedError
from app.kernel.tenancy import ContextKind, TenantContext
from app.modules.files.adapters.local import LocalFileStore
from app.modules.files.ports import FileStore
from app.modules.files.probe import FilesProbe
from tests.files_s3_stub import s3_stub
from tests.unit.test_files_s3 import store as s3_store

INFO = IntegrationInfo(IntegrationKey.FILES, "S3-compatible store", IntegrationMode.SANDBOX, ())


class _Now:
    def now(self) -> datetime:
        return datetime.now(UTC)


@pytest.fixture(name="local")
def local_fixture(tmp_path: Path) -> LocalFileStore:
    return LocalFileStore(directory=tmp_path / "store", public_url="http://localhost/x", clock=_Now())


@pytest.fixture(name="ctx")
def ctx_fixture() -> TenantContext:
    return TenantContext(uuid4(), "user_alice", ContextKind.PERSONAL)


def check(store: FileStore, ctx: TenantContext) -> tuple[Outcome, str | None]:
    verdict = FilesProbe(INFO, store).check(ctx)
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
