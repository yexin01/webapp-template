"""Wiring for the assistant: built after the other modules, over the tools they contribute."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from app.kernel.http.auth import AuthDeps
from app.kernel.model_tools import ModelTool, ModelToolSource
from app.kernel.wiring import Contribution, Kernel
from app.modules.assistant.adapters import PgConversationRepository
from app.modules.assistant.routes import Runs, build_router
from app.modules.assistant.service import ConversationService, RunLimits, RunService
from app.modules.assistant.settings import AssistantSettings
from app.modules.assistant.tools import build_model_tools
from app.modules.llm.api import LanguageModelService


@dataclass(frozen=True)
class AssistantModule:
    conversations: ConversationService
    runs: RunService
    contribution: Contribution


def build_assistant(
    settings: AssistantSettings,
    kernel: Kernel,
    auth: AuthDeps,
    language_model: LanguageModelService,
    tools: Callable[[], Sequence[ModelTool]],
    tool_sources: Callable[[], Sequence[ModelToolSource]] = tuple,
) -> AssistantModule:
    """``tools`` are the other modules' tools; the assistant adds its own. ``tool_sources`` give those that are
    known only when a run starts."""
    own = build_model_tools(kernel.clock)
    tx = kernel.transactions(PgConversationRepository)
    conversations = ConversationService(tx, kernel.clock, settings.assistant_run_seconds)
    runs = RunService(
        tx,
        language_model,
        lambda: [*tools(), *own],
        kernel.rate_limiter,
        kernel.clock,
        RunLimits(
            max_steps=settings.assistant_max_steps,
            run_seconds=settings.assistant_run_seconds,
            runs_per_minute=settings.assistant_runs_per_user_per_minute,
            max_concurrent=settings.assistant_max_concurrent_runs,
            instructions=settings.assistant_instructions,
        ),
        tool_sources,
    )
    under_way = Runs()
    routers = build_router(
        conversations,
        runs,
        under_way,
        auth,
        kernel.request_transaction,
        kernel.limit_writes(auth),
        kernel.idempotent_creates,
    )
    contribution = Contribution(routers=routers, model_tools=own, closers=[under_way.stop_all])
    contribution.search_sources.append(conversations.search_source())  # pack:app-search
    # pack:first-steps:start
    if runs.available:
        contribution.first_steps.append(conversations.first_step())
    # pack:first-steps:end
    return AssistantModule(conversations, runs, contribution)
