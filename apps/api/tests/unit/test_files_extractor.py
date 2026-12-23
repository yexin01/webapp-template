"""Extraction in a process of its own (FILE-06, T-31): killed on time, without the API's environment, and never in the
API's process: where no child can be started, or one is stopped from outside, nothing is read and the outbox tries
again."""

from __future__ import annotations

import errno
import json
import logging
import signal
import subprocess
import sys
from collections.abc import Callable
from typing import Any

import pytest

from app.modules.files.adapters import child
from app.modules.files.adapters import extractor as runner
from app.modules.files.adapters.extraction import extract
from app.modules.files.adapters.extractor import ChildProcessExtractor
from app.modules.files.domain import DOCX, FileCode, FileStatus
from app.modules.files.ports import ExtractionError, ExtractionPostponedError
from tests.files_documents import docx, paragraph, pdf, raw_pdf

DOCUMENT = docx(paragraph("From a child", "Heading1") + paragraph("Grüße — ✓"))


def test_the_child_reads_what_the_handler_would() -> None:
    result = ChildProcessExtractor(timeout_seconds=60).extract(DOCUMENT, DOCX)
    assert result == extract(DOCUMENT, DOCX)
    assert result.parts == (("From a child", "From a child\nGrüße — ✓"),)
    assert ChildProcessExtractor(timeout_seconds=60).extract(b"\x89PNG", "text/plain").code is FileCode.UNSUPPORTED_TYPE


def test_a_child_that_takes_too_long_is_killed() -> None:
    result = ChildProcessExtractor(timeout_seconds=0.01).extract(DOCUMENT, DOCX)
    assert (result.status, result.code, result.parts) == (FileStatus.FAILED, FileCode.TOO_SLOW, ())


def arrays_on_the_second_page() -> bytes:
    """8 MB of three pages: the second one's dictionary holds four million empty arrays in arrays, which no bound of
    pypdf counts together."""
    inner = b"[" + b"[]" * 100_000 + b"]"
    return pdf(["first", "second", "third"], second_page=b"/Big [" + inner * 40 + b"]")


def map_cut_before_it_is_counted() -> bytes:
    """A few kilobytes: a character map that pypdf 7.3.0 cuts at every ``<`` before it counts anything."""
    return raw_pdf(b"BT /F1 12 Tf (a) Tj ET", to_unicode=b"<00>" * 6_000_000)


@pytest.mark.skipif(sys.platform != "linux", reason="only Linux bounds the child's memory")
@pytest.mark.parametrize(
    ("build", "parts"),
    [(arrays_on_the_second_page, 3), (map_cut_before_it_is_counted, 1)],
    ids=["arrays in a page's dictionary", "a character map"],
)
def test_a_file_that_takes_more_memory_than_the_child_may_use_is_too_large(
    build: Callable[[], bytes], parts: int
) -> None:
    """FILE-06, T-31: with room the file is read whole, so it is the child's limit and nothing else that ends it. It
    ends as too large, never as read with a page missing."""
    data = build()
    roomy = ChildProcessExtractor(timeout_seconds=120, memory_bytes=4 * 1024**3).extract(data, "application/pdf")
    assert (roomy.status, len(roomy.parts)) == (FileStatus.READY, parts), roomy.code
    result = ChildProcessExtractor(timeout_seconds=60).extract(data, "application/pdf")
    assert (result.status, result.code, result.parts) == (FileStatus.FAILED, FileCode.TOO_LARGE, ())


@pytest.mark.parametrize(
    "holding",
    [b"/X [ /Boom ]", b"/X << /Y << /Z /Boom >> >>", b"/X /Boom"],
    ids=["an array in a page's dictionary", "a dictionary in a dictionary", "the page's dictionary"],
)
def test_memory_that_runs_out_and_is_caught_is_still_too_large(holding: bytes) -> None:
    """FILE-06, T-31: pypdf catches a ``MemoryError`` inside an object and goes on with what it had read, so that a
    page can be missing. The reading process notices it was raised, wherever it was caught."""
    program = (  # the child, in which reading the name /Boom runs out of memory
        "from pypdf.generic import NameObject\n"
        "from app.modules.files.adapters.child import main\n"
        "read = NameObject.read_from_stream\n"
        "def run_out(stream, pdf):\n"
        "    name = read(stream, pdf)\n"
        "    if name == '/Boom':\n"
        "        raise MemoryError\n"
        "    return name\n"
        "NameObject.read_from_stream = run_out\n"
        f"main(['application/pdf', '{runner.MEMORY_BYTES}'])\n"
    )
    reader = ChildProcessExtractor(timeout_seconds=60)
    done = subprocess.run(  # noqa: S603 - the test's own interpreter
        [reader.command[0], "-P", "-c", program],
        input=pdf(["first", "second", "third"], second_page=holding),
        env=reader.environment(),
        capture_output=True,
        check=True,
        timeout=60,
    )
    answer = json.loads(done.stdout)
    assert (answer["status"], answer["code"], answer["parts"]) == ("failed", "too_large", [])


@pytest.mark.skipif(sys.platform != "linux", reason="only Linux bounds the child's memory")
def test_a_reading_that_came_to_the_memory_limit_is_too_large_though_nothing_was_raised() -> None:
    """FILE-06, T-31: with no memory left the watch cannot run, and a library may go on without saying anything. How
    far the process came still tells."""
    program = (  # the child, in which reading the name /Boom takes all but a mebibyte of what is left, and gives it back
        "import mmap\n"
        "from pypdf.generic import NameObject\n"
        "from app.modules.files.adapters.child import main\n"
        "read = NameObject.read_from_stream\n"
        "def take_it_all(stream, pdf):\n"
        "    name = read(stream, pdf)\n"
        "    if name == '/Boom':\n"
        "        used = next(int(line.split()[1]) for line in open('/proc/self/status') if line.startswith('VmSize'))\n"
        f"        mmap.mmap(-1, {runner.MEMORY_BYTES} - used * 1024 - 1024**2).close()\n"
        "    return name\n"
        "NameObject.read_from_stream = take_it_all\n"
        f"main(['application/pdf', '{runner.MEMORY_BYTES}'])\n"
    )
    reader = ChildProcessExtractor(timeout_seconds=60)
    done = subprocess.run(  # noqa: S603 - the test's own interpreter
        [reader.command[0], "-P", "-c", program],
        input=pdf(["first", "second", "third"], second_page=b"/X /Boom"),
        env=reader.environment(),
        capture_output=True,
        check=True,
        timeout=60,
    )
    answer = json.loads(done.stdout)
    assert (answer["status"], answer["code"], answer["parts"]) == ("failed", "too_large", [])


@pytest.mark.parametrize(
    ("error", "came"),
    [
        (MemoryError(), True),
        (OSError(errno.ENOMEM, "Cannot allocate memory"), True),
        (FileNotFoundError(errno.ENOENT, "No such file or directory"), False),
    ],
    ids=["no memory to ask with", "the system does not say", "not Linux"],
)
def test_a_reading_of_which_the_peak_cannot_be_read_came_to_the_limit(
    monkeypatch: pytest.MonkeyPatch, error: Exception, came: bool
) -> None:
    """FILE-06, T-31: the look at the peak needs a little memory too. Without any, the child must still answer, and
    not that the file was read."""

    def refuse(*_arguments: Any, **_options: Any) -> Any:
        raise error

    monkeypatch.setattr(child, "open", refuse, raising=False)
    assert child.came_to_the_limit() is came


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
