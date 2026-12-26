"""Wiring for reading scans."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from app.kernel.diagnostics import IntegrationInfo, IntegrationKey, IntegrationMode
from app.kernel.http.auth import AuthDeps
from app.kernel.infrastructure.config import Mode, secret
from app.kernel.wiring import Contribution, Kernel, pick
from app.modules.ocr.adapters import MistralRecognizer, MockRecognizer
from app.modules.ocr.ports import TextRecognizer
from app.modules.ocr.probe import OcrProbe
from app.modules.ocr.routes import Admission, build_router
from app.modules.ocr.service import OcrService
from app.modules.ocr.settings import OcrSettings, model_of

_NAME = "Reading scans"


@dataclass
class OcrModule:
    service: OcrService
    contribution: Contribution


def build_ocr(settings: OcrSettings, kernel: Kernel, auth: AuthDeps, overrides: Mapping[str, Any]) -> OcrModule:
    recognizer: TextRecognizer | None = pick(overrides, "text_recognizer", lambda: _recognizer(settings))
    closers: list[Callable[[], None]] = []
    if isinstance(recognizer, MistralRecognizer):  # the mock and a disabled reader hold nothing to close
        closers.append(recognizer.close)
    service = OcrService(
        recognizer,
        kernel.rate_limiter,
        max_pages_per_file=settings.ocr_max_pages_per_file,
        max_concurrent_calls=settings.ocr_max_concurrent_calls,
        pages_per_user_per_day=settings.ocr_pages_per_user_per_day,
        pages_global_per_day=settings.ocr_pages_global_per_day,
    )
    # As many reads at once as the request transactions admit, waiting as long for a place (request_scope.py).
    admission = Admission(kernel.database.api_pool_size, kernel.database.connect_timeout)
    contribution = Contribution(
        routers=[build_router(service, auth, IntegrationMode(settings.ocr_mode.value), admission)],
        probes=[OcrProbe(describe(settings), service)],
        closers=closers,
    )
    return OcrModule(service, contribution)


def _recognizer(settings: OcrSettings) -> TextRecognizer | None:
    if settings.ocr_mode is Mode.DISABLED:
        return None
    if settings.ocr_mode is Mode.MOCK:
        return MockRecognizer()
    return MistralRecognizer(
        api_key=secret(settings.ocr_api_key),
        model=model_of(settings),
        timeout_seconds=settings.ocr_timeout_seconds,
    )


def describe(settings: OcrSettings) -> IntegrationInfo:
    """What the integrations page shows: the provider, the model and the limits. Never the key."""
    mode = IntegrationMode(settings.ocr_mode.value)
    if mode is IntegrationMode.DISABLED:
        return IntegrationInfo(IntegrationKey.OCR, _NAME, mode, ("Disabled: no provider is called",))
    target: tuple[str, ...] = ("Mock provider: it reads no file",)
    if mode is not IntegrationMode.MOCK:
        target = (f"Provider: {settings.ocr_provider.value}", f"Model: {model_of(settings)}")
    limits = (
        f"Limits: {settings.ocr_max_pages_per_file} pages a file, {settings.ocr_pages_per_user_per_day} pages a day "
        f"per user, {settings.ocr_pages_global_per_day} pages a day overall"
    )
    return IntegrationInfo(IntegrationKey.OCR, _NAME, mode, (*target, limits))
