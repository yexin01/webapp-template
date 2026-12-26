"""Wiring for the text operations."""

from __future__ import annotations

from dataclasses import dataclass

from app.kernel.http.auth import AuthDeps
from app.kernel.http.own_threads import OwnThreads
from app.kernel.wiring import Contribution, Kernel
from app.modules.llm.api import LanguageModelService
from app.modules.nlp.routes import build_router
from app.modules.nlp.service import TextService
from app.modules.nlp.settings import NlpSettings


@dataclass
class NlpModule:
    service: TextService
    contribution: Contribution


def build_nlp(settings: NlpSettings, kernel: Kernel, auth: AuthDeps, *, model: LanguageModelService) -> NlpModule:
    """No probe of its own: the model's is the ``llm`` pack's, and redaction calls nothing."""
    service = TextService(
        model,
        kernel.rate_limiter,
        run_seconds=settings.nlp_run_seconds,
        max_concurrent_runs=settings.nlp_max_concurrent_runs,
        calls_per_user_per_minute=settings.nlp_calls_per_user_per_minute,
    )
    threads = OwnThreads(settings.nlp_max_concurrent_runs)
    router = build_router(service, auth, threads, kernel.request_transaction)
    return NlpModule(service, Contribution(routers=[router]))
