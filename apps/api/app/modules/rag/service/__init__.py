"""The knowledge base's use cases: what a user does with it (``knowledge``), ingestion (``ingestion``), and the
notices of how a document ended (``notices``)."""

from app.modules.rag.service.ingestion import BATCHES_PER_STEP, EMBED_BATCH, FEATURE, Ingestion
from app.modules.rag.service.knowledge import KnowledgeLimits, KnowledgeService
from app.modules.rag.service.notices import DocumentNotices

__all__ = [
    "BATCHES_PER_STEP",
    "EMBED_BATCH",
    "FEATURE",
    "DocumentNotices",
    "Ingestion",
    "KnowledgeLimits",
    "KnowledgeService",
]
