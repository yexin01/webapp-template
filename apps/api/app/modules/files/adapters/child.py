"""``python -m app.modules.files.adapters.child <declared type> <memory>``: reads a file's bytes from standard input
and writes what ``extraction`` makes of them, as JSON, to standard output.

The process starts without the API's environment and ends with the file. It may use only so much memory where the
system can bound it, and leaves no core dump, which would hold the file. A file that ran out of memory is
``too_large``, whatever a reader made of the rest.
"""

from __future__ import annotations

import contextlib
import json
import sys
from collections.abc import Callable
from types import CodeType

_LAST_ROOM = 4 * 1024**2  # with less than this left, there was no room to go on


def limit_resources(memory_bytes: int) -> None:
    try:
        import resource
    except ImportError:  # pragma: no cover - not a POSIX system
        return
    for limit, value in ((resource.RLIMIT_CORE, 0), (resource.RLIMIT_AS, memory_bytes)):
        with contextlib.suppress(ValueError, OSError):  # macOS refuses a limit on the address space
            resource.setrlimit(limit, (value, resource.getrlimit(limit)[1]))


def watch_memory() -> Callable[[], bool]:
    """Notes every ``MemoryError`` raised from here on, also one that is caught, and says afterwards whether there was
    one. pypdf catches them: inside an object that is inside a dictionary it goes on with what it had read by then, so
    a page can be missing from a file that then looks read."""
    ran_out = False

    def raised(_code: CodeType, _offset: int, error: BaseException) -> None:
        nonlocal ran_out
        if isinstance(error, MemoryError):  # nothing here takes memory, of which there may be none left
            ran_out = True

    tool = 3  # one of the two identifiers that sys.monitoring names no kind of tool for
    sys.monitoring.use_tool_id(tool, "files-memory")
    sys.monitoring.register_callback(tool, sys.monitoring.events.RAISE, raised)
    sys.monitoring.set_events(tool, sys.monitoring.events.RAISE)
    return lambda: ran_out


def came_to_the_limit() -> bool:
    """Whether the process has had all the memory it may have. ``watch_memory`` needs memory to run, so it can miss
    the very end of it, and a library that is not written in Python may go on without raising anything."""
    try:
        import resource

        limit = resource.getrlimit(resource.RLIMIT_AS)[0]
        with open("/proc/self/status", "rb") as status:  # as bytes: a codec would have to be imported
            peak = next(int(line.split()[1]) * 1024 for line in status if line.startswith(b"VmPeak:"))
    except (ImportError, FileNotFoundError, StopIteration):  # not Linux, the one system that bounds the memory
        return False
    except (MemoryError, OSError):  # no room even to ask, or no answer: a file is not read with that in doubt
        return True
    return limit != resource.RLIM_INFINITY and peak > limit - _LAST_ROOM


def main(arguments: list[str]) -> None:
    declared_type, memory_bytes = arguments[0], int(arguments[1])
    limit_resources(memory_bytes)
    from app.modules.files.adapters.extraction import extract
    from app.modules.files.domain import FileCode, unreadable

    data = sys.stdin.buffer.read()
    ran_out = watch_memory()
    result = extract(data, declared_type)
    if ran_out() or came_to_the_limit():
        result = unreadable(FileCode.TOO_LARGE, result.detected_type)
    answer = {
        "status": result.status,
        "code": result.code,
        "detected_type": result.detected_type,
        "parts": result.parts,
        "pages": result.pages,  # pack:ocr
    }
    sys.stdout.write(json.dumps(answer))


if __name__ == "__main__":
    main(sys.argv[1:])
