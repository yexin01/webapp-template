"""``python -m app.modules.files.adapters.child <declared type> <memory>``: reads a file's bytes from standard input
and writes what ``extraction`` makes of them, as JSON, to standard output.

The process starts without the API's environment and ends with the file. It may use only so much memory where the
system can bound it, and leaves no core dump, which would hold the file.
"""

from __future__ import annotations

import contextlib
import json
import sys


def limit_resources(memory_bytes: int) -> None:
    try:
        import resource
    except ImportError:  # pragma: no cover - not a POSIX system
        return
    for limit, value in ((resource.RLIMIT_CORE, 0), (resource.RLIMIT_AS, memory_bytes)):
        with contextlib.suppress(ValueError, OSError):  # macOS refuses a limit on the address space
            resource.setrlimit(limit, (value, resource.getrlimit(limit)[1]))


def main(arguments: list[str]) -> None:
    declared_type, memory_bytes = arguments[0], int(arguments[1])
    limit_resources(memory_bytes)
    from app.modules.files.adapters.extraction import extract

    result = extract(sys.stdin.buffer.read(), declared_type)
    answer = {
        "status": result.status,
        "code": result.code,
        "detected_type": result.detected_type,
        "parts": result.parts,
    }
    sys.stdout.write(json.dumps(answer))


if __name__ == "__main__":
    main(sys.argv[1:])
