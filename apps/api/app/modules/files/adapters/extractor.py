"""The ``Extractor``: ``extraction`` in a child process of the same interpreter (FILE-06, T-31).

A hostile file meets a process that is killed after ``FILES_EXTRACT_SECONDS``, gets no setting or secret of the API in
its environment, and takes its memory limit and its crashes with it. It bounds time and memory and no more: the child
is not a sandbox, it runs as the same user. A file is never read in the API's process: where no child can be started,
or SIGTERM or SIGINT stops one, the outbox tries again.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import sys
from collections.abc import Sequence  # pack:ocr
from pathlib import Path

from app.modules.files.domain import Extraction, FileCode, FileStatus, unreadable
from app.modules.files.ports import ExtractionError, ExtractionPostponedError

logger = logging.getLogger(__name__)

# Address space of one child. Up to five read at once on an instance (the four places of slow events, and one more in a
# drain), so together at most 1,600 MiB beside the application, on a function of 2 GB (Vercel's default:
# vercel.com/docs/functions/limitations, read 2026-12-22). The largest ordinary files measured took 211 MiB (2026-12-22,
# Linux arm64, local); a file that needs more than this is ``too_large``.
MEMORY_BYTES = 320 * 1024 * 1024
_APPLICATION = Path(__file__).resolve().parents[4]  # the folder that holds ``app``


class ChildProcessExtractor:
    def __init__(self, *, timeout_seconds: float, memory_bytes: int = MEMORY_BYTES) -> None:
        self._timeout = timeout_seconds
        self.command = [sys.executable, "-P", "-m", "app.modules.files.adapters.child"]
        self._memory = memory_bytes

    def environment(self) -> dict[str, str]:
        """What the child needs to import this application and its libraries, and nothing else."""
        path = os.pathsep.join([str(_APPLICATION), *(entry for entry in sys.path if entry)])
        kept = {name: os.environ[name] for name in ("LD_LIBRARY_PATH", "SYSTEMROOT") if name in os.environ}
        return {**kept, "PYTHONPATH": path}

    # pack:ocr:start
    def from_scan(self, pages: Sequence[str], *, of_pages: int, detected_type: str) -> Extraction:
        """The pages a recognizer read, as parts labelled "Page 3 (scan)" within the bounds of any file (OCR-03): a
        scan of ``of_pages`` pages of which fewer were read says so in the label of its last part."""
        # Here, not with the module's imports: the package of the parts imports every reader and its library, which
        # the child process needs and the start of the API does not.
        from app.modules.files.adapters.extraction.common import Parts, UnreadableError

        parts = Parts()
        try:
            for number, text in enumerate(pages, start=1):
                parts.add(f"Page {number} (scan)", text)
        except UnreadableError as refusal:
            return unreadable(refusal.code, detected_type)
        if not parts.found:
            return unreadable(FileCode.NO_TEXT, detected_type)
        if of_pages > len(pages):
            label, text = parts.found[-1]
            first = "the first" if len(pages) == 1 else f"the first {len(pages)}"
            parts.found[-1] = (f"{label}, {first} of {of_pages} pages", text)
        return Extraction(FileStatus.READY, None, detected_type, tuple(parts.found))

    # pack:ocr:end

    def extract(self, data: bytes, declared_type: str) -> Extraction:
        try:
            done = subprocess.run(  # noqa: S603 - this interpreter, this module, and a type from the allowed list
                [*self.command, declared_type, str(self._memory)],
                input=data,
                capture_output=True,
                env=self.environment(),
                timeout=self._timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return unreadable(FileCode.TOO_SLOW, None)
        except OSError as error:
            logger.warning(
                "files_extraction_no_child", extra={"error_type": type(error).__name__, "errno": error.errno}
            )
            raise ExtractionPostponedError("no child process could be started to read the file") from None
        if -done.returncode in (signal.SIGTERM, signal.SIGINT):  # a shutdown, which says nothing about the file
            raise ExtractionPostponedError("the extraction process was stopped")
        if done.returncode < 0:  # killed: for its memory, or by what the file broke
            crashed = -done.returncode in (signal.SIGSEGV, signal.SIGBUS, signal.SIGILL)
            return unreadable(FileCode.DAMAGED if crashed else FileCode.TOO_LARGE, None)
        if done.returncode > 0:
            raise ExtractionError(f"the extraction process ended with status {done.returncode}")
        try:
            answer = json.loads(done.stdout)
            code = answer["code"]
            return Extraction(
                FileStatus(answer["status"]),
                FileCode(code) if code is not None else None,
                answer["detected_type"],
                tuple((str(label), str(text)) for label, text in answer["parts"]),
                int(answer.get("pages", 0)),  # pack:ocr
            )
        except (ValueError, KeyError, TypeError):
            # ``from None``: the error would quote the output, which holds the file's text.
            raise ExtractionError("the extraction process answered nothing readable") from None
