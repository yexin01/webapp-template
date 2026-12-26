"""What an export makes of a value, and where a page ends (AUD-04, AUD-05, AUD-07): the rules alone, no database."""

from __future__ import annotations

import csv
import itertools
import json
import uuid
from datetime import UTC, datetime, timedelta, timezone

import pytest

from app.kernel.errors import InvalidRequestError
from app.modules.audit import domain
from app.modules.audit.domain import (
    AuditExportFormat,
    AuditOutcome,
    Entry,
    Position,
    csv_cell,
    decode_position,
    encode_position,
    render,
    shown,
)
from tests.cpu_budget import within


@pytest.mark.parametrize(
    ("value", "cell"),
    [
        ("=1", "'=1"),
        ("+1", "'+1"),
        ("-1", "'-1"),
        ("@a", "'@a"),
        ("\t=1", "'\t=1"),
        ("\r", "'\r"),
        ("\n@a", "'\n@a"),
        (" =1", "' =1"),
        ("\uff1d1", "'\uff1d1"),
        ("\uff0b1", "'\uff0b1"),
        ("\uff0d1", "'\uff0d1"),
        ("\uff20a", "'\uff20a"),
        ("a;=1", "a;'=1"),
        ("a;  -1;+2", "a;'  -1;'+2"),
        (";=1", ";'=1"),
        # A quote after a ";" opens a cell of its own where a line is split there: what follows it is what would run.
        ('a;"=1', "a;'\"=1"),
        ('a; " -1', "a;' \" -1"),
        ("a=1", "a=1"),
        ("project:create", "project:create"),
        ("", ""),
    ],
)
def test_a_quote_stands_before_what_a_spreadsheet_would_run(value: str, cell: str) -> None:
    assert csv_cell(value) == cell


@pytest.mark.parametrize("separator", [",", ";"])
def test_no_cell_of_the_file_starts_a_formula_wherever_a_spreadsheet_splits_its_lines(separator: str) -> None:
    """The file is read whole, as a spreadsheet of either separator reads it: a cell of its own is what would run."""
    pieces = ['"', ";", " ", "=", "a", ",", "'"]
    values = ["".join(chosen) for length in range(1, 5) for chosen in itertools.product(pieces, repeat=length)]
    # Two text cells beside each other, since a quote that one value leaves open reaches into the next.
    entries = [entry(n, action=value, target_id=values[-n - 1]) for n, value in enumerate(values)]
    content, count = render(AuditExportFormat.CSV, entries)
    assert count == len(entries)

    for line in content.split("\r\n"):
        cells = next(csv.reader([line], delimiter=separator), [])
        assert not [cell for cell in cells if cell.lstrip().startswith("=")], line


def entry(number: int, **values: object) -> Entry:
    given = {
        "id": number,
        "occurred_at": datetime(2026, 6, 1, tzinfo=UTC),
        "actor_user_id": uuid.UUID(int=1),
        "action": "thing:done",
        "target_type": None,
        "target_id": None,
        "outcome": AuditOutcome.SUCCEEDED,
        "request_id": None,
        "impersonated": False,
    }
    return Entry(**{**given, **values})  # type: ignore[arg-type]


@pytest.mark.parametrize("export_format", AuditExportFormat)
def test_an_export_ends_before_it_grows_past_its_bytes(
    export_format: AuditExportFormat, monkeypatch: pytest.MonkeyPatch
) -> None:
    entries = [entry(number) for number in range(50, 0, -1)]
    whole, everything = render(export_format, entries)
    monkeypatch.setattr(domain, "EXPORT_MAX_BYTES", len(json.dumps(whole).encode()) // 2)

    part, count = render(export_format, entries)

    assert everything == 50
    assert 0 < count < 50
    assert len(json.dumps(part, ensure_ascii=False).encode()) - 2 <= domain.EXPORT_MAX_BYTES
    assert whole.startswith(part)


@pytest.mark.parametrize("export_format", AuditExportFormat)
def test_an_export_holds_at_least_one_entry_however_little_it_may_hold(
    export_format: AuditExportFormat, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A part of nothing would be followed by the same part again, for good."""
    monkeypatch.setattr(domain, "EXPORT_MAX_BYTES", 1)

    assert render(export_format, [entry(2), entry(1)])[1] == 1
    assert render(export_format, [])[1] == 0


def test_an_export_holds_at_most_its_number_of_entries(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(domain, "EXPORT_MAX_ENTRIES", 3)

    content, count = render(AuditExportFormat.JSONL, [entry(number) for number in range(5, 0, -1)])

    assert count == 3
    assert [json.loads(line)["id"] for line in content.splitlines()] == [5, 4, 3]


def test_a_position_is_read_back_as_it_was_written() -> None:
    position = Position(datetime(2026, 6, 1, 12, 0, 0, 1, tzinfo=UTC), 2**63 - 1)

    assert decode_position(encode_position(position)) == position
    assert decode_position(None) is None
    assert decode_position("") is None


@pytest.mark.parametrize("cursor", ["!", "bm90aGluZw", "____", "MjAyNi0wNi0wMXwx"])
def test_text_that_is_no_position_is_refused(cursor: str) -> None:
    with pytest.raises(InvalidRequestError):
        decode_position(cursor)


def test_an_export_of_very_long_values_takes_work_that_grows_with_their_length_only() -> None:
    """What a row holds is a writer's, with no bound in the database. Cleaning it and guarding it against formulas go
    over it once: a step that went over a run of spaces and quotes again for each place in it would take minutes.
    ``shown`` cuts a value before the guard sees it, so the guard is also given one whole: it does not lean on the cut."""
    long = ";" + ' "' * 200_000  # no sign at the end: every place in the run is one the guard could start from
    uncut = ";" + ' "' * 20_000  # short enough that a guard with the square of it fails in seconds, not hours

    def work() -> tuple[str, str]:
        cleaned = entry(1, action=long, target_type=long, target_id=long, request_id=long)
        whole = entry(1, action=uncut, target_type=uncut, target_id=uncut, request_id=uncut)
        return (
            render(AuditExportFormat.CSV, [domain.shown(cleaned)])[0],
            render(AuditExportFormat.CSV, [whole])[0],
        )

    assert [content.count("\r\n") for content in within(1.0, work)] == [2, 2]


def test_a_value_is_shown_up_to_1000_characters() -> None:
    cut = shown(entry(1, action="a" * 1001, target_type="b" * 1001, target_id="c" * 1001, request_id="d" * 1001))
    lengths = [len(value or "") for value in (cut.action, cut.target_type, cut.target_id, cut.request_id)]
    assert lengths == [1000] * 4


def test_an_export_says_its_times_in_utc_whatever_zone_the_database_answers_in() -> None:
    at = datetime(2026, 6, 1, 2, 30, tzinfo=timezone(timedelta(hours=2)))
    content, _ = render(AuditExportFormat.JSONL, [entry(1, occurred_at=at)])
    assert json.loads(content)["occurred_at"] == "2026-06-01T00:30:00+00:00"
