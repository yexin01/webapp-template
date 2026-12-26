"""Reading the audit log (AUD-01 to AUD-08): who may, where a page ends, and what an entry shows and exports.

The kernel and other modules write the entries (ADM-01); this module only reads them, and knows no action by name.
Every string of a row is treated as text from outside when it is shown or exported (``app.kernel.text``).
"""

from __future__ import annotations

import base64
import binascii
import csv
import io
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from uuid import UUID

from app.kernel.authorization import ADMIN_ONLY, Permission
from app.kernel.errors import InvalidRequestError
from app.kernel.text import one_line

# A user reads their own entries of their personal context; an organization's are its administrators' (AUD-01, AUD-02).
# The database decides the same (supabase/migrations/20261226000200_audit_log_reading.sql).
AUDIT_READ = Permission("audit_log:read", personal=True, org_roles=ADMIN_ONLY)
AUDIT_EXPORT = Permission("audit_log:export", personal=True, org_roles=ADMIN_ONLY)

# The most characters of one value that is shown or exported: the writers' values are short names and IDs.
MAX_TEXT = 1_000
# The bounds of one export (AUD-05).
EXPORT_MAX_RANGE = timedelta(days=31)
# 31 days of a calendar, from one midnight to another, last an hour longer where the clocks were turned back among
# them: the page asks for whole days of the reader's own calendar, and sends the two moments without their time zone.
EXPORT_CLOCK_CHANGE = timedelta(hours=1)
EXPORT_MAX_ENTRIES = 10_000
# As the content stands in the JSON answer: under the 4.5 MB a response may hold on the platform.
EXPORT_MAX_BYTES = 4_000_000
EXPORTS_PER_HOUR = 10


class AuditOutcome(StrEnum):
    ALLOWED = "allowed"
    DENIED = "denied"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class AuditExportFormat(StrEnum):
    CSV = "csv"
    JSONL = "jsonl"


@dataclass(frozen=True, slots=True)
class Filters:
    """What a reader asks for. ``since`` is included, ``until`` is not."""

    action: str | None = None
    actor: UUID | None = None
    target_type: str | None = None
    outcome: AuditOutcome | None = None
    since: datetime | None = None
    until: datetime | None = None


@dataclass(frozen=True, slots=True)
class Entry:
    id: int
    occurred_at: datetime
    # The internal user ID; None when none did it (an operator's command) or once that user's row is gone.
    actor_user_id: UUID | None
    action: str
    target_type: str | None
    target_id: str | None
    outcome: AuditOutcome
    request_id: str | None
    # Whether someone acted for the user (ADM-03). Who, is not read.
    impersonated: bool


@dataclass(frozen=True, slots=True)
class Position:
    """Where a page ends: the next one holds what is older, by ``(occurred_at, id)``. A position, not a count, so
    entries written meanwhile move nothing (AUD-04)."""

    occurred_at: datetime
    id: int


def encode_position(position: Position) -> str:
    raw = f"{position.occurred_at.isoformat()}|{position.id}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_position(value: str | None) -> Position | None:
    if not value:
        return None
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)).decode()
        occurred_at, _, ident = raw.partition("|")
        position = Position(datetime.fromisoformat(occurred_at), int(ident))
        if position.occurred_at.tzinfo is None or not 0 < position.id < 2**63:
            raise ValueError("not a position")
    except (binascii.Error, UnicodeDecodeError, ValueError) as exc:
        raise InvalidRequestError("The pagination cursor is invalid.") from exc
    return position


def shown(entry: Entry) -> Entry:
    """``entry`` with each of its strings on one line, without the characters that hide or reorder text (AUD-06)."""
    return replace(
        entry,
        action=one_line(entry.action, MAX_TEXT),
        target_type=None if entry.target_type is None else one_line(entry.target_type, MAX_TEXT),
        target_id=None if entry.target_id is None else one_line(entry.target_id, MAX_TEXT),
        request_id=None if entry.request_id is None else one_line(entry.request_id, MAX_TEXT),
    )


def export_range(since: datetime | None, until: datetime | None, now: datetime) -> tuple[datetime, datetime]:
    """The range an export covers, its start included and its end not (AUD-05): an end left out is now, a start left out
    is 31 days before the end. A longer one is refused, never cut."""
    end = until or now
    try:
        start = since or end - EXPORT_MAX_RANGE
    except OverflowError as exc:
        raise InvalidRequestError("The range of an export must end after it begins.") from exc
    if start >= end:
        raise InvalidRequestError("The range of an export must end after it begins.")
    if end - start > EXPORT_MAX_RANGE + EXPORT_CLOCK_CHANGE:
        raise InvalidRequestError(f"An export covers at most {EXPORT_MAX_RANGE.days} days: give since and until.")
    return start, end


COLUMNS = (
    "id",
    "occurred_at",
    "actor_user_id",
    "action",
    "target_type",
    "target_id",
    "outcome",
    "request_id",
    "impersonated",
)
# Where a spreadsheet would read a formula: at the start of a cell, or after a ";" (where some split a line), past any
# space and any double quote. A quote there opens a cell of its own, whose formula starts after it. The signs are those
# of OWASP's note on CSV injection, their full-width forms included.
_FORMULA = re.compile(r'(^|;)(?=[\s"]*[=+\-@\t\r\n\uff1d\uff0b\uff0d\uff20])')


def csv_cell(value: str) -> str:
    """``value`` as a CSV cell that no spreadsheet runs: a quote stands before what would start a formula (AUD-07)."""
    return _FORMULA.sub(r"\1'", value)


def render(export_format: AuditExportFormat, entries: Sequence[Entry]) -> tuple[str, int]:
    """The content of an export of ``entries`` and how many of them it holds, from the first: at most
    ``EXPORT_MAX_ENTRIES``, and no more than ``EXPORT_MAX_BYTES`` of the answer (never fewer than one)."""
    pieces = [_csv_line(COLUMNS)] if export_format is AuditExportFormat.CSV else []
    size = sum(map(_size_in_answer, pieces))
    count = 0
    for entry in entries[:EXPORT_MAX_ENTRIES]:
        record = _record(entry)
        if export_format is AuditExportFormat.CSV:
            piece = _csv_line([csv_cell(_cell(value)) for value in record.values()])
        else:
            piece = json.dumps(record, ensure_ascii=False) + "\n"
        size += _size_in_answer(piece)
        if size > EXPORT_MAX_BYTES and count:
            break
        pieces.append(piece)
        count += 1
    return "".join(pieces), count


def _record(entry: Entry) -> dict[str, object]:
    return {
        "id": entry.id,
        "occurred_at": entry.occurred_at.astimezone(UTC).isoformat(),
        "actor_user_id": None if entry.actor_user_id is None else str(entry.actor_user_id),
        "action": entry.action,
        "target_type": entry.target_type,
        "target_id": entry.target_id,
        "outcome": entry.outcome.value,
        "request_id": entry.request_id,
        "impersonated": entry.impersonated,
    }


def _cell(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return "" if value is None else str(value)


def _csv_line(cells: Sequence[str]) -> str:
    line = io.StringIO()
    csv.writer(line, quoting=csv.QUOTE_ALL, lineterminator="\r\n").writerow(cells)
    return line.getvalue()


def _size_in_answer(piece: str) -> int:
    """The bytes ``piece`` takes inside a JSON string, as the response writes it."""
    return len(json.dumps(piece, ensure_ascii=False).encode()) - 2
