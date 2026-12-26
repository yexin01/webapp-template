"""A module contributes its jobs and outbox handlers as it contributes its routes: through its ``Contribution``.

``build_container`` registers them, in the order of the contributions, so no module builder changes the kernel. And
``Container.module_contributions()`` collects the contribution of every field that holds a module, so no list of
modules is kept up beside the fields: a module that was wired but left out of such a list lost its routes, probes and
closers without an error. A field that holds no module is refused instead, for the same reason, and so is a declaration
of a permission no module registers. Whatever stops composition closes what it opened, and closing a container runs
every closer, whatever the others raise. No database is needed: building a container connects
to nothing, and a pool opened here connects to nothing either.
"""

from __future__ import annotations

import dataclasses
import logging
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Any, ClassVar
from uuid import uuid4

import pytest
from fastapi import APIRouter, Depends, FastAPI

from app import bootstrap
from app.bootstrap import Container, build_container, registered_permissions
from app.kernel.authorization import Access, Permission
from app.kernel.diagnostics import IntegrationInfo, IntegrationKey, IntegrationMode, IntegrationProbe, Verdict
from app.kernel.events import DomainEvent, EventHandlers, StoredEvent
from app.kernel.http.agent_resources import AgentPrompt, AgentResource  # pack:mcp
from app.kernel.http.agent_tools import AgentTool  # pack:mcp
from app.kernel.http.auth import requires
from app.kernel.infrastructure.db import API_ROLE, WORKER_ROLE, Database
from app.kernel.infrastructure.observability import AnalyticsEvents
from app.kernel.jobs import Job, JobRegistry
from app.kernel.model_tools import ModelTool  # pack:assistant
from app.kernel.notices import (
    Notice,
    NoticeKind,
    NotifierOutlet,  # pack:notifications
)
from app.kernel.ports import Analytics
from app.kernel.tenancy import TenantContext
from app.kernel.wiring import Contribution, Subscription
from app.modules.billing.domain import BILLING_MANAGE, PRO_FEATURE_USE, EntitlementChanged  # pack:stripe
from app.modules.billing.module import build_billing  # pack:stripe
from app.modules.diagnostics.module import DiagnosticsModule
from app.modules.files.api import FileFailed  # pack:files
from app.modules.files.domain import FILE_CREATE, FILE_DELETE, FILE_READ, FileDeleted, FileUploaded  # pack:files
from app.modules.files.module import build_files  # pack:files
from app.modules.identity.domain import UserDeleted  # pack:stripe
from app.modules.identity.module import build_identity
from app.modules.llm.domain import LLM_CHECK  # pack:llm
from app.modules.nlp.domain import NLP_RUN  # pack:nlp
from app.modules.ocr.domain import OCR_RUN  # pack:ocr
from app.modules.projects.domain import PROJECT_CREATE, PROJECT_DELETE, PROJECT_READ, ProjectCreated
from app.modules.projects.module import build_projects
from app.modules.rag.domain import KNOWLEDGE_ADD, KNOWLEDGE_DELETE, KNOWLEDGE_READ  # pack:rag
from app.modules.rerank.domain import RERANK_RUN  # pack:rerank
from app.modules.scholar.domain import SCHOLAR_RUN  # pack:scholar
from app.modules.scrape.domain import SCRAPE_RUN  # pack:scrape
from app.modules.websearch.domain import WEB_SEARCH_RUN  # pack:websearch
from app.settings import Settings
from tests.conftest import make_settings

if TYPE_CHECKING:
    from fractions import Fraction as OnlyWhileTypeChecking

# What a built container registers: the kernel's two jobs, and the jobs and handlers of the modules, exactly as the
# builders registered them before they contributed them. A module that adds a job or a handler adds it here.
JOBS = [
    ("drain-outbox", "15 2 * * *"),
    ("prune-expired", "0 5 * * *"),
    ("prune-llm-usage", "45 4 * * *"),  # pack:llm
    ("prune-notifications", "30 4 * * *"),  # pack:notifications
    ("prune-webhook-deliveries", "30 5 * * *"),  # pack:outgoing-webhooks
    ("reconcile-billing", "0 4 * * *"),  # pack:stripe
    ("reconcile-memberships", "30 3 * * *"),
    ("reindex-knowledge", "50 3 * * *"),  # pack:rag
    ("sweep-files", "40 3 * * *"),  # pack:files
]
HANDLERS = {
    "billing.entitlement_changed": ["billing.analytics", "billing.notify_plan_change"],  # pack:stripe
    "files.file_deleted": ["files.delete_objects"],  # pack:files
    "files.file_failed": ["files.tell_failed"],  # pack:files
    "files.file_ready": ["rag.file_ready"],  # pack:rag
    "files.uploaded": ["files.extract"],  # pack:files
    "identity.user_deleted": ["billing.end_deleted_users_subscription"],  # pack:stripe
    "projects.created": ["projects.analytics"],
    "rag.document_added": ["rag.cut"],  # pack:rag
    "rag.document_failed": ["rag.tell_failed"],  # pack:rag
    "rag.document_ready": ["rag.tell_ready"],  # pack:rag
    "rag.passages_stored": ["rag.embed"],  # pack:rag
}
HANDLERS["files.file_failed"].append("rag.file_failed")  # pack:rag
# A module of your own is built here: what it adds to a type that others handle too goes under this line.
# pack:outgoing-webhooks:start
HANDLERS["projects.created"].append("outgoing_webhooks.fan_out")
HANDLERS["files.file_deleted"].append("outgoing_webhooks.fan_out")  # pack:files
HANDLERS["files.file_failed"].append("outgoing_webhooks.fan_out")  # pack:files
HANDLERS["files.file_ready"].append("outgoing_webhooks.fan_out")  # pack:rag
HANDLERS["rag.document_failed"].append("outgoing_webhooks.fan_out")  # pack:rag
HANDLERS["rag.document_ready"].append("outgoing_webhooks.fan_out")  # pack:rag
HANDLERS.setdefault("identity.user_deleted", []).append("outgoing_webhooks.forget_user")
HANDLERS["outgoing_webhooks.delivery_due"] = ["outgoing_webhooks.deliver"]
# pack:outgoing-webhooks:end
HANDLERS.setdefault("identity.user_deleted", []).append("api_keys.forget_user")  # pack:api-keys
HANDLERS["api_keys.key_created"] = ["api_keys.tell_created"]  # pack:api-keys
SLOW_TYPES = [
    # The types with a slow handler, whose events run apart from the others (ARCH-15): a module that subscribes one as
    # slow adds its type here. (The comment also keeps the list's shape when every pack's line is removed.)
    "files.file_deleted",  # pack:files
    "files.uploaded",  # pack:files
    "identity.user_deleted",  # pack:stripe
    "outgoing_webhooks.delivery_due",  # pack:outgoing-webhooks
    "rag.document_added",  # pack:rag
    "rag.passages_stored",  # pack:rag
]


@dataclass(frozen=True, slots=True, kw_only=True)
class Pinged(DomainEvent):
    event_type: ClassVar[str] = "tests.pinged"


@dataclass(frozen=True, slots=True, kw_only=True)
class Unreadable(DomainEvent):
    """An event with a field that no payload can hold: ``EventHandlers.subscribe`` refuses it."""

    event_type: ClassVar[str] = "tests.unreadable"
    amount: Decimal


@dataclass(frozen=True, slots=True, kw_only=True)
class Unresolvable(DomainEvent):
    """An event whose field type is imported only while type checking: reading its annotations raises ``NameError``."""

    event_type: ClassVar[str] = "tests.unresolvable"
    owner: OnlyWhileTypeChecking


@dataclass
class Misnamed:
    """A module whose contribution is under another name."""

    contributions: Contribution


@dataclass
class Mistyped:
    """A module whose contribution is not a ``Contribution``."""

    contribution: list[Contribution]


def ignore(event: StoredEvent) -> None:
    """A handler that does nothing."""


def nothing() -> dict[str, int]:
    return {}


def job(name: str) -> Job:
    return Job(name, "A job of the test.", "0 1 * * *", nothing)


def subscribed(handlers: EventHandlers) -> dict[str, list[str]]:
    """The handler names of each event type, in subscription order (``EventHandlers`` has no public view of it)."""
    return {event_type: [name for name, _ in found] for event_type, found in handlers._handlers.items()}


def names(handlers: EventHandlers, event_type: str) -> list[str]:
    return [name for name, _ in handlers.for_type(event_type)]


class SecondIdentityProbe:
    """A probe for the integration the identity module already probes: the diagnostics refuse two for one
    integration."""

    info = IntegrationInfo(IntegrationKey.IDENTITY, "Second", IntegrationMode.MOCK)

    def check(self, ctx: TenantContext) -> Verdict:  # pragma: no cover - startup stops first
        raise AssertionError("not run")


def also_contribute(
    monkeypatch: pytest.MonkeyPatch,
    builder: str,
    *,
    jobs: Sequence[Job] = (),
    subscriptions: Sequence[Subscription[Any]] = (),
    probes: Sequence[IntegrationProbe] = (),
    routers: Sequence[APIRouter] = (),
    notice_kinds: Sequence[NoticeKind] = (),
    # pack:mcp:start
    # Maps the module's own agent tools to those it contributes.
    agent_tools: Callable[[list[AgentTool]], list[AgentTool]] | None = None,
    # Its own agent resources and prompts, likewise.
    agent_resources: Callable[[list[AgentResource]], list[AgentResource]] | None = None,
    agent_prompts: Callable[[list[AgentPrompt]], list[AgentPrompt]] | None = None,
    # pack:mcp:end
    # pack:assistant:start
    # Maps the module's own tools for the assistant to those it contributes.
    model_tools: Callable[[list[ModelTool]], list[ModelTool]] | None = None,
    # pack:assistant:end
    closed: list[str] | None = None,
    note: str | None = None,
) -> list[str]:
    """Make ``bootstrap.<builder>`` return a contribution that holds these as well, as ``test_composition`` does for
    probes. The list it returns names the builder (``note`` if given) each time that contribution is closed: ``closed``
    if given, so that several builders note into one list, in the order they are closed."""
    build = getattr(bootstrap, builder)
    closed = [] if closed is None else closed
    noted = builder if note is None else note

    def build_and_add(*args: Any, **kwargs: Any) -> Any:
        module = build(*args, **kwargs)
        module.contribution.jobs += jobs
        module.contribution.subscriptions += subscriptions
        module.contribution.probes += probes
        module.contribution.routers += routers
        module.contribution.notice_kinds += notice_kinds
        # pack:mcp:start
        if agent_tools is not None:
            module.contribution.agent_tools = agent_tools(module.contribution.agent_tools)
        if agent_resources is not None:
            module.contribution.agent_resources = agent_resources(module.contribution.agent_resources)
        if agent_prompts is not None:
            module.contribution.agent_prompts = agent_prompts(module.contribution.agent_prompts)
        # pack:mcp:end
        # pack:assistant:start
        if model_tools is not None:
            module.contribution.model_tools = model_tools(module.contribution.model_tools)
        # pack:assistant:end
        module.contribution.closers.append(lambda: closed.append(noted))
        return module

    monkeypatch.setattr(bootstrap, builder, build_and_add)
    return closed


class PoolCloseError(Exception):
    """What a pool of these tests raises once it has closed."""


def open_the_pools(database: Database, closed: list[str], *, failing: Collection[str] = ()) -> list[Any]:
    """Open both of ``database``'s pools, the API pool first, as the first transaction of each role would (a pool opens
    on first use, and with no connection kept it connects to nothing yet), and note each pool's name in ``closed`` when
    it closes. Each pool named in ``failing`` raises ``PoolCloseError`` once it has closed, with a message that no log
    record may hold."""
    pools = [database._pool(API_ROLE), database._pool(WORKER_ROLE)]
    for pool in pools:
        close = pool.close

        def closing(timeout: float = 5.0, *, close: Callable[[float], None] = close, name: str = pool.name) -> None:
            closed.append(name)
            close(timeout)
            if name in failing:
                raise PoolCloseError(f"the {name} pool could not close")

        pool.close = closing  # type: ignore[method-assign]
    assert [pool.name for pool in pools] == [API_ROLE, WORKER_ROLE]
    return pools


def note_database_close(
    monkeypatch: pytest.MonkeyPatch, closed: list[str], *, open_pools: bool = False, failing_pool: str | None = None
) -> list[Any]:
    """Append ``"database"`` to ``closed`` when the container closes its database: its pools are what a failed
    startup must not leave open. With ``open_pools``, the database opens both pools as soon as it is built
    (``open_the_pools``, which notes each as it closes and fails ``failing_pool``), and the list returned holds them."""
    build: Callable[[Settings], Database] = bootstrap._database
    pools: list[Any] = []

    def database(settings: Settings) -> Database:
        built = build(settings)
        if open_pools:
            pools.extend(open_the_pools(built, closed, failing=() if failing_pool is None else (failing_pool,)))
        close = built.close

        def closing() -> None:
            closed.append("database")
            close()

        built.close = closing  # type: ignore[method-assign]
        return built

    monkeypatch.setattr(bootstrap, "_database", database)
    return pools


def note_analytics_shutdown(
    monkeypatch: pytest.MonkeyPatch, closed: list[str], *, error: Exception | None = None
) -> None:
    """Append ``"analytics"`` to ``closed`` when the kernel's analytics shut down: with sandbox or live analytics, the
    provider client's threads are what a failed startup must not leave running. With ``error``, the shutdown raises it
    once it has shut the client down."""
    build: Callable[[Settings, AnalyticsEvents], Analytics] = bootstrap._analytics

    def analytics(settings: Settings, events: AnalyticsEvents) -> Analytics:
        built = build(settings, events)
        shutdown = built.shutdown

        def shutting_down() -> None:
            closed.append("analytics")
            shutdown()
            if error is not None:
                raise error

        built.shutdown = shutting_down  # type: ignore[method-assign]
        return built

    monkeypatch.setattr(bootstrap, "_analytics", analytics)


def fail_to_build(monkeypatch: pytest.MonkeyPatch, builder: str, error: Exception) -> None:
    """Make ``bootstrap.<builder>`` raise ``error`` instead of building its module."""

    def failing(*args: Any, **kwargs: Any) -> Any:
        raise error

    monkeypatch.setattr(bootstrap, builder, failing)


class BuilderError(Exception):
    """What a module builder of these tests raises."""


def note_diagnostics_close(monkeypatch: pytest.MonkeyPatch, closed: list[str]) -> None:
    """Append ``"diagnostics"`` to ``closed`` when the diagnostics' contribution is closed. The diagnostics are built
    from the modules, after them: a startup that fails before they are built has nothing of theirs to close."""
    build: Callable[..., DiagnosticsModule] = bootstrap.build_diagnostics

    def diagnostics(*args: Any, **kwargs: Any) -> DiagnosticsModule:
        built = build(*args, **kwargs)
        built.contribution.closers.append(lambda: closed.append("diagnostics"))
        return built

    monkeypatch.setattr(bootstrap, "build_diagnostics", diagnostics)


def test_a_notice_kind_declared_twice_stops_startup_and_closes_the_container(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """NTF-03: a user turns a kind off by its name, so two modules cannot share one."""
    kind = NoticeKind("tests.twice", "Twice")
    closed: list[str] = []
    also_contribute(monkeypatch, "build_identity", notice_kinds=[kind], closed=closed)
    also_contribute(monkeypatch, "build_projects", notice_kinds=[kind], closed=closed)
    note_database_close(monkeypatch, closed)
    with pytest.raises(ValueError, match=r"notice kind 'tests\.twice' is declared twice"):
        build_container(make_settings())
    assert sorted(closed) == ["build_identity", "build_projects", "database"]


def test_the_notifier_of_a_built_container_knows_the_kinds_the_modules_declare(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """NTF-02: whether or not anything stores notices, a module may send only a kind it declared. Nothing here
    reaches the database: the kind is checked first."""
    also_contribute(monkeypatch, "build_projects", notice_kinds=[NoticeKind("tests.declared", "Declared")])
    container = build_container(make_settings())
    try:
        kernel = container.kernel
        assert "tests.declared" in [kind.name for kind in kernel.notice_kinds.all()]
        unknown = Notice(user_id=uuid4(), kind="tests.nobody", title="A title", key="tests.nobody:1")
        with pytest.raises(ValueError, match=r"no module declared the notice kind 'tests\.nobody'"):
            kernel.notifier.notify(unknown)
    finally:
        container.close()


def test_a_test_can_put_its_own_notifier_behind_the_port() -> None:
    class Recording:
        def notify(self, notice: Notice) -> None:  # pragma: no cover - nothing sends here
            return None

    recording = Recording()
    container = build_container(make_settings(), notifier=recording)
    try:
        assert container.kernel.notifier is recording
    finally:
        container.close()


# pack:notifications:start
def test_what_the_modules_tell_reaches_the_store_wherever_in_the_build_they_are() -> None:
    container = build_container(make_settings())
    try:
        notifier = container.kernel.notifier
        assert isinstance(notifier, NotifierOutlet)
        assert notifier.target is container.notifications.service
    finally:
        container.close()


# pack:notifications:end
def test_module_contributions_are_those_of_the_fields_that_have_one_in_field_order() -> None:
    container = build_container(make_settings())
    try:
        owners = {
            f.name: getattr(container, f.name).contribution
            for f in dataclasses.fields(container)
            if isinstance(getattr(getattr(container, f.name), "contribution", None), Contribution)
        }
        assert {
            "identity",
            "feature_flags",  # pack:feature-flags
            "notifications",  # pack:notifications
            "audit",  # pack:audit
            "billing",  # pack:stripe
            "email",  # pack:resend
            "files",  # pack:files
            "projects",
            "llm",  # pack:llm
            "rag",  # pack:rag
            "websearch",  # pack:websearch
            "scrape",  # pack:scrape
            "rerank",  # pack:rerank
            "ocr",  # pack:ocr
            "scholar",  # pack:scholar
            "nlp",  # pack:nlp
            "first_steps",  # pack:first-steps
            "import_export",  # pack:import-export
            "connectors",  # pack:connectors
        } <= owners.keys()
        assert owners.keys().isdisjoint({"settings", "kernel", "closers"})
        # Every field holds a module but the platform's own, which the refusal of a field with no module skips.
        assert owners.keys() == {f.name for f in dataclasses.fields(container)} - bootstrap.PLATFORM_FIELDS
        found = container.module_contributions()
        assert [id(contribution) for contribution in found] == [id(contribution) for contribution in owners.values()]
        # The parts built from these (the diagnostics from their probes, for one) come after, and are not fields.
        assert [id(c) for c in container.contributions()] == [
            *map(id, found),
            id(container.diagnostics.contribution),
            id(container.mcp.contribution),  # pack:mcp
            id(container.assistant.contribution),  # pack:assistant
        ]
    finally:
        container.close()


def test_a_module_added_as_a_field_is_collected_with_no_list_to_edit(monkeypatch: pytest.MonkeyPatch) -> None:
    """Routes, jobs, handlers and closers of a field that holds a ``contribution``: nothing else names the module."""
    closed: list[str] = []
    router = APIRouter()
    contribution = Contribution(
        routers=[router],
        closers=[lambda: closed.append("extra")],
        jobs=[job("extra-job")],
        subscriptions=[Subscription(Pinged, "extra.pinged", ignore)],
    )

    @dataclass
    class Extra:
        contribution: Contribution

    @dataclass
    class WithExtra(Container):
        extra: Extra = field(default_factory=lambda: Extra(contribution))

    monkeypatch.setattr(bootstrap, "Container", WithExtra)
    container = build_container(make_settings())
    try:
        assert container.module_contributions()[-1] is contribution
        assert any(router is routed for c in container.contributions() for routed in c.routers)
        assert "extra-job" in [registered.name for registered in container.kernel.jobs.all()]
        assert names(container.kernel.handlers, Pinged.event_type) == ["extra.pinged"]
    finally:
        container.close()
    assert closed == ["extra"]


@pytest.mark.parametrize(
    "held",
    [
        pytest.param(lambda: Misnamed(Contribution(jobs=[job("extra-job")])), id="contribution misnamed"),
        pytest.param(lambda: Mistyped([Contribution(jobs=[job("extra-job")])]), id="contribution mistyped"),
        pytest.param(object, id="no contribution"),
    ],
)
def test_a_field_that_holds_no_module_stops_startup_and_closes_the_container(
    monkeypatch: pytest.MonkeyPatch, held: Callable[[], object]
) -> None:
    """Every field but ``settings``, ``kernel`` and ``closers`` holds a module (ARCH-18). One whose ``contribution``
    is missing or of another type is a wiring mistake: left out, its routes, jobs, handlers and closers would be
    lost without an error."""
    closed = also_contribute(monkeypatch, "build_projects")
    note_diagnostics_close(monkeypatch, closed)
    note_database_close(monkeypatch, closed)

    @dataclass
    class WithExtra(Container):
        extra: object = field(default_factory=held)

    monkeypatch.setattr(bootstrap, "Container", WithExtra)
    with pytest.raises(TypeError, match=r"^Container\.extra holds no module: "):
        build_container(make_settings())
    assert closed == ["build_projects", "database"]


def test_a_second_probe_for_one_integration_stops_startup_and_closes_the_container(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The diagnostics are built at startup so that a duplicate probe fails there (ARCH-18), and then nothing that
    composition opened stays open."""
    closed = also_contribute(monkeypatch, "build_projects", probes=[SecondIdentityProbe()])
    note_diagnostics_close(monkeypatch, closed)
    note_database_close(monkeypatch, closed)
    with pytest.raises(ValueError, match="Duplicate integration probe keys: identity"):
        build_container(make_settings())
    assert closed == ["build_projects", "database"]


def test_a_built_container_has_the_jobs_and_handlers_it_had_when_the_builders_registered_them() -> None:
    container = build_container(make_settings())
    try:
        kernel = container.kernel
        assert [(registered.name, registered.schedule) for registered in kernel.jobs.all()] == JOBS
        found = subscribed(kernel.handlers)
        # pack:outgoing-webhooks:start
        # The fan-out of outgoing webhooks handles every event a module offers, one made by pnpm new:module too: an
        # event that only it handles is not listed above.
        found = {event: handlers for event, handlers in found.items() if handlers != ["outgoing_webhooks.fan_out"]}
        # pack:outgoing-webhooks:end
        assert found == HANDLERS
        for event_type, expected in HANDLERS.items():
            assert names(kernel.handlers, event_type) == expected
        assert kernel.handlers.slow_types() == SLOW_TYPES
    finally:
        container.close()


def test_a_slow_subscription_makes_its_events_type_slow_for_every_handler(monkeypatch: pytest.MonkeyPatch) -> None:
    """An event is claimed as a whole, so one slow handler puts every handler of its type on the slow places. A type
    nobody subscribes to is not slow (ARCH-15)."""
    also_contribute(
        monkeypatch,
        "build_projects",
        subscriptions=[
            Subscription(Pinged, "projects.pinged", ignore),
            Subscription(Pinged, "projects.waits", ignore, slow=True),
        ],
    )
    container = build_container(make_settings())
    try:
        handlers = container.kernel.handlers
        assert handlers.is_slow(Pinged.event_type)
        assert not handlers.is_slow(ProjectCreated.event_type)
        assert not handlers.is_slow("tests.nobody_subscribes")
        assert handlers.slow_types() == sorted([Pinged.event_type, *SLOW_TYPES])
    finally:
        container.close()


def test_handlers_of_one_event_type_run_in_the_order_of_the_contributions_then_of_each_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Patched last to first, so that the order is not the order the builders were wrapped in."""
    also_contribute(
        monkeypatch,
        "build_projects",
        subscriptions=[Subscription(Pinged, "projects.pinged", ignore), Subscription(Pinged, "projects.also", ignore)],
    )
    also_contribute(monkeypatch, "build_identity", subscriptions=[Subscription(Pinged, "identity.pinged", ignore)])
    container = build_container(make_settings())
    try:
        expected = ["identity.pinged", "projects.pinged", "projects.also"]
        assert names(container.kernel.handlers, Pinged.event_type) == expected
    finally:
        container.close()


def test_a_builder_registers_nothing_on_the_kernel_and_returns_what_it_contributes() -> None:
    settings = make_settings()
    built = build_container(settings)
    try:
        kernel = dataclasses.replace(built.kernel, handlers=EventHandlers(), jobs=JobRegistry())
        identity = build_identity(settings, settings, kernel, {})
        billing = build_billing(settings, settings, kernel, identity.auth, {})  # pack:stripe
        files = build_files(kernel, identity.auth, settings, settings, {})  # pack:files
        projects = build_projects(kernel, identity.auth)
        contributions = [
            identity.contribution,
            billing.contribution,  # pack:stripe
            files.contribution,  # pack:files
            projects.contribution,
        ]
        try:
            assert kernel.jobs.all() == []
            assert subscribed(kernel.handlers) == {}
            assert [registered.name for c in contributions for registered in c.jobs] == [
                "reconcile-memberships",
                "reconcile-billing",  # pack:stripe
                "sweep-files",  # pack:files
            ]
            assert identity.contribution.jobs[0].run == identity.reconciler.run
            assert [(s.event, s.name, s.handler) for c in contributions for s in c.subscriptions] == [
                # pack:stripe:start
                (EntitlementChanged, "billing.analytics", billing.service.capture_entitlement_change),
                (EntitlementChanged, "billing.notify_plan_change", billing.service.notify_plan_change),
                (UserDeleted, "billing.end_deleted_users_subscription", billing.service.end_deleted_users_subscription),
                # pack:stripe:end
                # pack:files:start
                (FileUploaded, "files.extract", files.service.extract),
                (FileDeleted, "files.delete_objects", files.service.delete_objects),
                (FileFailed, "files.tell_failed", files.service.tell_failed),
                # pack:files:end
                (ProjectCreated, "projects.analytics", projects.service.capture_created),
            ]
        finally:
            for contribution in contributions:
                for closer in contribution.closers:
                    closer()
    finally:
        built.close()


@pytest.mark.parametrize(
    ("jobs", "subscriptions", "error", "message"),
    [
        pytest.param(
            [],
            [Subscription(ProjectCreated, "projects.analytics", ignore)],
            ValueError,
            "already subscribed",
            id="repeated",
        ),
        pytest.param(
            [], [Subscription(Pinged, "Not Valid", ignore)], ValueError, "invalid handler name", id="malformed"
        ),
        pytest.param(
            [], [Subscription(Unreadable, "tests.unreadable", ignore)], TypeError, "cannot hold", id="unreadable-event"
        ),
        pytest.param([job("drain-outbox")], [], ValueError, "already registered", id="job-of-the-kernel"),
        pytest.param([job("reconcile-memberships")], [], ValueError, "already registered", id="job-of-another-module"),
        # Not only the refusals above: whatever stops composition closes what is open.
        pytest.param(
            [],
            [Subscription(Unresolvable, "tests.unresolvable", ignore)],
            NameError,
            "OnlyWhileTypeChecking",
            id="unresolvable-annotation",
        ),
        pytest.param([object()], [], AttributeError, "name", id="not-a-job"),
    ],
)
def test_a_contribution_that_cannot_be_registered_stops_startup_and_closes_the_container(
    monkeypatch: pytest.MonkeyPatch,
    jobs: list[Job],
    subscriptions: list[Subscription[Any]],
    error: type[Exception],
    message: str,
) -> None:
    closed = also_contribute(monkeypatch, "build_projects", jobs=jobs, subscriptions=subscriptions)
    note_diagnostics_close(monkeypatch, closed)
    note_database_close(monkeypatch, closed)
    with pytest.raises(error, match=message):
        build_container(make_settings())
    # The diagnostics are built before the contributions are registered, so theirs are closed as well.
    assert closed == ["build_projects", "diagnostics", "database"]


def test_closing_a_built_container_runs_every_closer_once_in_order(monkeypatch: pytest.MonkeyPatch) -> None:
    """The modules' closers in field order, then those of the parts built from them (the diagnostics), then the
    container's own: the database last."""
    closed = also_contribute(monkeypatch, "build_projects")
    note_diagnostics_close(monkeypatch, closed)
    note_database_close(monkeypatch, closed)
    build_container(make_settings()).close()
    assert closed == ["build_projects", "diagnostics", "database"]


# The module builders, in the order build_container calls them.
BUILDERS = [
    "build_identity",
    "build_feature_flags",  # pack:feature-flags
    "build_notifications",  # pack:notifications
    "build_audit",  # pack:audit
    "build_billing",  # pack:stripe
    "build_email",  # pack:resend
    "build_ocr",  # pack:ocr
    "build_files",  # pack:files
    "build_projects",
    "build_websearch",  # pack:websearch
    "build_scrape",  # pack:scrape
    "build_rerank",  # pack:rerank
    "build_scholar",  # pack:scholar
    "build_llm",  # pack:llm
    "build_rag",  # pack:rag
    "build_nlp",  # pack:nlp
    "build_outgoing_webhooks",  # pack:outgoing-webhooks
    "build_app_search",  # pack:app-search
    "build_first_steps",  # pack:first-steps
    "build_import_export",  # pack:import-export
]


@pytest.mark.parametrize("failing", BUILDERS)
def test_a_builder_that_fails_closes_what_the_builders_before_it_opened_and_its_error_propagates(
    monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    """No container exists yet to close what the earlier builders opened (pools, threads, clients). The modules built
    before the failing builder are closed, the last one first, then the kernel's analytics and its database, which
    were opened before them; and the builder's own error propagates."""
    closed: list[str] = []
    for builder in BUILDERS:
        also_contribute(monkeypatch, builder, closed=closed)
    note_analytics_shutdown(monkeypatch, closed)
    note_database_close(monkeypatch, closed)
    error = BuilderError()
    fail_to_build(monkeypatch, failing, error)
    with pytest.raises(BuilderError) as caught:
        build_container(make_settings())
    assert caught.value is error
    built_before = BUILDERS[: BUILDERS.index(failing)]
    assert closed == [*reversed(built_before), "analytics", "database"]


# The builder of each field of the container that holds a module. A module that pnpm new:module adds is a field, so its
# builder is among these when pnpm test:new-module runs this file, though not in BUILDERS.
MODULE_BUILDERS = [f"build_{f.name}" for f in dataclasses.fields(Container) if f.name not in bootstrap.PLATFORM_FIELDS]


def note_calls_and_fail_the_last(
    monkeypatch: pytest.MonkeyPatch, builders: Sequence[str], called: list[str], error: Exception
) -> None:
    """Make each of ``builders`` note its name in ``called`` when it is called, and the last of them to be called raise
    ``error`` instead of building its module, whichever builder that is."""

    def noting(builder: str) -> Callable[..., Any]:
        build = getattr(bootstrap, builder)

        def building(*args: Any, **kwargs: Any) -> Any:
            called.append(builder)
            if len(called) == len(builders):
                raise error
            return build(*args, **kwargs)

        return building

    for builder in builders:
        monkeypatch.setattr(bootstrap, builder, noting(builder))


def test_every_module_of_the_container_is_closed_when_the_builder_called_last_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``build_container`` builds every module through ``built.add``, the ones ``pnpm new:module`` adds too, so each is
    closed if a builder after it fails. A generated module's builder line that left ``built.add`` out would leave that
    module open, and fails here when ``pnpm test:new-module`` runs the suite."""
    assert set(BUILDERS) <= set(MODULE_BUILDERS)
    closed: list[str] = []
    for builder in MODULE_BUILDERS:
        also_contribute(monkeypatch, builder, closed=closed)
    note_analytics_shutdown(monkeypatch, closed)
    note_database_close(monkeypatch, closed)
    called: list[str] = []
    error = BuilderError()
    note_calls_and_fail_the_last(monkeypatch, MODULE_BUILDERS, called, error)
    with pytest.raises(BuilderError) as caught:
        build_container(make_settings())
    assert caught.value is error
    assert sorted(called) == sorted(MODULE_BUILDERS)  # each module's builder, once
    assert closed == [*reversed(called[:-1]), "analytics", "database"]


def refuse_to_close() -> None:
    raise RuntimeError("closed twice")


def test_a_closer_that_fails_after_a_builder_failed_is_logged_and_the_others_still_run(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The builder's error is the one that propagates, whatever closing what came before it meets."""
    closed = also_contribute(monkeypatch, "build_identity")
    build_identity = bootstrap.build_identity

    def identity_that_cannot_close(*args: Any, **kwargs: Any) -> Any:
        module = build_identity(*args, **kwargs)
        module.contribution.closers.insert(0, refuse_to_close)
        return module

    monkeypatch.setattr(bootstrap, "build_identity", identity_that_cannot_close)
    note_analytics_shutdown(monkeypatch, closed)
    note_database_close(monkeypatch, closed)
    error = BuilderError()
    fail_to_build(monkeypatch, "build_projects", error)
    with caplog.at_level(logging.WARNING, logger="app.bootstrap"), pytest.raises(BuilderError) as caught:
        build_container(make_settings())
    assert caught.value is error
    # identity's own closer still ran after the one that failed, and so did everything opened before identity.
    assert closed == ["build_identity", "analytics", "database"]
    [record] = [record for record in caplog.records if record.getMessage() == "startup_close_failed"]
    assert (record.levelno, record.closer, record.error_type) == (logging.WARNING, "refuse_to_close", "RuntimeError")
    # Never the message, which could quote a connection string: not in the line, and in no field of the record either,
    # since the JSON formatter writes every extra field out.
    assert "closed twice" not in caplog.text
    assert "closed twice" not in repr(vars(record))


def test_a_modules_own_closers_run_in_the_order_it_registered_them_at_shutdown_and_after_a_builder_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed startup closes the last module built first, but runs each module's own closers in the order the module
    registered them, as ``Container.close`` does at shutdown: a module lists its closers in the order they must run."""
    closed = also_contribute(monkeypatch, "build_identity", note="identity: first")
    also_contribute(monkeypatch, "build_identity", closed=closed, note="identity: second")
    note_database_close(monkeypatch, closed)
    build_container(make_settings()).close()
    assert closed == ["identity: first", "identity: second", "database"]
    closed.clear()
    fail_to_build(monkeypatch, "build_projects", BuilderError())
    with pytest.raises(BuilderError):
        build_container(make_settings())
    assert closed == ["identity: first", "identity: second", "database"]


class CloserError(Exception):
    """What a closer of these tests raises."""


def raising(name: str, error: Exception, closed: list[str]) -> Callable[[], None]:
    """A closer, logged as ``name``, that notes ``name`` in ``closed`` and raises ``error``."""

    def close() -> None:
        closed.append(name)
        raise error

    close.__qualname__ = name
    return close


def add_closer(monkeypatch: pytest.MonkeyPatch, builder: str, closer: Callable[[], None]) -> None:
    """Make ``bootstrap.<builder>``'s module register ``closer`` after its own."""
    build = getattr(bootstrap, builder)

    def build_and_add(*args: Any, **kwargs: Any) -> Any:
        module = build(*args, **kwargs)
        module.contribution.closers.append(closer)
        return module

    monkeypatch.setattr(bootstrap, builder, build_and_add)


def logged(caplog: pytest.LogCaptureFixture, event: str) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.getMessage() == event]


def test_closing_a_container_runs_every_closer_though_some_fail_then_raises_the_first(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A closer that raises stops none of the others: the analytics, each module's closers, those of the parts built
    from the modules and the kernel's (the database) all run, in the order they always run. Each failure is logged, and
    once all have run, the first is raised: the closer's own error, with a note naming those that failed after it."""
    closed = also_contribute(monkeypatch, "build_identity")
    first, second = CloserError("identity could not close"), CloserError("projects could not close")
    add_closer(monkeypatch, "build_identity", raising("identity_closer", first, closed))
    add_closer(monkeypatch, "build_projects", raising("projects_closer", second, closed))
    note_diagnostics_close(monkeypatch, closed)
    note_analytics_shutdown(monkeypatch, closed)
    note_database_close(monkeypatch, closed)
    container = build_container(make_settings())
    with caplog.at_level(logging.WARNING, logger="app.bootstrap"), pytest.raises(CloserError) as caught:
        container.close()
    assert caught.value is first
    assert closed == ["analytics", "build_identity", "identity_closer", "projects_closer", "diagnostics", "database"]
    records = logged(caplog, "container_close_failed")
    assert [(record.levelno, record.closer, record.error_type) for record in records] == [
        (logging.WARNING, "identity_closer", "CloserError"),
        (logging.WARNING, "projects_closer", "CloserError"),
    ]
    assert first.__notes__ == [
        "Closers that failed after it: projects_closer (CloserError); each is logged as container_close_failed."
    ]
    # Never an error's message, which could quote a connection string: not in a line, in no field of a record (the JSON
    # formatter writes every extra field out), and not in the note.
    for message in ("identity could not close", "projects could not close"):
        assert message not in caplog.text
        assert all(message not in repr(vars(record)) for record in records)
    assert not logged(caplog, "startup_close_failed")


def test_closing_a_container_runs_every_closer_when_the_kernels_own_fail(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The same rule for the kernel's closers: the analytics shut down first and fail, the modules still close, and so
    does the database, whose pools each close, the newest first, though the newest one fails."""
    closed = also_contribute(monkeypatch, "build_identity")
    analytics_error = CloserError("analytics could not shut down")
    note_analytics_shutdown(monkeypatch, closed, error=analytics_error)
    pools = note_database_close(monkeypatch, closed, open_pools=True, failing_pool=WORKER_ROLE)
    container = build_container(make_settings())
    with caplog.at_level(logging.WARNING, logger="app.bootstrap"), pytest.raises(CloserError) as caught:
        container.close()
    assert caught.value is analytics_error
    assert closed == ["analytics", "build_identity", "database", WORKER_ROLE, API_ROLE]
    assert [pool.closed for pool in pools] == [True, True]
    assert [record.error_type for record in logged(caplog, "container_close_failed")] == [
        "CloserError",
        "PoolCloseError",
    ]
    [note] = analytics_error.__notes__
    assert note.endswith(".closing (PoolCloseError); each is logged as container_close_failed.")


def test_the_note_names_every_closer_that_failed_after_the_first_in_order_each_with_its_own_error_type(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Three closers fail: the bootstrap's logger logs each, in the order they ran, and the first error carries one
    note naming the two others, each with the type of the error it raised."""
    closed: list[str] = []
    first = CloserError("identity could not close")
    add_closer(monkeypatch, "build_identity", raising("identity_closer", first, closed))
    add_closer(
        monkeypatch, "build_projects", raising("projects_closer", TimeoutError("projects could not close"), closed)
    )
    diagnostics_error = OSError("diagnostics could not close")
    add_closer(monkeypatch, "build_diagnostics", raising("diagnostics_closer", diagnostics_error, closed))
    container = build_container(make_settings())
    with caplog.at_level(logging.WARNING, logger="app.bootstrap"), pytest.raises(CloserError) as caught:
        container.close()
    assert caught.value is first
    assert closed == ["identity_closer", "projects_closer", "diagnostics_closer"]
    assert [(record.name, record.closer, record.error_type) for record in logged(caplog, "container_close_failed")] == [
        ("app.bootstrap", "identity_closer", "CloserError"),
        ("app.bootstrap", "projects_closer", "TimeoutError"),
        ("app.bootstrap", "diagnostics_closer", "OSError"),
    ]
    assert first.__notes__ == [
        "Closers that failed after it: projects_closer (TimeoutError), diagnostics_closer (OSError); "
        "each is logged as container_close_failed."
    ]


def test_a_closer_that_fails_alone_raises_its_own_error_with_no_note(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """No other closer failed, so the caller gets the closer's error as it was raised: nothing is added to it."""
    closed: list[str] = []
    error = CloserError("identity could not close")
    add_closer(monkeypatch, "build_identity", raising("identity_closer", error, closed))
    container = build_container(make_settings())
    with caplog.at_level(logging.WARNING, logger="app.bootstrap"), pytest.raises(CloserError) as caught:
        container.close()
    assert caught.value is error
    assert not hasattr(error, "__notes__")
    [record] = logged(caplog, "container_close_failed")
    assert (record.name, record.closer, record.error_type) == ("app.bootstrap", "identity_closer", "CloserError")


def test_a_closer_that_fails_when_composition_fails_after_the_container_exists_is_logged_and_composition_error_propagates(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Composition's own error is the one that propagates, as when a builder fails before the container exists, and the
    container's closers all run; a closer that fails there is logged as ``startup_close_failed``."""
    closed = also_contribute(monkeypatch, "build_projects", jobs=[job("drain-outbox")])
    add_closer(
        monkeypatch, "build_identity", raising("identity_closer", CloserError("identity could not close"), closed)
    )
    note_database_close(monkeypatch, closed)
    with (
        caplog.at_level(logging.WARNING, logger="app.bootstrap"),
        pytest.raises(ValueError, match="already registered"),
    ):
        build_container(make_settings())
    assert closed == ["identity_closer", "build_projects", "database"]
    [record] = logged(caplog, "startup_close_failed")
    assert (record.name, record.levelno, record.closer, record.error_type) == (
        "app.bootstrap",
        logging.WARNING,
        "identity_closer",
        "CloserError",
    )
    assert "identity could not close" not in repr(vars(record))
    assert not logged(caplog, "container_close_failed")


@pytest.mark.parametrize(
    ("failing", "opened_before_it"),
    [
        pytest.param("_analytics", ["database"], id="analytics"),
        pytest.param("_error_reporter", ["analytics", "database"], id="error-reporter"),
    ],
)
def test_a_failure_while_the_kernel_is_built_closes_what_was_opened_before_it_the_newest_first(
    monkeypatch: pytest.MonkeyPatch, failing: str, opened_before_it: list[str]
) -> None:
    """No builder has run yet, but the database exists, and its pools may be open (a database given as an override, used
    already): from the database on, a failure closes what was opened, the newest first, and its own error propagates."""
    closed: list[str] = []
    note_analytics_shutdown(monkeypatch, closed)
    pools = note_database_close(monkeypatch, closed, open_pools=True)
    error = BuilderError()
    fail_to_build(monkeypatch, failing, error)
    with pytest.raises(BuilderError) as caught:
        build_container(make_settings())
    assert caught.value is error
    assert closed == [*opened_before_it, WORKER_ROLE, API_ROLE]
    assert [pool.closed for pool in pools] == [True, True]


def test_a_builder_that_fails_after_the_pools_opened_closes_them_the_newest_first_and_its_error_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The modules built before it, the last first, then the analytics, then the database, which closes its pools the
    newest first: the reverse of the order they were opened in."""
    closed = also_contribute(monkeypatch, "build_identity")
    note_analytics_shutdown(monkeypatch, closed)
    note_database_close(monkeypatch, closed)
    pools: list[Any] = []
    error = BuilderError()

    def projects_that_open_the_pools_then_fail(kernel: Any, *args: Any) -> Any:
        pools.extend(open_the_pools(kernel.database, closed))
        raise error

    monkeypatch.setattr(bootstrap, "build_projects", projects_that_open_the_pools_then_fail)
    with pytest.raises(BuilderError) as caught:
        build_container(make_settings())
    assert caught.value is error
    assert closed == ["build_identity", "analytics", "database", WORKER_ROLE, API_ROLE]
    assert [pool.closed for pool in pools] == [True, True]


def test_a_pool_or_a_closer_that_fails_while_a_failed_startup_closes_stops_none_of_the_others(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A module's closer fails, and so does the newest pool: the analytics still shut down, the other pool still closes,
    each failure is logged, the pool's with its role, and the builder's error is the one that propagates."""
    closed: list[str] = []
    add_closer(
        monkeypatch, "build_identity", raising("identity_closer", CloserError("identity could not close"), closed)
    )
    note_analytics_shutdown(monkeypatch, closed)
    pools: list[Any] = []
    error = BuilderError()

    def projects_that_open_the_pools_then_fail(kernel: Any, *args: Any) -> Any:
        pools.extend(open_the_pools(kernel.database, closed, failing=(WORKER_ROLE,)))
        raise error

    monkeypatch.setattr(bootstrap, "build_projects", projects_that_open_the_pools_then_fail)
    with caplog.at_level(logging.WARNING, logger="app.bootstrap"), pytest.raises(BuilderError) as caught:
        build_container(make_settings())
    assert caught.value is error
    assert closed == ["identity_closer", "analytics", WORKER_ROLE, API_ROLE]
    assert [pool.closed for pool in pools] == [True, True]
    assert [(record.closer, record.error_type) for record in logged(caplog, "startup_close_failed")] == [
        ("identity_closer", "CloserError"),
        ("Database.close", "PoolCloseError"),
    ]
    # The startup's cleanup raises nothing, so the pool's failure reaches no caller: its own record names it.
    assert [(record.role, record.error_type) for record in logged(caplog, "database_pool_close_failed")] == [
        (WORKER_ROLE, "PoolCloseError")
    ]
    assert "could not close" not in caplog.text


def test_the_database_closes_every_pool_the_newest_first_logs_each_failure_then_raises_the_first_noting_the_others(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """``Database.close`` keeps the rule of ``Container.close`` for its pools, and closes each once. Each pool that
    fails is logged with its role, never the error's message: a caller that logs the error and raises nothing (a failed
    startup's cleanup) still leaves a record of every pool."""
    closed: list[str] = []
    database = bootstrap._database(make_settings())
    pools = open_the_pools(database, closed, failing=(API_ROLE, WORKER_ROLE))
    with (
        caplog.at_level(logging.WARNING, logger="app.kernel.infrastructure.db"),
        pytest.raises(PoolCloseError, match=WORKER_ROLE) as caught,
    ):
        database.close()
    assert closed == [WORKER_ROLE, API_ROLE]
    assert [pool.closed for pool in pools] == [True, True]
    assert caught.value.__notes__ == [f"Closing the {API_ROLE} pool failed too (PoolCloseError)."]
    records = logged(caplog, "database_pool_close_failed")
    assert [(record.name, record.levelno, record.role, record.error_type) for record in records] == [
        ("app.kernel.infrastructure.db", logging.WARNING, WORKER_ROLE, "PoolCloseError"),
        ("app.kernel.infrastructure.db", logging.WARNING, API_ROLE, "PoolCloseError"),
    ]
    assert all("could not close" not in repr(vars(record)) for record in records)
    database.close()
    assert closed == [WORKER_ROLE, API_ROLE]


# -- What the contributions declare is registered (TEN-02) ------------------------------------------------------------

# Defined here, not in a module's domain.py: no module registers it.
UNREGISTERED = Permission("thing:do", personal=True)
# A registered permission's name with other grants: PROJECT_READ is granted to every role too, not only personally.
REDEFINED = Permission("project:read", personal=True)
REFUSAL = "a declaration names a permission no module registers: "


def router_declaring(requirement: Permission | Access, path: str = "/declaring-probe") -> APIRouter:
    router = APIRouter()

    @router.get(path, dependencies=[requires(requirement)])
    def declaring_probe() -> dict[str, str]:  # pragma: no cover - never served
        return {}

    return router


def depending_on(requirement: Permission) -> Any:
    """A dependency whose declaration sits in a dependency it depends on."""

    def checked(_: object = requires(requirement)) -> None:  # pragma: no cover - never served
        return None

    return Depends(checked)


def router_declaring_in_a_dependency(requirement: Permission) -> APIRouter:
    """A route whose declaration sits in a dependency it depends on."""
    router = APIRouter()

    @router.get("/declaring-probe", dependencies=[depending_on(requirement)])
    def declaring_probe() -> dict[str, str]:  # pragma: no cover - never served
        return {}

    return router


def router_including(router: APIRouter, *, own: Sequence[Any] = (), given: Sequence[Any] = ()) -> APIRouter:
    """A router, with ``own`` as its dependencies, that includes ``router`` under ``/included``, giving ``include_router``
    the dependencies ``given``. FastAPI runs both before each included route's own."""
    outer = APIRouter(dependencies=list(own))
    outer.include_router(router, prefix="/included", dependencies=list(given))
    return outer


def router_mounting(router: APIRouter) -> APIRouter:
    """A router that mounts an application serving ``router``, as the route manifest's discovery also reads."""
    mounted = FastAPI()
    mounted.include_router(router)
    outer = APIRouter()
    outer.mount("/mounted", mounted)
    return outer


@pytest.mark.parametrize(
    ("router", "refused"),
    [
        pytest.param(router_declaring(UNREGISTERED), "GET /api/v1/declaring-probe declares thing:do", id="made-up"),
        pytest.param(
            router_declaring(REDEFINED), "GET /api/v1/declaring-probe declares project:read", id="registered-name"
        ),
        pytest.param(
            router_declaring_in_a_dependency(UNREGISTERED),
            "GET /api/v1/declaring-probe declares thing:do",
            id="in-a-dependency",
        ),
        pytest.param(
            router_including(router_declaring(UNREGISTERED)),
            "GET /api/v1/included/declaring-probe declares thing:do",
            id="in-an-included-router",
        ),
        pytest.param(
            router_including(router_declaring(PROJECT_READ), given=[requires(UNREGISTERED)]),
            "GET /api/v1/included/declaring-probe declares thing:do",
            id="given-to-include-router",
        ),
        pytest.param(
            router_including(router_declaring(PROJECT_READ), own=[requires(UNREGISTERED)]),
            "GET /api/v1/included/declaring-probe declares thing:do",
            id="of-the-including-router",
        ),
        pytest.param(
            router_including(router_declaring(PROJECT_READ), given=[depending_on(UNREGISTERED)]),
            "GET /api/v1/included/declaring-probe declares thing:do",
            id="in-a-dependency-given-to-include-router",
        ),
        pytest.param(
            router_including(router_including(router_declaring(PROJECT_READ)), given=[requires(UNREGISTERED)]),
            "GET /api/v1/included/included/declaring-probe declares thing:do",
            id="given-to-an-outer-include",
        ),
        pytest.param(
            router_mounting(router_declaring(UNREGISTERED)),
            "GET /api/v1/mounted/declaring-probe declares thing:do",
            id="in-a-mounted-application",
        ),
    ],
)
def test_a_route_that_declares_a_permission_no_module_registers_stops_startup_and_closes_the_container(
    monkeypatch: pytest.MonkeyPatch, router: APIRouter, refused: str
) -> None:
    """Startup names the route and the permission, wherever FastAPI takes the declaration from when it serves the route
    (the route's dependencies, those they depend on, and those of the includes that added it), and closes what
    composition opened."""
    closed = also_contribute(monkeypatch, "build_projects", routers=[router])
    note_diagnostics_close(monkeypatch, closed)
    note_database_close(monkeypatch, closed)
    with pytest.raises(ValueError, match="no module registers") as caught:
        build_container(make_settings())
    assert str(caught.value).startswith(REFUSAL + refused + ". ")
    assert closed == ["build_projects", "diagnostics", "database"]


def test_the_refusal_names_each_method_of_a_route_and_only_the_permission_no_module_registers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A route may answer more than one method, and declare more than one requirement: each is read."""
    router = APIRouter()

    @router.api_route(
        "/declaring-probe", methods=["POST", "GET"], dependencies=[requires(PROJECT_READ), requires(UNREGISTERED)]
    )
    def declaring_probe() -> dict[str, str]:  # pragma: no cover - never served
        return {}

    also_contribute(monkeypatch, "build_projects", routers=[router])
    with pytest.raises(ValueError, match="no module registers") as caught:
        build_container(make_settings())
    assert str(caught.value) == (
        REFUSAL + "GET /api/v1/declaring-probe declares thing:do; POST /api/v1/declaring-probe declares thing:do. "
        "Use the Permission a module's domain.py defines, with its grants, or define it there."
    )


@pytest.mark.parametrize(
    "requirement",
    [
        PROJECT_READ,
        LLM_CHECK,  # pack:llm
        WEB_SEARCH_RUN,  # pack:websearch
        RERANK_RUN,  # pack:rerank
        SCHOLAR_RUN,  # pack:scholar
        OCR_RUN,  # pack:ocr
        NLP_RUN,  # pack:nlp
        Access.OWN_ACCOUNT,
        Access.ANY_MEMBER,
    ],
)
def test_a_route_that_declares_a_registered_permission_or_an_access_kind_starts(
    monkeypatch: pytest.MonkeyPatch, requirement: Permission | Access
) -> None:
    """Another module's permission included (the identity module's route declares the projects module's): registered
    is registered, whichever module uses it."""
    path = "/orgs/{org_id}/declaring-probe" if requirement is Access.ANY_MEMBER else "/declaring-probe"
    also_contribute(monkeypatch, "build_identity", routers=[router_declaring(requirement, path)])
    build_container(make_settings()).close()


def test_the_dependencies_of_an_include_do_not_reach_an_application_mounted_in_the_included_router(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FastAPI runs an include's dependencies before each route of the included router, but not inside an application
    mounted there: its routes declare only their own, so startup does not refuse them for the include's."""
    router = router_including(router_mounting(router_declaring(PROJECT_READ)), given=[requires(UNREGISTERED)])
    also_contribute(monkeypatch, "build_projects", routers=[router])
    build_container(make_settings()).close()


@pytest.mark.parametrize(
    "builder",
    [
        "build_diagnostics",
        "build_mcp",  # pack:mcp
        "build_assistant",  # pack:assistant
    ],
)
def test_a_route_of_a_part_built_from_the_modules_that_declares_one_stops_startup_too(
    monkeypatch: pytest.MonkeyPatch, builder: str
) -> None:
    """The routes of each part built from the modules, which is no field, are read as the modules' are."""
    closed = also_contribute(monkeypatch, builder, routers=[router_declaring(UNREGISTERED)])
    note_database_close(monkeypatch, closed)
    with pytest.raises(ValueError, match="no module registers") as caught:
        build_container(make_settings())
    assert str(caught.value).startswith(REFUSAL + "GET /api/v1/declaring-probe declares thing:do. ")
    assert closed == [builder, "database"]


# pack:mcp:start
def with_a_tool_declaring(requirement: Permission) -> Callable[[list[AgentTool]], list[AgentTool]]:
    def tools(own: list[AgentTool]) -> list[AgentTool]:
        [listing] = [tool for tool in own if tool.name == "list_projects"]
        return [*own, dataclasses.replace(listing, name="declaring_probe", requirement=requirement)]

    return tools


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("requirement", [UNREGISTERED, REDEFINED], ids=["made-up", "registered-name"])
def test_an_agent_tool_that_declares_a_permission_no_module_registers_stops_startup_and_closes_the_container(
    monkeypatch: pytest.MonkeyPatch, enabled: bool, requirement: Permission
) -> None:
    """MCP on or off: the tools are checked whether or not they are served, as the tool contract is."""
    closed = also_contribute(monkeypatch, "build_projects", agent_tools=with_a_tool_declaring(requirement))
    note_database_close(monkeypatch, closed)
    with pytest.raises(ValueError, match="no module registers") as caught:
        build_container(make_settings(mcp_enabled=enabled))
    assert str(caught.value).startswith(f"{REFUSAL}agent tool 'declaring_probe' declares {requirement.name}. ")
    assert closed == ["build_projects", "database"]


def with_a_resource(**changes: Any) -> Callable[[list[AgentResource]], list[AgentResource]]:
    def resources(own: list[AgentResource]) -> list[AgentResource]:
        [projects] = [resource for resource in own if resource.kind == "projects"]
        probe = dataclasses.replace(projects, kind="declaring-probes", name="declaring_probe", **changes)
        return [*own, probe]

    return resources


def with_a_prompt(**changes: Any) -> Callable[[list[AgentPrompt]], list[AgentPrompt]]:
    def prompts(own: list[AgentPrompt]) -> list[AgentPrompt]:
        [summarize] = [prompt for prompt in own if prompt.name == "summarize_project"]
        return [*own, dataclasses.replace(summarize, name="declaring_probe", **changes)]

    return prompts


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("requirement", [UNREGISTERED, REDEFINED], ids=["made-up", "registered-name"])
def test_an_agent_resource_or_prompt_that_declares_an_unregistered_permission_stops_startup(
    monkeypatch: pytest.MonkeyPatch, enabled: bool, requirement: Permission
) -> None:
    """MCP on or off, as for the tools."""
    closed = also_contribute(
        monkeypatch,
        "build_projects",
        agent_resources=with_a_resource(requirement=requirement),
        agent_prompts=with_a_prompt(requirement=requirement),
    )
    note_database_close(monkeypatch, closed)
    with pytest.raises(ValueError, match="no module registers") as caught:
        build_container(make_settings(mcp_enabled=enabled))
    refused = [
        f"agent resource 'declaring-probes' declares {requirement.name}",
        f"agent prompt 'declaring_probe' declares {requirement.name}",
    ]
    assert str(caught.value).startswith(f"{REFUSAL}{'; '.join(refused)}. ")
    assert closed == ["build_projects", "database"]


@pytest.mark.parametrize("enabled", [False, True])
def test_an_agent_prompt_that_breaks_a_rule_stops_startup_and_closes_the_container(
    monkeypatch: pytest.MonkeyPatch, enabled: bool
) -> None:
    closed = also_contribute(monkeypatch, "build_projects", agent_prompts=with_a_prompt(attaches=("nothing",)))
    note_database_close(monkeypatch, closed)
    with pytest.raises(ValueError, match=r"invalid agent resources and prompts: .*attaches 'nothing'"):
        build_container(make_settings(mcp_enabled=enabled))
    assert closed == ["build_projects", "database"]


# pack:mcp:end
# pack:assistant:start
def with_a_model_tool(**changes: Any) -> Callable[[list[ModelTool]], list[ModelTool]]:
    def tools(own: list[ModelTool]) -> list[ModelTool]:
        [listing] = [tool for tool in own if tool.name == "list_projects"]
        return [*own, dataclasses.replace(listing, **changes)]

    return tools


@pytest.mark.parametrize("requirement", [UNREGISTERED, REDEFINED], ids=["made-up", "registered-name"])
def test_a_model_tool_that_declares_a_permission_no_module_registers_stops_startup_and_closes_the_container(
    monkeypatch: pytest.MonkeyPatch, requirement: Permission
) -> None:
    tools = with_a_model_tool(name="declaring_probe", requirement=requirement)
    closed = also_contribute(monkeypatch, "build_projects", model_tools=tools)
    note_database_close(monkeypatch, closed)
    with pytest.raises(ValueError, match="no module registers") as caught:
        build_container(make_settings())
    assert str(caught.value).startswith(f"{REFUSAL}model tool 'declaring_probe' declares {requirement.name}. ")
    assert closed == ["build_projects", "database"]


def test_a_model_tool_that_breaks_a_rule_stops_startup_and_closes_the_container(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    closed = also_contribute(monkeypatch, "build_projects", model_tools=with_a_model_tool(opens="address"))
    note_database_close(monkeypatch, closed)
    with pytest.raises(ValueError, match=r"invalid model tools: .*the same name.*opens names"):
        build_container(make_settings())
    assert closed == ["build_projects", "database"]


# pack:assistant:end
def test_the_refusal_names_every_declaration_of_one_in_the_order_of_the_contributions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    also_contribute(monkeypatch, "build_identity", routers=[router_declaring(REDEFINED, "/first-probe")])
    also_contribute(
        monkeypatch,
        "build_projects",
        routers=[router_declaring(UNREGISTERED, "/second-probe")],
        agent_tools=with_a_tool_declaring(UNREGISTERED),  # pack:mcp
        model_tools=with_a_model_tool(name="reading_probe", requirement=UNREGISTERED),  # pack:assistant
    )
    refused = [
        "GET /api/v1/first-probe declares project:read",
        "GET /api/v1/second-probe declares thing:do",
        "agent tool 'declaring_probe' declares thing:do",  # pack:mcp
        "model tool 'reading_probe' declares thing:do",  # pack:assistant
    ]
    with pytest.raises(ValueError, match="no module registers") as caught:
        build_container(make_settings())
    advice = "Use the Permission a module's domain.py defines, with its grants, or define it there."
    assert str(caught.value) == f"{REFUSAL}{'; '.join(refused)}. {advice}"


def test_the_registered_permissions_are_the_permissions_the_modules_domains_define() -> None:
    """The modules' own, and under ``pnpm test:new-module`` the generated modules' too, since the architecture tests'
    scan of the domains finds them; nothing defined elsewhere, and no registered name with other grants."""
    from tests.architecture.test_modules import _domain_members

    registered = registered_permissions()
    assert {
        PROJECT_READ,
        PROJECT_CREATE,
        PROJECT_DELETE,
        BILLING_MANAGE,  # pack:stripe
        PRO_FEATURE_USE,  # pack:stripe
        LLM_CHECK,  # pack:llm
        # pack:files:start
        FILE_READ,
        FILE_CREATE,
        FILE_DELETE,
        # pack:files:end
        WEB_SEARCH_RUN,  # pack:websearch
        SCRAPE_RUN,  # pack:scrape
        SCHOLAR_RUN,  # pack:scholar
        # pack:rag:start
        KNOWLEDGE_READ,
        KNOWLEDGE_ADD,
        KNOWLEDGE_DELETE,
        # pack:rag:end
        RERANK_RUN,  # pack:rerank
        NLP_RUN,  # pack:nlp
        OCR_RUN,  # pack:ocr
    } <= registered
    assert registered == {value for _, value in _domain_members() if isinstance(value, Permission)}
    assert UNREGISTERED not in registered
    assert REDEFINED not in registered
