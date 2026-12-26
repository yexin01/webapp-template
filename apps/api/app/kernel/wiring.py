"""Composition contracts: what the kernel hands to modules, and what each
module hands back.

Used only by each module's ``module.py`` and by ``app.bootstrap``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any, TypeVar
from uuid import UUID

import psycopg
from fastapi import APIRouter

from app.kernel.api_keys import ApiKeysOutlet  # pack:api-keys
from app.kernel.application.outbox import OutboxDispatcher
from app.kernel.application.rate_limit import RateLimiter
from app.kernel.diagnostics import IntegrationProbe
from app.kernel.events import Delivered, DomainEvent, EventHandlers
from app.kernel.feature_flags import FeatureFlag, Flags  # pack:feature-flags
from app.kernel.first_steps import FirstStep  # pack:first-steps
from app.kernel.http.agent_resources import AgentPrompt, AgentResource  # pack:mcp
from app.kernel.http.agent_tools import AgentTool  # pack:mcp
from app.kernel.http.auth import AuthDeps
from app.kernel.http.feature_flags import requires_flag  # pack:feature-flags
from app.kernel.http.idempotency import IdempotentCreates
from app.kernel.http.write_limit import limit_writes
from app.kernel.infrastructure.db import Database, PgTransactions
from app.kernel.infrastructure.observability import AnalyticsEvents
from app.kernel.jobs import Job, JobRegistry
from app.kernel.model_tools import ModelTool, ModelToolSource  # pack:assistant
from app.kernel.notices import NoticeKind, NoticeKinds, Notifier
from app.kernel.ports import Analytics, Clock, ErrorReporter, KernelStore
from app.kernel.public_events import PublicEvent  # pack:outgoing-webhooks
from app.kernel.row_formats import RowFormat  # pack:import-export
from app.kernel.search_sources import SearchSource  # pack:app-search

R = TypeVar("R")


@dataclass
class Kernel:
    """Platform services shared by all modules."""

    database: Database
    clock: Clock
    analytics: Analytics
    analytics_events: AnalyticsEvents
    error_reporter: ErrorReporter
    # Telling a user that something happened (NTF-02): the kinds the modules declare, and where their notices go.
    notice_kinds: NoticeKinds
    notifier: Notifier
    rate_limiter: RateLimiter
    store: PgTransactions[KernelStore]
    handlers: EventHandlers
    jobs: JobRegistry
    outbox: OutboxDispatcher
    on_record: Callable[[UUID, str], None]
    # FastAPI dependency for routers that opt in to a request-scoped transaction.
    request_transaction: Any
    # POST, PUT, PATCH and DELETE requests per user per minute (WRITES_PER_USER_PER_MINUTE).
    writes_per_user_per_minute: int
    # pack:feature-flags:start
    # Whether the flags the modules declare are on for a caller (``app.kernel.feature_flags``).
    flags: Flags
    # pack:feature-flags:end
    # pack:api-keys:start
    # Whether a bearer token is an API key, and who it signs in (``app.kernel.api_keys``): None while keys are off.
    # No token is one until the pack connects to it.
    api_keys: ApiKeysOutlet | None
    # pack:api-keys:end

    def limit_writes(self, auth: AuthDeps) -> Any:
        """The router dependency that counts a user's writes (SEC-09): list it after ``auth.authenticate``
        and ``request_transaction``. A route with a limit of its own does not use it."""
        return limit_writes(auth.authenticate, self.rate_limiter, self.writes_per_user_per_minute)

    # pack:feature-flags:start
    def requires_flag(self, flag: FeatureFlag, context: Callable[..., Any]) -> Any:
        """A route dependency that closes a route while ``flag`` is off for the caller (FLAG-06): list it beside
        ``requires``, with the route's context dependency (``auth.personal`` or ``auth.organization``).
        See ``app.kernel.http.feature_flags.requires_flag``."""
        return requires_flag(flag, flags=self.flags, context=context)

    # pack:feature-flags:end

    def transactions(self, factory: Callable[[psycopg.Connection], R]) -> PgTransactions[R]:
        """Transactions whose blocks build the given module repository."""
        return PgTransactions(self.database, factory, self.on_record, self.clock)

    @cached_property
    def idempotent_creates(self) -> IdempotentCreates:
        """An optional ``Idempotency-Key`` on creates (API-05): a create route takes ``idempotent_creates.dependency``
        and runs its use case through it (``app.kernel.http.idempotency``); ``prune-expired`` deletes expired keys."""
        return IdempotentCreates(self.database, self.clock)


@dataclass(frozen=True, slots=True)
class Subscription[E: DomainEvent]:
    """An outbox handler that a module contributes: ``build_container`` subscribes ``handler`` to ``event`` under
    ``name`` when it composes the application, so a module builder registers nothing on the kernel itself.

    ``handler`` takes a ``Delivered[E]``; one that takes a ``StoredEvent`` fits too. Registration raises
    ``ValueError`` for a malformed or a repeated ``name`` and ``TypeError`` for an event field of a type a payload
    cannot hold (``EventHandlers.subscribe``), and the application does not start.

    ``slow`` says that the handler waits for a system that is not ours or a user's, or works for seconds. The event's
    type is then slow as a whole: its events run on places of their own after a response (``SLOW_PLACES``), and after
    every other due event in a drain, so they never hold back an event of another module. A slow handler holds no
    database connection while it waits.
    """

    event: type[E]
    name: str
    handler: Callable[[Delivered[E]], None]
    slow: bool = False


@dataclass
class Contribution:
    """What a module adds to the application."""

    routers: list[APIRouter] = field(default_factory=list)
    probes: list[IntegrationProbe] = field(default_factory=list)
    # Product-analytics events the module sends, with the properties of each (OBS-03). See ``AnalyticsEvents``.
    analytics_events: Mapping[str, frozenset[str]] = field(default_factory=dict)
    closers: list[Callable[[], None]] = field(default_factory=list)
    # Registered in ``build_container``, after the kernel's own jobs, in the order of the contributions: a job name
    # that is taken, or an outbox handler name already subscribed to its event, stops startup.
    jobs: list[Job] = field(default_factory=list)
    subscriptions: list[Subscription[Any]] = field(default_factory=list)
    # The kinds of the notices the module sends through ``Kernel.notifier``, so that a user can turn each off
    # (NTF-03). A kind that two declare stops startup.
    notice_kinds: list[NoticeKind] = field(default_factory=list)
    # pack:mcp:start
    # Read-only operations offered to AI agents (DEC-016). The MCP module checks them at startup even while
    # MCP_ENABLED is false, and serves them only while it is true.
    agent_tools: list[AgentTool] = field(default_factory=list)
    # What the module lets an agent read by URI (AGT-09) and the prompts it offers (AGT-10), checked and served as
    # the tools are (``app.kernel.http.agent_resources``).
    agent_resources: list[AgentResource] = field(default_factory=list)
    agent_prompts: list[AgentPrompt] = field(default_factory=list)
    # pack:mcp:end
    # pack:assistant:start
    # Read-only operations the assistant's model may call for the user it answers. Startup checks them
    # (``app.kernel.model_tools``).
    model_tools: list[ModelTool] = field(default_factory=list)
    # Those of them that are known only when a run starts, asked for at the start of each one.
    model_tool_sources: list[ModelToolSource] = field(default_factory=list)
    # pack:assistant:end
    # pack:files:start
    # Routes, without the API's prefix, whose PUT takes a body larger than MAX_REQUEST_BODY_BYTES, and the most
    # each takes: the signed upload route of the local file store, which exists in mock mode only.
    upload_limits: dict[str, int] = field(default_factory=dict)
    # pack:files:end
    # pack:outgoing-webhooks:start
    # The events a customer may subscribe an address of their own to (HOOK-02). Startup checks them, and the
    # outgoing_webhooks module sends each to the endpoints of its owner (``app.kernel.public_events``).
    public_events: list[PublicEvent[Any]] = field(default_factory=list)
    # pack:outgoing-webhooks:end
    # pack:app-search:start
    # How the module's rows are found by the search over the application's rows (FIND-01). Startup checks them, and
    # the app_search module asks each one the caller may read (``app.kernel.search_sources``).
    search_sources: list[SearchSource] = field(default_factory=list)
    # pack:app-search:end
    # pack:feature-flags:start
    # The flags the module declares (FLAG-01). Startup checks them: a key begins with the module's name.
    feature_flags: list[FeatureFlag] = field(default_factory=list)
    # pack:feature-flags:end
    # pack:first-steps:start
    # What a new user or organization does first, as this module has it (STEP-01). Composition registers each step
    # under the module's name, and the first_steps module lists them (``app.kernel.first_steps``).
    first_steps: list[FirstStep] = field(default_factory=list)
    # pack:first-steps:end
    # pack:import-export:start
    # How the module's rows are written to a CSV file and read back (CSV-01). Startup checks them, and the
    # import_export module serves each one to the callers who may read or create its rows (``app.kernel.row_formats``).
    row_formats: list[RowFormat] = field(default_factory=list)
    # pack:import-export:end


class Overrides(Mapping[str, Any]):
    """Adapter overrides for ``build_container`` (tests only; ENV-08).

    It remembers which keys the builders looked up, so ``unread()`` names an override that
    nothing consumed: a misspelled key, which would otherwise leave the test running on a
    different adapter than the one it meant to inject.
    """

    def __init__(self, values: Mapping[str, Any]) -> None:
        self._values = dict(values)
        self._asked: set[str] = set()

    def __getitem__(self, key: str) -> Any:
        self._asked.add(key)
        return self._values[key]

    def __contains__(self, key: object) -> bool:
        if isinstance(key, str):
            self._asked.add(key)
        return key in self._values

    def __iter__(self) -> Iterator[str]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def unread(self) -> list[str]:
        return sorted(self._values.keys() - self._asked)


def pick[T](overrides: Mapping[str, Any], key: str, factory: Callable[[], T]) -> T:
    """An explicit override wins, including an explicit ``None`` (tests only; ENV-08)."""
    return overrides[key] if key in overrides else factory()


__all__ = ["AuthDeps", "Contribution", "Kernel", "Overrides", "Subscription", "pick"]
