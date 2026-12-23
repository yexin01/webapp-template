"""Extraction in a process of its own (FILE-06, T-31): killed on time, without the API's environment, and never in the
API's process: where no child can be started, or one is stopped from outside, nothing is read and the outbox tries
again."""

from __future__ import annotations

import errno
import logging
import signal
import subprocess
import sys
from typing import Any

import pytest

from app.modules.files.adapters import extractor as runner
from app.modules.files.adapters.extraction import extract
from app.modules.files.adapters.extractor import ChildProcessExtractor
from app.modules.files.domain import DOCX, FileCode, FileStatus
from app.modules.files.ports import ExtractionError, ExtractionPostponedError
from tests.files_documents import docx, paragraph, raw_pdf

DOCUMENT = docx(paragraph("From a child", "Heading1") + paragraph("Grüße — ✓"))


def test_the_child_reads_what_the_handler_would() -> None:
    result = ChildProcessExtractor(timeout_seconds=60).extract(DOCUMENT, DOCX)
    assert result == extract(DOCUMENT, DOCX)
    assert result.parts == (("From a child", "From a child\nGrüße — ✓"),)
    assert ChildProcessExtractor(timeout_seconds=60).extract(b"\x89PNG", "text/plain").code is FileCode.UNSUPPORTED_TYPE


def test_a_child_that_takes_too_long_is_killed() -> None:
    result = ChildProcessExtractor(timeout_seconds=0.01).extract(DOCUMENT, DOCX)
    assert (result.status, result.code, result.parts) == (FileStatus.FAILED, FileCode.TOO_SLOW, ())


@pytest.mark.skipif(sys.platform != "linux", reason="only Linux bounds the child's memory")
def test_a_file_that_takes_more_memory_than_the_child_may_use_is_too_large() -> None:
    """FILE-06, T-31: a library's own bound can come too late. pypdf 7.3.0 cuts a character map at every ``<`` before
    it counts anything, so these few kilobytes of a PDF ask for more than 700 MB: the child's limit stops them."""
    data = raw_pdf(b"BT /F1 12 Tf (a) Tj ET", to_unicode=b"beginbfchar\n" + b"<00>" * 6_000_000 + b"\nendbfchar")
    assert len(data) < 30_000
    result = ChildProcessExtractor(timeout_seconds=60).extract(data, "application/pdf")
    assert (result.status, result.code) == (FileStatus.FAILED, FileCode.TOO_LARGE)


def fake_run(returncode: int, stdout: bytes = b"") -> Any:
    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(command, returncode, stdout, b"Traceback: SECRET CONTENT")

    return run


@pytest.mark.parametrize(
    ("returncode", "code"), [(-9, FileCode.TOO_LARGE), (-6, FileCode.TOO_LARGE), (-11, FileCode.DAMAGED)]
)
def test_a_child_killed_by_the_system_fails_the_file(
    monkeypatch: pytest.MonkeyPatch, returncode: int, code: FileCode
) -> None:
    """Killed for its memory, or crashed: the file is what did it."""
    monkeypatch.setattr(runner.subprocess, "run", fake_run(returncode))
    result = ChildProcessExtractor(timeout_seconds=60).extract(DOCUMENT, DOCX)
    assert (result.status, result.code) == (FileStatus.FAILED, code)


@pytest.mark.parametrize(("returncode", "stdout"), [(1, b""), (0, b"not json"), (0, b'{"status": "ready"}')])
def test_a_child_that_fails_otherwise_raises_without_its_output(
    monkeypatch: pytest.MonkeyPatch, returncode: int, stdout: bytes
) -> None:
    """The outbox retries it; neither the error nor its cause carries what the child printed (FILE-09)."""
    monkeypatch.setattr(runner.subprocess, "run", fake_run(returncode, stdout))
    with pytest.raises(ExtractionError) as failed:
        ChildProcessExtractor(timeout_seconds=60).extract(DOCUMENT, DOCX)
    assert "SECRET" not in str(failed.value)
    assert failed.value.__cause__ is None


@pytest.mark.parametrize(
    "error",
    [OSError(errno.EAGAIN, "no process"), OSError(errno.ENOMEM, "no memory"), PermissionError("fork not permitted")],
    ids=["no process left", "no memory left", "not permitted"],
)
def test_where_no_child_can_be_started_nothing_is_read_and_a_warning_says_so(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, error: OSError
) -> None:
    """A file from outside is never parsed in the API's process, which has its settings and no bound on time or
    memory."""

    def refuse(*args: Any, **kwargs: Any) -> None:
        raise error

    monkeypatch.setattr(runner.subprocess, "run", refuse)
    with caplog.at_level(logging.WARNING), pytest.raises(ExtractionPostponedError):
        ChildProcessExtractor(timeout_seconds=60).extract(DOCUMENT, DOCX)
    assert [r.message for r in caplog.records] == ["files_extraction_no_child"]


@pytest.mark.parametrize("stopped_by", [signal.SIGTERM, signal.SIGINT], ids=["SIGTERM", "SIGINT"])
def test_a_child_stopped_from_outside_is_tried_again(monkeypatch: pytest.MonkeyPatch, stopped_by: int) -> None:
    """A shutdown ends the child too: that says nothing about the file."""
    monkeypatch.setattr(runner.subprocess, "run", fake_run(-stopped_by))
    with pytest.raises(ExtractionPostponedError):
        ChildProcessExtractor(timeout_seconds=60).extract(DOCUMENT, DOCX)


def test_the_child_gets_no_setting_or_secret_of_the_api(monkeypatch: pytest.MonkeyPatch) -> None:
    """A file that broke a reader would otherwise run beside the database URL and the provider keys (T-31)."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://secret")
    monkeypatch.setenv("CLERK_SECRET_KEY", "sk_secret")
    seen: dict[str, Any] = {}
    real = subprocess.run

    def spy(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        seen.update(kwargs, command=command)
        return real(command, **kwargs)

    monkeypatch.setattr(runner.subprocess, "run", spy)
    assert ChildProcessExtractor(timeout_seconds=60).extract(DOCUMENT, DOCX).status is FileStatus.READY
    assert set(seen["env"]) <= {"PYTHONPATH", "LD_LIBRARY_PATH", "SYSTEMROOT"}
    assert "-P" in seen["command"]
    assert seen["timeout"] == 60


def test_the_child_limits_its_own_memory() -> None:
    """Where the system has such a limit (Linux); elsewhere the time and size bounds remain."""
    probe = (
        "import resource\n"
        "from app.modules.files.adapters.child import limit_resources\n"
        "limit_resources(512 * 1024 * 1024)\n"
        "print(resource.getrlimit(resource.RLIMIT_AS)[0], resource.getrlimit(resource.RLIMIT_CORE)[0])\n"
    )
    reader = ChildProcessExtractor(timeout_seconds=60)
    done = subprocess.run(  # noqa: S603 - the test's own interpreter
        [reader.command[0], "-P", "-c", probe], env=reader.environment(), capture_output=True, check=True, timeout=60
    )
    memory, core = done.stdout.split()
    assert int(core) == 0
    if sys.platform == "linux":
        assert int(memory) == 512 * 1024 * 1024
