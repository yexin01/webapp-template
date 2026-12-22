"""The ``Extractor``: ``extraction`` in a child process of the same interpreter (FILE-06, T-31).

A hostile file meets a process that is killed after ``FILES_EXTRACT_SECONDS``, holds no setting or secret of the API,
and takes its memory limit and its crashes with it. Where no process can be started, the file is read in the handler,
still within the bounds on its size and content, and a warning says so once.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import sys
from pathlib import Path

from app.modules.files.adapters.extraction import extract
from app.modules.files.domain import Extraction, FileCode, FileStatus, unreadable

logger = logging.getLogger(__name__)

# Address space of the child, which pypdf and the interpreter fit in many times over.
MEMORY_BYTES = 1024 * 1024 * 1024
_APPLICATION = Path(__file__).resolve().parents[4]  # the folder that holds ``app``


class ExtractionError(Exception):
    """The child did not answer: the outbox tries again."""


class ChildProcessExtractor:
    def __init__(self, *, timeout_seconds: float, memory_bytes: int = MEMORY_BYTES) -> None:
        self._timeout = timeout_seconds
        self.command = [sys.executable, "-P", "-m", "app.modules.files.adapters.child"]
        self._memory = memory_bytes
        self._warned = False

    def environment(self) -> dict[str, str]:
        """What the child needs to import this application and its libraries, and nothing else."""
        path = os.pathsep.join([str(_APPLICATION), *(entry for entry in sys.path if entry)])
        kept = {name: os.environ[name] for name in ("LD_LIBRARY_PATH", "SYSTEMROOT") if name in os.environ}
        return {**kept, "PYTHONPATH": path}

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
        except OSError:
            if not self._warned:
                self._warned = True
                logger.warning("files_extraction_in_process", extra={"reason": "no child process could be started"})
            return extract(data, declared_type)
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
            )
        except (ValueError, KeyError, TypeError):
            # ``from None``: the error would quote the output, which holds the file's text.
            raise ExtractionError("the extraction process answered nothing readable") from None
