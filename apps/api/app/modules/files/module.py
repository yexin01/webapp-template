"""Wiring for the files module."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.kernel.diagnostics import IntegrationInfo, IntegrationKey, IntegrationMode
from app.kernel.http.app import API_PREFIX
from app.kernel.http.auth import AuthDeps
from app.kernel.http.own_threads import OwnThreads
from app.kernel.infrastructure.config import CoreSettings, Mode, secret
from app.kernel.jobs import Job
from app.kernel.ports import Clock
from app.kernel.public_events import PublicEvent  # pack:outgoing-webhooks
from app.kernel.wiring import Contribution, Kernel, Subscription, pick
from app.modules.files.adapters.disabled import DisabledFileStore
from app.modules.files.adapters.extractor import ChildProcessExtractor
from app.modules.files.adapters.local import LocalFileStore
from app.modules.files.adapters.repository import PgFileRepository
from app.modules.files.adapters.s3 import S3FileStore
from app.modules.files.domain import (
    FILE_FAILED_NOTICE,
    FileDeleted,
    FileFailed,
    FileReady,  # pack:outgoing-webhooks
    FileUploaded,
)
from app.modules.files.ports import FileStore
from app.modules.files.probe import FilesProbe
from app.modules.files.routes import (
    LOCAL_STORE_PATH,
    build_completion_router,
    build_local_router,
    build_resources,  # pack:mcp
    build_router,
)
from app.modules.files.service import FileLimits, FileService
from app.modules.files.settings import LARGEST_FILE_BYTES, FilesSettings
from app.modules.files.tools import build_model_tools  # pack:assistant
from app.modules.ocr.api import OcrService  # pack:ocr


@dataclass
class FilesModule:
    service: FileService
    contribution: Contribution


def build_files(
    kernel: Kernel,
    auth: AuthDeps,
    settings: FilesSettings,
    core: CoreSettings,
    overrides: Mapping[str, Any],
    ocr: OcrService | None = None,  # pack:ocr
) -> FilesModule:
    store: FileStore = pick(overrides, "file_store", lambda: _store(settings, core, kernel.clock))
    extractor = pick(
        overrides,
        "file_extractor",
        lambda: ChildProcessExtractor(timeout_seconds=settings.files_extract_seconds),
    )
    service = FileService(
        kernel.transactions(PgFileRepository),
        store,
        extractor,
        kernel.rate_limiter,
        kernel.clock,
        FileLimits(
            max_bytes=settings.files_max_bytes,
            max_total_bytes_per_owner=settings.files_max_total_bytes_per_owner,
            uploads_per_user_per_minute=settings.files_uploads_per_user_per_minute,
            uploads_per_user_per_day=settings.files_uploads_per_user_per_day,
            writes_per_user_per_minute=core.writes_per_user_per_minute,
            url_ttl_seconds=settings.files_url_ttl_seconds,
            outbox_max_attempts=core.outbox_max_attempts,
        ),
        kernel.notifier,
        available=settings.files_mode is not Mode.DISABLED,
        ocr=ocr,  # pack:ocr
    )
    write_limit = kernel.limit_writes(auth)
    routers = [
        build_router(service, auth, kernel.request_transaction, write_limit, kernel.idempotent_creates),
        build_completion_router(service, auth, OwnThreads(settings.files_max_concurrent_store_calls)),
    ]
    upload_limits = {}
    if isinstance(store, LocalFileStore):  # mock only: no other mode has the route
        routers.append(build_local_router(store, largest=LARGEST_FILE_BYTES))
        upload_limits[LOCAL_STORE_PATH] = settings.files_max_bytes
    contribution = Contribution(
        routers=routers,
        probes=[FilesProbe(describe(settings), store, extractor)],
        closers=[store.close] if isinstance(store, S3FileStore) else [],
        jobs=[
            Job(
                "sweep-files",
                "Delete the objects of deleted files, and uploads never completed; fail stalled extractions",
                "40 3 * * *",
                service.sweep,
            )
        ],
        subscriptions=[
            # Both wait for the store, and reading a file also for the process that reads it: they run on the places
            # slow events have, and hold up no other module's (ARCH-15).
            Subscription(FileUploaded, "files.extract", service.extract, slow=True),
            Subscription(FileDeleted, "files.delete_objects", service.delete_objects, slow=True),
            # Writing one notification is quick: not slow, so that the bell has it at once.
            Subscription(FileFailed, "files.tell_failed", service.tell_failed),
        ],
        notice_kinds=[FILE_FAILED_NOTICE],
        upload_limits=upload_limits,
        model_tools=build_model_tools(service),  # pack:assistant
        agent_resources=build_resources(service),  # pack:mcp
        # pack:outgoing-webhooks:start
        public_events=[
            PublicEvent("file.ready", "A file was read, and its text can be used.", FileReady, data=("file_id",)),
            PublicEvent("file.failed", "A file could not be read.", FileFailed, data=("file_id", "code")),
            PublicEvent("file.deleted", "A file was deleted.", FileDeleted, data=("file_id",)),
        ],
        # pack:outgoing-webhooks:end
        search_sources=[service.search_source()],  # pack:app-search
        first_steps=[service.first_step()] if service.available else [],  # pack:first-steps
    )
    return FilesModule(service, contribution)


def _store(settings: FilesSettings, core: CoreSettings, clock: Clock) -> FileStore:
    if settings.files_mode is Mode.DISABLED:
        return DisabledFileStore()
    if settings.files_mode is Mode.MOCK:
        user = os.getuid() if hasattr(os, "getuid") else 0
        directory = settings.files_local_dir or os.path.join(tempfile.gettempdir(), f"files-local-{user}")
        public_url = f"{core.app_base_url.rstrip('/')}{API_PREFIX}{LOCAL_STORE_PATH}"
        return LocalFileStore(directory=Path(directory), public_url=public_url, clock=clock)
    # Settings require these four in sandbox and live (files_problems).
    return S3FileStore(
        endpoint=settings.files_s3_endpoint or "",
        region=settings.files_s3_region,
        bucket=settings.files_s3_bucket or "",
        access_key_id=secret(settings.files_s3_access_key_id),
        secret_access_key=secret(settings.files_s3_secret_access_key),
        clock=clock,
    )


def describe(settings: FilesSettings) -> IntegrationInfo:
    mode = IntegrationMode(settings.files_mode.value)
    name = "S3-compatible store"
    if mode is IntegrationMode.DISABLED:
        return IntegrationInfo(IntegrationKey.FILES, name, mode, ("Disabled: no file is uploaded or downloaded",))
    if mode is IntegrationMode.MOCK:
        return IntegrationInfo(IntegrationKey.FILES, name, mode, ("Local folder: nothing leaves the machine",))
    details = (f"Bucket: {settings.files_s3_bucket}", f"Region: {settings.files_s3_region}")
    return IntegrationInfo(IntegrationKey.FILES, name, mode, details)
