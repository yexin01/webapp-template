"""Application settings: the kernel's core settings plus each module's settings,
validated together (ENV-02 to ENV-05).

To add a module's settings, inherit its settings class here and add its
``*_problems`` function to ``_validate``. Give every setting a tagged line in
``.env.example``: tests/unit/test_env_example.py names what is missing. A module
whose calls hold request threads until a provider answers declares them in a
``<module>_reservations`` function in its ``settings.py`` and adds it to
``request_thread_reservations``: tests/architecture/test_settings.py fails a
``*_reservations`` function that nothing calls, and a ``*_max_concurrent_*``
setting that no reservation names.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Self

from pydantic import AliasChoices, ValidationError, model_validator

from app.kernel.infrastructure.config import ConfigError, CoreSettings, core_problems
from app.kernel.infrastructure.db import REQUEST_THREADS
from app.kernel.infrastructure.posthog import PostHogSettings, posthog_problems  # pack:posthog
from app.kernel.infrastructure.reservations import Reservation
from app.kernel.infrastructure.sentry import SentrySettings, sentry_problems  # pack:sentry
from app.modules.api_keys.settings import ApiKeysSettings, api_keys_problems  # pack:api-keys
from app.modules.app_search.settings import AppSearchSettings  # pack:app-search
from app.modules.assistant.settings import AssistantSettings, assistant_reservations  # pack:assistant
from app.modules.billing.settings import BillingSettings, billing_problems, billing_reservations  # pack:stripe
from app.modules.connectors.settings import (  # pack:connectors
    ConnectorsSettings,  # pack:connectors
    connectors_problems,  # pack:connectors
    connectors_reservations,  # pack:connectors
)  # pack:connectors
from app.modules.diagnostics.settings import DiagnosticsSettings
from app.modules.email.settings import EmailSettings, email_problems, email_reservations  # pack:resend
from app.modules.files.settings import FilesSettings, files_problems, files_reservations  # pack:files
from app.modules.identity.settings import CLERK_KEY_SET_THREADS as CLERK_KEY_SET_THREADS  # re-exported
from app.modules.identity.settings import IdentitySettings, authorized_parties, identity_problems, identity_reservations
from app.modules.import_export.settings import ImportExportSettings, import_export_reservations  # pack:import-export
from app.modules.llm.settings import LLMSettings, llm_problems, llm_reservations  # pack:llm
from app.modules.mcp.settings import McpSettings, mcp_problems  # pack:mcp
from app.modules.nlp.settings import NlpSettings, nlp_reservations  # pack:nlp
from app.modules.ocr.settings import OcrSettings, ocr_problems, ocr_reservations  # pack:ocr
from app.modules.outgoing_webhooks.settings import (  # pack:outgoing-webhooks
    OutgoingWebhooksSettings,  # pack:outgoing-webhooks
    outgoing_webhooks_problems,  # pack:outgoing-webhooks
)  # pack:outgoing-webhooks
from app.modules.rag.settings import RagSettings, rag_reservations  # pack:rag
from app.modules.rerank.settings import RerankSettings, rerank_problems, rerank_reservations  # pack:rerank
from app.modules.scholar.settings import (  # pack:scholar
    ScholarSettings,  # pack:scholar
    scholar_problems,  # pack:scholar
    scholar_reservations,  # pack:scholar
)  # pack:scholar
from app.modules.scrape.settings import ScrapeSettings, scrape_problems, scrape_reservations  # pack:scrape
from app.modules.websearch.settings import (  # pack:websearch
    WebSearchSettings,  # pack:websearch
    websearch_problems,  # pack:websearch
    websearch_reservations,  # pack:websearch
)  # pack:websearch

# The fewest request threads that must stay free for threads waiting for a database connection.
MIN_WAITER_PLACES = 8


class Settings(
    CoreSettings,
    PostHogSettings,  # pack:posthog
    SentrySettings,  # pack:sentry
    IdentitySettings,
    BillingSettings,  # pack:stripe
    EmailSettings,  # pack:resend
    FilesSettings,  # pack:files
    LLMSettings,  # pack:llm
    RagSettings,  # pack:rag
    NlpSettings,  # pack:nlp
    WebSearchSettings,  # pack:websearch
    ScrapeSettings,  # pack:scrape
    ScholarSettings,  # pack:scholar
    AssistantSettings,  # pack:assistant
    ConnectorsSettings,  # pack:connectors
    DiagnosticsSettings,
    McpSettings,  # pack:mcp
    OutgoingWebhooksSettings,  # pack:outgoing-webhooks
    RerankSettings,  # pack:rerank
    OcrSettings,  # pack:ocr
    AppSearchSettings,  # pack:app-search
    ImportExportSettings,  # pack:import-export
    ApiKeysSettings,  # pack:api-keys
):
    @model_validator(mode="after")
    def _validate(self) -> Self:
        self.clerk_authorized_parties = authorized_parties(self, self)
        problems = [
            *core_problems(self),
            *posthog_problems(self, self),  # pack:posthog
            *sentry_problems(self, self),  # pack:sentry
            *identity_problems(self, self),
            *billing_problems(self, self),  # pack:stripe
            *email_problems(self, self),  # pack:resend
            *files_problems(self, self),  # pack:files
            *llm_problems(self, self),  # pack:llm
            *websearch_problems(self, self),  # pack:websearch
            *scrape_problems(self, self),  # pack:scrape
            *scholar_problems(self, self),  # pack:scholar
            *connectors_problems(self, self),  # pack:connectors
            *mcp_problems(self, self, clerk_issuer=self.clerk_issuer, clerk_audience=self.clerk_audience),  # pack:mcp
            *outgoing_webhooks_problems(self, self),  # pack:outgoing-webhooks
            *rerank_problems(self, self),  # pack:rerank
            # pack:api-keys:start
            *api_keys_problems(self, self, clerk_webhook_signing_secret=self.clerk_webhook_signing_secret),
            # pack:api-keys:end
            *ocr_problems(self, self),  # pack:ocr
            *thread_budget_problems(self),
        ]
        if problems:
            raise ValueError("; ".join(problems))
        return self


def request_thread_reservations(s: Settings) -> list[Reservation]:
    """What the modules declare: the request threads their bounded external work may hold at once.

    Add each module's ``<module>_reservations`` call here. The startup refusal names their settings in
    this order (``thread_budget_message``), the order in which docs/operations.md lists them.
    """
    return [
        *llm_reservations(s),  # pack:llm
        *billing_reservations(s, s),  # pack:stripe
        *identity_reservations(s),
        *email_reservations(s),  # pack:resend
        *files_reservations(s),  # pack:files
        *rag_reservations(s),  # pack:rag
        *nlp_reservations(s),  # pack:nlp
        *websearch_reservations(s),  # pack:websearch
        *scrape_reservations(s),  # pack:scrape
        *scholar_reservations(s),  # pack:scholar
        *assistant_reservations(s),  # pack:assistant
        *rerank_reservations(s),  # pack:rerank
        *ocr_reservations(s),  # pack:ocr
        *import_export_reservations(s),  # pack:import-export
        *connectors_reservations(s),  # pack:connectors
    ]


def reserved_request_threads(s: Settings) -> int:
    """The request threads that bounded external work may hold at once, each until its provider answers.

    The sum of ``request_thread_reservations``: a module declares its
    reservations with ``<module>_reservations`` in its ``settings.py``, and
    this module calls it. tests/architecture/test_settings.py fails a
    ``*_reservations`` function that nothing calls, and a
    ``*_max_concurrent_*`` setting that no reservation names. The database
    keeps these threads out of its connection-waiter budget.

    Work that no concurrency limit caps is not counted (see ``Database``):
    operator diagnostics and key-set lookups while no usable key set is
    cached. Cron job runs are not counted either, but each job runs at most
    once at a time. Nor is a bound whose work holds no counted thread: its
    reservation declares 0 threads, and says why.
    """
    return sum(r.threads for r in request_thread_reservations(s))


def thread_budget_problems(s: Settings) -> list[str]:
    """Admitted scoped requests and bounded external work must leave threads for connection waiters."""
    left = REQUEST_THREADS - s.database_pool_max_size - reserved_request_threads(s)
    if left >= MIN_WAITER_PLACES:
        return []
    return [thread_budget_message(request_thread_reservations(s), left)]


def thread_budget_message(reservations: Sequence[Reservation], left: int) -> str:
    """The refusal when only ``left`` request threads remain for connection waiters.

    It names the settings that hold threads, each once: the database's own first, then the others in the
    order declared (one that holds none is not named: lowering it would free none). For a reservation that
    no setting sizes, it says how many threads are kept, and why.
    """
    held = [r for r in reservations if r.threads > 0]
    named = dict.fromkeys(["DATABASE_POOL_MAX_SIZE", *(r.setting for r in held if r.setting is not None)])
    names = sorted(named, key=lambda name: not name.startswith("DATABASE_"))  # stable: the order declared otherwise
    kept = [f"the {r.threads} threads kept for {r.reason}" for r in held if r.setting is None]
    listed = f"{', '.join(names[:-1])} and {names[-1]}" if len(names) > 1 else names[0]
    with_kept = f", with {' and '.join(kept)}," if kept else " together"
    return (
        f"{listed}{with_kept} leave {max(left, 0)} of the {REQUEST_THREADS} request threads for threads "
        f"waiting for a database connection, fewer than {MIN_WAITER_PLACES}: "
        f"lower them by {MIN_WAITER_PLACES - left} in total"
    )


def _setting_names() -> set[str]:
    """The keywords ``Settings`` binds: each field's name and the names of its aliases."""
    names = set(Settings.model_fields)
    for field in Settings.model_fields.values():
        alias = field.validation_alias
        choices = alias.choices if isinstance(alias, AliasChoices) else [alias]
        names.update(choice for choice in choices if isinstance(choice, str))
    return names


def load_settings(**overrides: object) -> Settings:
    """Load settings, converting validation errors into name-only messages.

    A keyword that names no setting is refused: the model ignores unknown keywords, so a
    misspelled one would leave its setting at the default.
    """
    if unknown := sorted(k for k in overrides if not k.startswith("_") and k not in _setting_names()):
        raise TypeError(f"load_settings() got unknown settings: {', '.join(unknown)}")
    try:
        return Settings(**overrides)  # type: ignore[arg-type]
    except ValidationError as exc:
        details: list[str] = []
        for err in exc.errors(include_input=False, include_url=False):
            loc = ".".join(str(part) for part in err["loc"]).upper()
            msg = str(err["msg"]).removeprefix("Value error, ")
            details.append(f"{loc}: {msg}" if loc else msg)
        raise ConfigError("Invalid configuration: " + " | ".join(details)) from None
