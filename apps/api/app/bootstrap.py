"""Composition root: builds the kernel, then each module, then the HTTP app.

This is the only place that knows every module and which concrete adapter
backs each port. Tests build a ``Container`` with
``build_container(settings, **overrides)`` instead of activating any test-only
path in application code (ENV-08).
"""

from __future__ import annotations

import importlib
import logging
import pkgutil
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, fields
from datetime import timedelta
from functools import cached_property
from typing import Any

from fastapi import FastAPI
from starlette.middleware import Middleware

import app.modules as module_packages
from app.kernel.api_keys import ApiKeysOutlet  # pack:api-keys
from app.kernel.application.job_guard import JobGuard
from app.kernel.application.outbox import OutboxDispatcher, note_recorded_event, recorded_events
from app.kernel.application.probes import DatabaseProbe
from app.kernel.application.rate_limit import RateLimiter
from app.kernel.authorization import Access, Permission
from app.kernel.diagnostics import IntegrationProbe
from app.kernel.events import EventHandlers
from app.kernel.feature_flags import FlagDeclarations, FlagsOutlet  # pack:feature-flags
from app.kernel.http.api_keys import key_turns, routes_taking_keys  # pack:api-keys
from app.kernel.http.app import (
    API_PREFIX,
    API_VERSION,  # pack:mcp
    build_fastapi,
)
from app.kernel.http.auth import route_requirements
from app.kernel.http.csp_reports import build_csp_report_router
from app.kernel.http.request_scope import AfterResponseDispatch, request_transaction
from app.kernel.http.routes import build_health_router, build_jobs_router
from app.kernel.infrastructure.clock import SystemClock
from app.kernel.infrastructure.config import AppEnv, requires_restricted_login_role
from app.kernel.infrastructure.db import REQUEST_THREADS, Database, PgTransactions
from app.kernel.infrastructure.integrations import describe_database
from app.kernel.infrastructure.migrations import with_tls_default
from app.kernel.infrastructure.observability import (
    AnalyticsEvents,
    NoopAnalytics,
    NoopErrorReporter,
    configure_logging,
    flush_telemetry,
)
from app.kernel.infrastructure.posthog import AnalyticsProbe, describe_analytics, posthog_analytics  # pack:posthog
from app.kernel.infrastructure.sentry import (  # pack:sentry
    ErrorReportingProbe,  # pack:sentry
    describe_error_reporting,  # pack:sentry
    init_error_reporting,  # pack:sentry
    sentry_error_reporter,  # pack:sentry
)  # pack:sentry
from app.kernel.infrastructure.store import PgKernelStore
from app.kernel.jobs import TIME_BUDGET_SECONDS, Job, JobRegistry
from app.kernel.model_tools import ModelTool, ModelToolSource, validate_model_tools  # pack:assistant
from app.kernel.notices import NoticeKinds, NotifierOutlet
from app.kernel.ports import Analytics, Clock, ErrorReporter, KernelStore
from app.kernel.public_events import PublicEvent  # pack:outgoing-webhooks
from app.kernel.wiring import Contribution, Kernel, Overrides, pick
from app.modules.api_keys.module import ApiKeysModule, build_api_keys  # pack:api-keys
from app.modules.app_search.module import AppSearchModule, build_app_search  # pack:app-search
from app.modules.assistant.module import AssistantModule, build_assistant  # pack:assistant
from app.modules.audit.module import AuditModule, build_audit  # pack:audit
from app.modules.backoffice.module import BackofficeModule, build_backoffice  # pack:backoffice
from app.modules.billing.module import BillingModule, build_billing  # pack:stripe
from app.modules.connectors.module import ConnectorsModule, build_connectors  # pack:connectors
from app.modules.diagnostics.module import DiagnosticsModule, build_diagnostics
from app.modules.email.module import EmailModule, build_email  # pack:resend
from app.modules.feature_flags.module import FeatureFlagsModule, build_feature_flags  # pack:feature-flags
from app.modules.files.module import FilesModule, build_files  # pack:files
from app.modules.first_steps.module import FirstStepsModule, build_first_steps  # pack:first-steps
from app.modules.identity.module import IdentityModule, build_identity
from app.modules.import_export.module import ImportExportModule, build_import_export  # pack:import-export
from app.modules.llm.module import LLMModule, build_llm  # pack:llm
from app.modules.mcp.module import McpModule, build_mcp  # pack:mcp
from app.modules.mcp.service import ServerInfo  # pack:mcp
from app.modules.nlp.module import NlpModule, build_nlp  # pack:nlp
from app.modules.notifications.module import NotificationsModule, build_notifications  # pack:notifications
from app.modules.ocr.module import OcrModule, build_ocr  # pack:ocr
from app.modules.outgoing_webhooks.module import (  # pack:outgoing-webhooks
    OutgoingWebhooksModule,  # pack:outgoing-webhooks
    build_outgoing_webhooks,  # pack:outgoing-webhooks
)  # pack:outgoing-webhooks
from app.modules.projects.module import ProjectsModule, build_projects
from app.modules.rag.module import RagModule, build_rag  # pack:rag
from app.modules.rerank.module import RerankModule, build_rerank  # pack:rerank
from app.modules.scholar.module import ScholarModule, build_scholar  # pack:scholar
from app.modules.scrape.module import ScrapeModule, build_scrape  # pack:scrape
from app.modules.websearch.module import WebSearchModule, build_websearch  # pack:websearch

# new:module:imports (pnpm new:module adds imports above this line)
from app.settings import Settings, load_settings, reserved_request_threads

API_TITLE = "SaaS Template API"
# pack:api-keys:start
# What every API key starts with, so that a secret scanner can tell one (KEY-04); init-template renames it.
API_KEY_PREFIX = "saas-template_apikey_"
# pack:api-keys:end
# The fields of ``Container`` that hold no module. Every other field holds one.
PLATFORM_FIELDS = frozenset({"settings", "kernel", "closers"})

logger = logging.getLogger(__name__)


@dataclass
class Container:
    settings: Settings
    kernel: Kernel
    identity: IdentityModule
    feature_flags: FeatureFlagsModule  # pack:feature-flags
    notifications: NotificationsModule  # pack:notifications
    audit: AuditModule  # pack:audit
    billing: BillingModule  # pack:stripe
    email: EmailModule  # pack:resend
    files: FilesModule  # pack:files
    projects: ProjectsModule
    llm: LLMModule  # pack:llm
    backoffice: BackofficeModule  # pack:backoffice
    rag: RagModule  # pack:rag
    nlp: NlpModule  # pack:nlp
    websearch: WebSearchModule  # pack:websearch
    scrape: ScrapeModule  # pack:scrape
    rerank: RerankModule  # pack:rerank
    ocr: OcrModule  # pack:ocr
    scholar: ScholarModule  # pack:scholar
    connectors: ConnectorsModule  # pack:connectors
    # new:module:fields
    outgoing_webhooks: OutgoingWebhooksModule  # pack:outgoing-webhooks
    app_search: AppSearchModule  # pack:app-search
    first_steps: FirstStepsModule  # pack:first-steps
    import_export: ImportExportModule  # pack:import-export
    api_keys: ApiKeysModule  # pack:api-keys
    closers: list[Callable[[], None]] = field(default_factory=list)

    # pack:first-steps:start
    def module_of(self, contribution: Contribution) -> str:
        """The name of the module whose ``contribution`` this is: the key of a first step begins with it (STEP-01)."""
        return next(name for name, part in vars(self).items() if getattr(part, "contribution", None) is contribution)

    # pack:first-steps:end
    def module_contributions(self) -> list[Contribution]:
        """The ``contribution`` of every module the container holds, in the order the fields are declared.

        No list names the modules a second time, so a module added as a field cannot be left out: its routes,
        probes, jobs, handlers and closers are collected from here. Every field but those in ``PLATFORM_FIELDS``
        holds a module, and ``TypeError`` refuses one whose ``contribution`` is missing or not a ``Contribution``,
        so the mistake stops startup instead of dropping the module. The integration probes of diagnostics come
        from these; ``contributions()`` adds the diagnostics' own.
        """
        found: list[Contribution] = []
        for f in fields(self):
            if f.name in PLATFORM_FIELDS:
                continue
            contribution = getattr(getattr(self, f.name), "contribution", None)
            if not isinstance(contribution, Contribution):
                raise TypeError(
                    f"Container.{f.name} holds no module: it has no contribution of type Contribution. A field that "
                    "holds something else is named in PLATFORM_FIELDS."
                )
            found.append(contribution)
        return found

    @cached_property
    def probes(self) -> list[IntegrationProbe]:
        """The kernel's own integration probes and those of every module's contribution, so none is left out."""
        return [
            DatabaseProbe(
                describe_database(self.settings),
                self.kernel.store,
                restricted_login=requires_restricted_login_role(self.settings.app_env),
            ),
            *(probe for contribution in self.module_contributions() for probe in contribution.probes),
            AnalyticsProbe(describe_analytics(self.settings), self.kernel.analytics),  # pack:posthog
            ErrorReportingProbe(describe_error_reporting(self.settings), self.kernel.error_reporter),  # pack:sentry
        ]

    @cached_property
    def diagnostics(self) -> DiagnosticsModule:
        return build_diagnostics(self.settings, self.settings, self.kernel, self.identity.auth, self.probes)

    # pack:mcp:start
    @cached_property
    def mcp(self) -> McpModule:
        """Built from the modules, like the diagnostics: it serves the agent tools, resources and prompts their
        contributions offer (DEC-016, AGT-09, AGT-10), and is no field, so its own contribution is not among theirs.
        ``contributions()`` builds it, so ``build_container`` does, where one that breaks a rule stops startup even
        while MCP is off."""
        return build_mcp(
            self.settings,
            self.settings,
            self.kernel.rate_limiter,
            agent_auth=self.identity.agent_auth,
            tools=[tool for contribution in self.module_contributions() for tool in contribution.agent_tools],
            resources=[found for c in self.module_contributions() for found in c.agent_resources],
            prompts=[prompt for c in self.module_contributions() for prompt in c.agent_prompts],
            authorization_server=self.settings.clerk_issuer,
            server=ServerInfo(API_TITLE, API_VERSION),
        )

    # pack:mcp:end
    # pack:assistant:start
    @cached_property
    def assistant(self) -> AssistantModule:
        """Built from the modules, like the diagnostics: the assistant's model calls the tools their contributions
        offer, besides its own. It is no field, so its own contribution is not among theirs; ``contributions()``
        adds it."""
        return build_assistant(
            self.settings,
            self.kernel,
            self.identity.auth,
            self.llm.language_model,
            self.model_tools,
            self.model_tool_sources,
        )

    def model_tools(self) -> list[ModelTool]:
        """The tools the modules offer to the assistant, in the order of their contributions."""
        return [tool for contribution in self.module_contributions() for tool in contribution.model_tools]

    def model_tool_sources(self) -> list[ModelToolSource]:
        """The sources of the modules' tools that are known only when a run starts, in the order of their
        contributions."""
        return [source for contribution in self.module_contributions() for source in contribution.model_tool_sources]

    # pack:assistant:end
    def contributions(self) -> list[Contribution]:
        return [
            *self.module_contributions(),
            self.diagnostics.contribution,
            self.mcp.contribution,  # pack:mcp
            self.assistant.contribution,  # pack:assistant
        ]

    def close(self) -> None:
        """Run the closers of everything built: the kernel's analytics; each module's, in field order; then those of
        each part built from the modules (the diagnostics, for one), in the order they were built; then the container's
        own, the kernel's (the database).

        Every closer runs, whatever the ones before it raise. Each failure is logged as ``container_close_failed`` (the
        closer, and the error's type, never its message, which could quote a connection string), and once all have run
        the first failure is raised: the error its closer raised, with a note naming the closers that failed after it.

        When composition fails after the container exists, ``build_container`` runs the same closers in the same order,
        logging a failure as ``startup_close_failed`` and raising none, so that composition's own error propagates. So
        this builds nothing and refuses nothing: a field that holds no module has nothing to close, and a part that was
        never built opened nothing.
        """
        closing = _Closing("container_close_failed")
        self._close_with(closing)
        closing.raise_first()

    def _close_with(self, closing: _Closing) -> None:
        closing.run(self.kernel.analytics.shutdown)
        names = {f.name for f in fields(self)}
        modules = [getattr(self, f.name) for f in fields(self) if f.name not in PLATFORM_FIELDS]
        # A part built from the modules is a cached property: once built, it is in vars(self), after the fields. So a
        # part that contributions() gains is closed here too, with no second list to keep.
        built = [part for name, part in vars(self).items() if name not in names]
        for part in [*modules, *built]:
            for closer in _closers_of(part):
                closing.run(closer)
        for closer in self.closers:
            closing.run(closer)


def _closers_of(part: object) -> list[Callable[[], None]]:
    """The closers of ``part``'s contribution, in the order it registered them; none for what holds no contribution."""
    contribution = getattr(part, "contribution", None)
    return list(contribution.closers) if isinstance(contribution, Contribution) else []


class _Closing:
    """Closers run one at a time, each whatever the ones before it raised.

    A closer that raises is logged as ``event`` with the closer's name and the error's type, never the message, which
    could quote a connection string. ``raise_first`` then raises the first of those errors.
    """

    def __init__(self, event: str) -> None:
        self._event = event
        self._failures: list[tuple[str, Exception]] = []

    def run(self, close: Callable[[], None]) -> None:
        try:
            close()
        except Exception as error:  # noqa: BLE001 - logged here; raise_first or the startup's own error follows
            name = getattr(close, "__qualname__", type(close).__name__)
            logger.warning(self._event, extra={"closer": name, "error_type": type(error).__name__})
            self._failures.append((name, error))

    def raise_first(self) -> None:
        """Raise the first failure, if any: the error its closer raised, with a note naming those that failed after."""
        if not self._failures:
            return
        (_, first), *after = self._failures
        if after:
            failed = ", ".join(f"{name} ({type(error).__name__})" for name, error in after)
            first.add_note(f"Closers that failed after it: {failed}; each is logged as {self._event}.")
        raise first


class _Built:
    """What composition has opened so far, so that a failure closes it: nothing else would.

    ``build_container`` adds each part as soon as it is opened: the kernel's closers (the database's, whose pools open
    on first use), the analytics client, each module (``add``), then the container, which from then on closes what it
    holds. ``close`` runs every closer, each whatever the ones before it raised: a failure is logged as
    ``startup_close_failed`` and none is raised, so composition's own error is the one that propagates.

    Before the container exists, the newest first: the modules built so far, the last built first (a module's own
    closers in the order it registered them, as ``Container.close`` runs them), then the analytics client, then the
    kernel's closers, the last registered first (the database, which closes its pools the newest first). Once the
    container exists, its closers, in ``Container.close``'s order.
    """

    def __init__(self) -> None:
        self.kernel_closers: list[Callable[[], None]] = []
        self.analytics: Analytics | None = None
        self.container: Container | None = None
        self._modules: list[object] = []

    def add[M](self, module: M) -> M:
        """``module``, kept to be closed if composition fails after it."""
        self._modules.append(module)
        return module

    # pack:outgoing-webhooks:start
    def public_events(self) -> list[PublicEvent[Any]]:
        """The events that the modules built so far offer, in the order they were built (HOOK-02)."""
        return _public_events(c for module in self._modules if (c := getattr(module, "contribution", None)))

    # pack:outgoing-webhooks:end

    def close(self) -> None:
        closing = _Closing("startup_close_failed")
        if self.container is not None:
            self.container._close_with(closing)
            return
        for module in reversed(self._modules):
            for closer in _closers_of(module):
                closing.run(closer)
        if self.analytics is not None:
            closing.run(self.analytics.shutdown)
        for closer in reversed(self.kernel_closers):
            closing.run(closer)


def build_container(settings: Settings, **adapters: Any) -> Container:
    """Build the kernel and all modules. Keyword overrides replace individual adapters (tests only).

    An override that no builder looks up is a misspelled key: it raises ``TypeError``. Whatever stops composition once
    the database exists (building the kernel or a module, a refused registration, a permission no module registers),
    what it opened is closed (``_Built``) and its own error propagates.
    """
    built = _Built()
    try:
        return _compose(settings, Overrides(adapters), built)
    except Exception:
        built.close()
        raise


def _compose(settings: Settings, overrides: Overrides, built: _Built) -> Container:
    """``build_container``'s work. What must be closed goes into ``built`` as soon as it is opened."""
    closers = built.kernel_closers
    clock: Clock = pick(overrides, "clock", SystemClock)
    database: Database = pick(overrides, "database", lambda: _database(settings))
    closers.append(database.close)
    store: PgTransactions[KernelStore] = PgTransactions(database, PgKernelStore, note_recorded_event, clock)
    analytics_events = AnalyticsEvents()
    analytics: Analytics = pick(overrides, "analytics", lambda: _analytics(settings, analytics_events))
    built.analytics = analytics
    notice_kinds = NoticeKinds()
    # Tells nobody until a module that stores notices connects to it.
    notices = NotifierOutlet(notice_kinds, database.in_request_transaction)
    # pack:feature-flags:start
    # The module that stores the rules connects to the outlet; every module's flags are checked once all are built.
    flag_declarations = FlagDeclarations()
    flags = FlagsOutlet()
    # pack:feature-flags:end
    error_reporter: ErrorReporter = pick(overrides, "error_reporter", lambda: _error_reporter(settings))
    handlers = EventHandlers()
    jobs = JobRegistry()
    rate_limiter = RateLimiter(store, clock)
    outbox = OutboxDispatcher(
        store,
        handlers,
        clock,
        max_attempts=settings.outbox_max_attempts,
        lease_seconds=settings.outbox_lease_seconds,
    )
    kernel = Kernel(
        database=database,
        clock=clock,
        analytics=analytics,
        analytics_events=analytics_events,
        error_reporter=error_reporter,
        notice_kinds=notice_kinds,
        notifier=pick(overrides, "notifier", lambda: notices),
        rate_limiter=rate_limiter,
        store=store,
        handlers=handlers,
        jobs=jobs,
        outbox=outbox,
        on_record=note_recorded_event,
        request_transaction=request_transaction(database),
        writes_per_user_per_minute=settings.writes_per_user_per_minute,
        flags=flags,  # pack:feature-flags
        api_keys=ApiKeysOutlet(key_turns(database)) if settings.api_keys_enabled else None,  # pack:api-keys
    )
    # Daily schedules work on every Vercel plan; tighten drain-outbox where the plan allows.
    jobs.register(Job("drain-outbox", "Dispatch outbox events left after requests.", "15 2 * * *", _drain(outbox)))
    retention = timedelta(days=settings.outbox_retention_days)
    jobs.register(
        Job(
            "prune-expired",
            "Delete expired rate-limit windows, processed outbox events past retention, and expired idempotency keys.",
            "0 5 * * *",
            lambda: {
                "rate_limit_windows": rate_limiter.prune(TIME_BUDGET_SECONDS / 3),
                "outbox_events": outbox.prune(retention, TIME_BUDGET_SECONDS / 3),
                "idempotency_keys": kernel.idempotent_creates.prune(TIME_BUDGET_SECONDS / 3),
            },
        )
    )

    # No container exists yet to close what a builder opens (pools, threads, clients): ``built`` keeps each module, so
    # that a later failure closes it.
    identity = built.add(build_identity(settings, settings, kernel, overrides))
    # pack:feature-flags:start
    feature_flags = built.add(build_feature_flags(kernel, identity.auth, flag_declarations))
    flags.connect(feature_flags.service)
    # pack:feature-flags:end
    # Bound below. What asks it for the operator policy does so only once requests arrive.
    container: Container
    # pack:notifications:start
    notifications = built.add(build_notifications(kernel, identity.auth))
    notices.connect(notifications.service)
    # pack:notifications:end
    audit = built.add(build_audit(kernel, identity.auth))  # pack:audit
    billing = built.add(build_billing(settings, settings, kernel, identity.auth, overrides))  # pack:stripe
    email = built.add(build_email(settings, overrides))  # pack:resend
    ocr = built.add(build_ocr(settings, kernel, identity.auth, overrides))  # pack:ocr
    # pack:files:start
    files = built.add(
        build_files(
            kernel,
            identity.auth,
            settings,
            settings,
            overrides,
            ocr=ocr.service,  # pack:ocr
        )
    )
    # pack:files:end
    projects = built.add(build_projects(kernel, identity.auth))
    websearch = built.add(build_websearch(settings, kernel, identity.auth, overrides))  # pack:websearch
    scrape = built.add(build_scrape(settings, kernel, identity.auth, overrides))  # pack:scrape
    rerank = built.add(build_rerank(settings, kernel, identity.auth, overrides))  # pack:rerank
    scholar = built.add(build_scholar(settings, kernel, identity.auth, overrides))  # pack:scholar
    connectors = built.add(build_connectors(settings, kernel, overrides))  # pack:connectors
    # new:module:build
    # pack:llm:start
    llm = built.add(
        build_llm(
            settings,
            kernel,
            identity.auth,
            overrides,
            # Diagnostics are built after this module, since they collect its probe, so the policy is asked late.
            may_use_operator_tools=lambda ctx: container.diagnostics.service.may_use(ctx),
        )
    )
    # pack:llm:end
    # pack:backoffice:start
    backoffice = built.add(
        build_backoffice(
            kernel,
            identity.auth,
            overrides,
            # The diagnostics operator policy (DEC-014), asked of a module that is built on first use.
            may_use_operator_tools=lambda ctx: container.diagnostics.service.may_use(ctx),
        )
    )
    jobs.connect(backoffice.service)  # it records how each run of every job ends
    # pack:backoffice:end
    # pack:rag:start
    rag = built.add(
        build_rag(
            kernel,
            identity.auth,
            settings,
            settings,
            files=files.service,
            embeddings=llm.embeddings,
            model=llm.language_model,
            scrape=scrape.service,  # pack:scrape
            rerank=rerank.service if settings.reranks_knowledge else None,  # pack:rerank
        )
    )
    # pack:rag:end
    nlp = built.add(build_nlp(settings, kernel, identity.auth, model=llm.language_model))  # pack:nlp
    # pack:outgoing-webhooks:start
    # After every module that offers an event, since it sends each one to the endpoints that subscribe (HOOK-02).
    offered = built.public_events()
    outgoing_webhooks = built.add(
        build_outgoing_webhooks(settings, settings, kernel, identity.auth, offered, overrides)
    )
    # pack:outgoing-webhooks:end
    # pack:app-search:start
    # It searches the sources of every module, those built after it too: they are registered below, once every
    # module is built.
    app_search = built.add(build_app_search(settings, kernel, identity.auth, overrides))
    # pack:app-search:end
    # pack:first-steps:start
    # It lists the first steps of every module, registered below once every module is built.
    first_steps = built.add(build_first_steps(kernel, identity.auth))
    # pack:first-steps:end
    # pack:import-export:start
    # It writes and reads the files of every module's rows, those built after it too: their formats are registered
    # below, once every module is built.
    import_export = built.add(build_import_export(settings, kernel, identity.auth))
    # pack:import-export:end
    # pack:api-keys:start
    # It takes keys for the routes that say so, of every module: offered below, once every module is built.
    api_keys = built.add(
        build_api_keys(
            settings,
            kernel,
            identity.auth,
            personal=identity.resolver.personal,
            organization=identity.resolver.organization,
            may_sign_in=identity.resolver.may_sign_in,
            prefix=API_KEY_PREFIX,
        )
    )
    # pack:api-keys:end
    container = Container(
        settings=settings,
        kernel=kernel,
        identity=identity,
        feature_flags=feature_flags,  # pack:feature-flags
        notifications=notifications,  # pack:notifications
        audit=audit,  # pack:audit
        billing=billing,  # pack:stripe
        email=email,  # pack:resend
        files=files,  # pack:files
        projects=projects,
        llm=llm,  # pack:llm
        backoffice=backoffice,  # pack:backoffice
        rag=rag,  # pack:rag
        nlp=nlp,  # pack:nlp
        websearch=websearch,  # pack:websearch
        scrape=scrape,  # pack:scrape
        rerank=rerank,  # pack:rerank
        ocr=ocr,  # pack:ocr
        scholar=scholar,  # pack:scholar
        connectors=connectors,  # pack:connectors
        # new:module:container
        outgoing_webhooks=outgoing_webhooks,  # pack:outgoing-webhooks
        app_search=app_search,  # pack:app-search
        first_steps=first_steps,  # pack:first-steps
        import_export=import_export,  # pack:import-export
        api_keys=api_keys,  # pack:api-keys
        closers=closers,
    )
    built.container = container  # from here on, the container closes what composition opened
    # pack:outgoing-webhooks:start
    if len(_public_events(container.contributions())) != len(offered):
        raise ValueError("a module built after outgoing_webhooks offers public events: build it before")
    # pack:outgoing-webhooks:end
    # Built now, so a duplicate probe fails at startup, and so does a field that holds no module: the probes come from
    # every module's contribution.
    container.diagnostics  # noqa: B018
    # The kernel's own jobs are registered above. The contributions follow in their order, which is also the order in
    # which the handlers of one event type run.
    for contribution in container.contributions():
        analytics_events.register(contribution.analytics_events)
        notice_kinds.register(contribution.notice_kinds)
        app_search.sources.register(contribution.search_sources)  # pack:app-search
        # pack:first-steps:start
        if contribution.first_steps:
            first_steps.steps.register(container.module_of(contribution), contribution.first_steps)
        # pack:first-steps:end
        import_export.formats.register(contribution.row_formats)  # pack:import-export
        for job in contribution.jobs:
            jobs.register(job)
        for subscription in contribution.subscriptions:
            handlers.subscribe(subscription.event, subscription.name, subscription.handler, slow=subscription.slow)
    # pack:api-keys:start
    # What a new key can hold: the permissions of the routes that take one (KEY-05). While keys are off there is no
    # outlet and the sign-in is as without the pack: no token is a key (KEY-01).
    offered_to_keys = routes_taking_keys(router for c in container.contributions() for router in c.routers)
    api_keys.service.offer(offered_to_keys.values())
    if kernel.api_keys is not None:
        kernel.api_keys.connect(api_keys.service)
    # pack:api-keys:end
    # pack:feature-flags:start
    # A module's flags under the name of its field or part, which a flag's key begins with (FLAG-01).
    for name, part in vars(container).items():
        if isinstance(own := getattr(part, "contribution", None), Contribution):
            flag_declarations.register(name, own.feature_flags)
    # pack:feature-flags:end
    # pack:assistant:start
    validate_model_tools([*container.model_tools(), *container.assistant.contribution.model_tools])
    # pack:assistant:end
    # Read now, so that a permission no module registers stops startup rather than reach a request (TEN-02).
    if unregistered := _unregistered_permissions(container.contributions()):
        raise ValueError(
            "a declaration names a permission no module registers: "
            + "; ".join(unregistered)
            + ". Use the Permission a module's domain.py defines, with its grants, or define it there."
        )
    if unread := overrides.unread():
        raise TypeError(f"build_container() got unknown overrides: {', '.join(unread)}")
    return container


# pack:outgoing-webhooks:start
def _public_events(contributions: Iterable[Contribution]) -> list[PublicEvent[Any]]:
    return [event for contribution in contributions for event in contribution.public_events]


# pack:outgoing-webhooks:end
def registered_permissions() -> frozenset[Permission]:
    """Every permission a module registers: each ``Permission`` that a module's ``domain.py`` defines (TEN-02).

    ``build_container`` refuses any other, whatever declares it (``declarations``), and the tests' manifests read this
    list too. A permission is compared whole, so one that reuses a registered name with other
    grants is not registered. The modules are the packages of ``app.modules``, wired into the container or not: a
    permission is registered where it is defined, whether or not a route uses it yet.
    """
    found: set[Permission] = set()
    for package in pkgutil.iter_modules(module_packages.__path__):
        if package.ispkg:
            domain = importlib.import_module(f"{module_packages.__name__}.{package.name}.domain")
            found.update(value for value in vars(domain).values() if isinstance(value, Permission))
    return frozenset(found)


def declarations(contributions: Iterable[Contribution]) -> list[tuple[str, Permission | Access]]:
    """What each route of ``contributions``, and each other operation a contribution offers, declares, paired with
    what declares it, in the order of the contributions: ``("GET /api/v1/projects", PROJECT_READ)``."""
    found: list[tuple[str, Permission | Access]] = []
    for contribution in contributions:
        found += route_requirements([route for router in contribution.routers for route in router.routes], API_PREFIX)
        # pack:mcp:start
        found += [(f"agent tool {tool.name!r}", tool.requirement) for tool in contribution.agent_tools]
        found += [(f"agent resource {item.kind!r}", item.requirement) for item in contribution.agent_resources]
        found += [(f"agent prompt {prompt.name!r}", prompt.requirement) for prompt in contribution.agent_prompts]
        # pack:mcp:end
        # pack:assistant:start
        found += [(f"model tool {tool.name!r}", tool.requirement) for tool in contribution.model_tools]
        # pack:assistant:end
        # pack:app-search:start
        found += [(f"search source {source.kind!r}", source.permission) for source in contribution.search_sources]
        # pack:app-search:end
        # pack:first-steps:start
        found += [(f"first step {step.key!r}", step.permission) for step in contribution.first_steps]
        # pack:first-steps:end
        # pack:import-export:start
        found += [
            (f"row format {declared.kind!r}", permission)
            for declared in contribution.row_formats
            for permission in (declared.read_permission, declared.create_permission)
            if permission is not None
        ]
        # pack:import-export:end
    return found


def _unregistered_permissions(contributions: Iterable[Contribution]) -> list[str]:
    """One line per declaration (``declarations``) of a ``Permission`` no module registers."""
    registered = registered_permissions()
    return [
        f"{where} declares {requirement.name}"
        for where, requirement in declarations(contributions)
        if isinstance(requirement, Permission) and requirement not in registered
    ]


def create_app(container: Container) -> FastAPI:
    kernel = container.kernel
    cron_secret = container.settings.cron_secret
    routers = [build_health_router(kernel.store), build_csp_report_router()]
    for contribution in container.contributions():
        routers += contribution.routers
    guard = JobGuard(kernel.store, kernel.clock, min_spacing_seconds=container.settings.job_min_spacing_seconds)
    routers.append(build_jobs_router(kernel.jobs, cron_secret.get_secret_value() if cron_secret else None, guard))
    if cron_secret is None and container.settings.app_env is AppEnv.PRODUCTION:
        # Not an error: jobs can also run from the CLI. But nothing schedules them otherwise.
        logger.warning(
            "jobs_endpoint_disabled",
            extra={"reason": "CRON_SECRET is not set", "jobs": ",".join(j.name for j in kernel.jobs.all())},
        )
    app = build_fastapi(
        settings=container.settings,
        title=API_TITLE,
        routers=routers,
        inner_middleware=[Middleware(AfterResponseDispatch, dispatcher=kernel.outbox, database=kernel.database)],
        worker_threads=REQUEST_THREADS,
        on_shutdown=container.close,
        flush_telemetry=lambda seconds: flush_telemetry(kernel.analytics, seconds),
        # pack:files:start
        upload_limits={path: n for c in container.contributions() for path, n in c.upload_limits.items()},
        # pack:files:end
    )
    app.state.container = container
    return app


def bootstrap(settings: Settings | None = None) -> Container:
    """Load configuration (unless given, for the telemetry wire test), configure telemetry, and build the container."""
    settings = settings or load_settings()
    configure_logging(settings.log_level)
    init_error_reporting(settings)  # pack:sentry
    return build_container(settings)


def _database(settings: Settings) -> Database:
    if settings.database_url is None:  # pragma: no cover - validated in Settings
        raise RuntimeError("DATABASE_URL is required")
    return Database(
        with_tls_default(settings.database_url.get_secret_value()),
        api_pool_size=settings.database_pool_max_size,
        worker_pool_size=settings.database_worker_pool_max_size,
        connect_timeout=settings.database_connect_timeout_seconds,
        statement_timeout_ms=settings.database_statement_timeout_ms,
        idle_in_transaction_timeout_ms=settings.database_idle_in_transaction_timeout_ms,
        request_threads=REQUEST_THREADS,
        reserved_threads=reserved_request_threads(settings),
        enforce_login_role=requires_restricted_login_role(settings.app_env),
    )


def _analytics(settings: Settings, events: AnalyticsEvents) -> Analytics:
    """The analytics provider's adapter while its settings switch it on, else one that sends nothing."""
    if (adapter := posthog_analytics(settings, events)) is not None:  # pack:posthog
        return adapter  # pack:posthog
    return NoopAnalytics(events)


def _error_reporter(settings: Settings) -> ErrorReporter:
    """The error monitoring adapter's reporter while its settings switch it on, else one that sends nothing."""
    if (reporter := sentry_error_reporter(settings)) is not None:  # pack:sentry
        return reporter  # pack:sentry
    return NoopErrorReporter()


def _drain(outbox: OutboxDispatcher) -> Callable[[], dict[str, int]]:
    def drain() -> dict[str, int]:
        # What the handlers record is the drain's to take (it is due at once), and what it leaves when its time is up
        # waits like any other event. Recorded for the job's request, it would have a pass after the response, with a
        # budget of its own on top of the drain's, and the two together could outlast the function.
        with recorded_events():
            return outbox.drain(time_budget_seconds=TIME_BUDGET_SECONDS).summary()

    return drain
