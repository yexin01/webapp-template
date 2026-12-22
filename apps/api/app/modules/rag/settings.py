"""The knowledge base's configuration (RAG-04, RAG-07, RAG-08). It has no mode of its own: it works when an embedding
model is configured (the llm module's settings), and says what to set when none is."""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.kernel.infrastructure.reservations import Reservation


class RagSettings(BaseModel):
    rag_searches_per_user_per_minute: int = Field(default=20, ge=1, le=600)
    rag_max_documents_per_owner: int = Field(default=1_000, ge=1, le=100_000)
    # A passage goes to the model when it is at least this near the question (the inner product of the vectors, 1 for
    # the same direction) or holds its words. What "near" means depends on the embedding model.
    rag_answer_min_similarity: float = Field(default=0.2, ge=-1.0, le=1.0)
    # Searches and answers in flight at once per API instance, each on threads of their own.
    rag_max_concurrent_searches: int = Field(default=8, ge=1, le=64)
    rag_max_concurrent_answers: int = Field(default=4, ge=1, le=64)
    rag_max_concurrent_pages: int = Field(default=4, ge=1, le=16)  # pack:scrape


def rag_reservations(s: RagSettings) -> list[Reservation]:
    """The request threads the knowledge base's slow calls may hold: none, as the reasons say."""
    return [
        Reservation(
            "RAG_MAX_CONCURRENT_SEARCHES",
            0,
            "searches wait for the embedding model on threads of their own, at most this many at once",
        ),
        Reservation(
            "RAG_MAX_CONCURRENT_ANSWERS",
            0,
            "answers wait for the models on threads of their own, at most this many at once",
        ),
        # pack:scrape:start
        Reservation(
            "RAG_MAX_CONCURRENT_PAGES",
            0,
            "a page added is read on a thread of its own, at most this many at once",
        ),
        # pack:scrape:end
    ]
