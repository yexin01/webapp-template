"""What other modules may use of files.

``FileService.get`` and ``list`` answer with the caller's rights (a ``TenantContext``). ``read_text`` is for a worker,
which has no caller: it compares the owner it gets with its own record. ``FileReady`` says a file's text is stored,
``FileFailed`` that nothing will read it (with the code), and ``FileDeleted`` that a request deleted a file. A file
that goes with its user or organization records no event, so a table that refers to a file does so with a foreign key
to ``app.files`` that cascades. An event names a file and its owner, and a handler reads again what it acts on.

A part's label says where it stands in the file ("Page 3"), except the one for no place (``NO_PLACE_LABEL``, numbered
when the text is long): ``names_no_place`` tells it from the others.

The type of ``FileDeleted`` (``files.file_deleted``) is a slow one, because the handler that deletes the object waits
for the store and an event is claimed as a whole: every subscriber runs on the places slow events have, and none should
be expected at once (ARCH-15).
"""

from app.modules.files.domain import (
    NO_PLACE_LABEL,
    File,
    FileCode,
    FileDeleted,
    FileFailed,
    FilePart,
    FileReady,
    FileStatus,
    FileText,
    names_no_place,
)
from app.modules.files.service import FileService

__all__ = [
    "NO_PLACE_LABEL",
    "File",
    "FileCode",
    "FileDeleted",
    "FileFailed",
    "FilePart",
    "FileReady",
    "FileService",
    "FileStatus",
    "FileText",
    "names_no_place",
]
