"""Wiring for CSV import and export."""

from __future__ import annotations

from dataclasses import dataclass

from app.kernel.http.auth import AuthDeps
from app.kernel.row_formats import RowFormats
from app.kernel.wiring import Contribution, Kernel
from app.modules.import_export.adapters import RequestRowWrites
from app.modules.import_export.routes import build_router
from app.modules.import_export.service import ImportExportService
from app.modules.import_export.settings import ImportExportSettings


@dataclass
class ImportExportModule:
    service: ImportExportService
    # What the modules declared (``Contribution.row_formats``): the composition registers them once every module is
    # built, and the service reads them at each request.
    formats: RowFormats
    contribution: Contribution


def build_import_export(settings: ImportExportSettings, kernel: Kernel, auth: AuthDeps) -> ImportExportModule:
    formats = RowFormats()
    service = ImportExportService(
        formats,
        RequestRowWrites(kernel.database, kernel.store),
        kernel.rate_limiter,
        kernel.clock,
        max_import_rows=settings.import_export_max_import_rows,
        max_export_rows=settings.import_export_max_export_rows,
        imports_per_user_per_hour=settings.import_export_imports_per_user_per_hour,
        checks_per_user_per_minute=settings.import_export_checks_per_user_per_minute,
        exports_per_user_per_minute=settings.import_export_exports_per_user_per_minute,
        max_concurrent_runs=settings.import_export_max_concurrent_runs,
    )
    router = build_router(
        service, auth, kernel.request_transaction, kernel.limit_writes(auth), kernel.idempotent_creates
    )
    return ImportExportModule(service, formats, Contribution(routers=[router]))
