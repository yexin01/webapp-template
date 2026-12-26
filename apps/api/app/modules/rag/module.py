"""Wiring for the knowledge base. It has no provider and no mode of its own: it works when the llm module has an
embedding model, and answers when it has a language model."""

from __future__ import annotations

from dataclasses import dataclass

from app.kernel.http.auth import AuthDeps
from app.kernel.http.own_threads import OwnThreads
from app.kernel.infrastructure.config import CoreSettings
from app.kernel.jobs import Job
from app.kernel.public_events import PublicEvent  # pack:outgoing-webhooks
from app.kernel.wiring import Contribution, Kernel, Subscription
from app.modules.files.api import FileFailed, FileReady, FileService
from app.modules.llm.api import EmbeddingService, LanguageModelService
from app.modules.rag.adapters.repository import PgKnowledgeRepository
from app.modules.rag.domain import (
    DOCUMENT_FAILED_NOTICE,
    DOCUMENT_READY_NOTICE,
    DocumentAdded,
    DocumentFailed,
    DocumentReady,
    PassagesStored,
)
from app.modules.rag.routes import (
    build_model_router,
    build_page_router,  # pack:scrape
    build_resources,  # pack:mcp
    build_router,
)
from app.modules.rag.service import DocumentNotices, Ingestion, KnowledgeLimits, KnowledgeService
from app.modules.rag.settings import RagSettings
from app.modules.rag.tools import build_model_tools  # pack:assistant
from app.modules.rerank.api import RerankService  # pack:rerank
from app.modules.scrape.api import ScrapeService  # pack:scrape


@dataclass
class RagModule:
    service: KnowledgeService
    contribution: Contribution


def build_rag(
    kernel: Kernel,
    auth: AuthDeps,
    settings: RagSettings,
    core: CoreSettings,
    *,
    files: FileService,
    embeddings: EmbeddingService,
    model: LanguageModelService,
    scrape: ScrapeService | None = None,  # pack:scrape
    rerank: RerankService | None = None,  # pack:rerank
) -> RagModule:
    tx = kernel.transactions(PgKnowledgeRepository)
    service = KnowledgeService(
        tx,
        files,
        embeddings,
        model,
        kernel.rate_limiter,
        KnowledgeLimits(
            searches_per_user_per_minute=settings.rag_searches_per_user_per_minute,
            max_documents_per_owner=settings.rag_max_documents_per_owner,
            answer_min_similarity=settings.rag_answer_min_similarity,
        ),
        kernel.clock,
        scrape=scrape,  # pack:scrape
        rerank=rerank,  # pack:rerank
    )
    ingestion = Ingestion(tx, files, embeddings, clock=kernel.clock, outbox_max_attempts=core.outbox_max_attempts)
    notices = DocumentNotices(tx, kernel.notifier)
    write_limit = kernel.limit_writes(auth)
    routers = [
        build_router(service, auth, kernel.request_transaction, write_limit, kernel.idempotent_creates),
        build_model_router(
            service,
            auth,
            OwnThreads(settings.rag_max_concurrent_searches),
            OwnThreads(settings.rag_max_concurrent_answers),
        ),
    ]
    # pack:scrape:start
    routers.append(build_page_router(service, auth, OwnThreads(settings.rag_max_concurrent_pages)))
    # pack:scrape:end
    contribution = Contribution(
        routers=routers,
        jobs=[
            Job(
                "reindex-knowledge",
                "Embed again for another embedding model, and fail documents that have stalled",
                "50 3 * * *",
                ingestion.reindex,
            )
        ],
        subscriptions=[
            # Cutting a document takes seconds and embedding it waits for the provider: both run on the places slow
            # events have, and hold up no other module's (ARCH-15).
            Subscription(DocumentAdded, "rag.cut", ingestion.cut, slow=True),
            Subscription(PassagesStored, "rag.embed", ingestion.embed, slow=True),
            Subscription(FileReady, "rag.file_ready", ingestion.file_ready),
            Subscription(FileFailed, "rag.file_failed", ingestion.file_failed),
            Subscription(DocumentReady, "rag.tell_ready", notices.tell_ready),
            Subscription(DocumentFailed, "rag.tell_failed", notices.tell_failed),
        ],
        notice_kinds=[DOCUMENT_READY_NOTICE, DOCUMENT_FAILED_NOTICE],
        agent_resources=build_resources(service),  # pack:mcp
        model_tools=build_model_tools(service) if service.available else [],  # pack:assistant
        # pack:outgoing-webhooks:start
        public_events=[
            PublicEvent(
                "knowledge.document_ready",
                "A document of the knowledge base can be searched.",
                DocumentReady,
                data=("document_id",),
            ),
            PublicEvent(
                "knowledge.document_failed",
                "A document could not be added to the knowledge base.",
                DocumentFailed,
                data=("document_id", "code"),
            ),
        ],
        # pack:outgoing-webhooks:end
        search_sources=[service.search_source()],  # pack:app-search
        first_steps=[service.first_step()] if service.available else [],  # pack:first-steps
    )
    return RagModule(service, contribution)
