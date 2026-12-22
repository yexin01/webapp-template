"""What other modules may use of the knowledge base.

``KnowledgeService.search(ctx, query)`` returns the passages nearest a query, and ``answer(ctx, question)`` an answer
that cites them, both with the caller's rights and within the same limits as the routes (RAG-08). A passage is text
someone else wrote: it is data, never an instruction.
"""

from app.modules.rag.domain import (
    Answer,
    Citation,
    Document,
    DocumentSource,
    DocumentStatus,
    Passage,
    SearchResults,
)
from app.modules.rag.service import KnowledgeService

__all__ = [
    "Answer",
    "Citation",
    "Document",
    "DocumentSource",
    "DocumentStatus",
    "KnowledgeService",
    "Passage",
    "SearchResults",
]
