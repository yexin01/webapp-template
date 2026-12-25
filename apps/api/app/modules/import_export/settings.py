"""The bounds of CSV import and export (CSV-03, CSV-06): the rows of one file, how often one user reads or writes
files, and the files worked on at once."""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.kernel.infrastructure.reservations import Reservation


class ImportExportSettings(BaseModel):
    # The most rows of one import: each is made by the module's create, in one request.
    import_export_max_import_rows: int = Field(default=1_000, ge=1, le=10_000)
    # The most rows of one export file; what is left is in the next file.
    import_export_max_export_rows: int = Field(default=10_000, ge=1, le=100_000)
    import_export_imports_per_user_per_hour: int = Field(default=10, ge=1, le=10_000)
    import_export_checks_per_user_per_minute: int = Field(default=20, ge=1, le=600)
    import_export_exports_per_user_per_minute: int = Field(default=6, ge=1, le=600)
    # Files read or written at once per API instance, each held in memory; past that, 429.
    import_export_max_concurrent_runs: int = Field(default=2, ge=1, le=16)


def import_export_reservations(s: ImportExportSettings) -> list[Reservation]:
    """The request threads a run may hold beyond its request's own: none."""
    return [
        Reservation(
            "IMPORT_EXPORT_MAX_CONCURRENT_RUNS",
            0,
            "a file is read and written on its request's own thread, which request admission already counts",
        )
    ]
