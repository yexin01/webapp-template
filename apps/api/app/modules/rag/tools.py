"""What the knowledge base offers to the assistant: a search of it (RAG-08).

The passages are others' text (``untrusted``). The result and every error are free of the query, which the model wrote
and may have filled with what a page told it to."""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.kernel.http.schemas import StrictInput
from app.kernel.model_tools import ModelTool
from app.kernel.tenancy import TenantContext
from app.modules.rag.domain import KNOWLEDGE_READ, within
from app.modules.rag.service import KnowledgeService


class SearchKnowledge(StrictInput):
    query: str = Field(min_length=1, max_length=400, description="Words or a question to look for.")
    limit: int = Field(default=5, ge=1, le=10, description="How many passages to return, best first.")


class FoundPassage(BaseModel):
    title: str
    label: str
    text: str


class FoundPassages(BaseModel):
    passages: list[FoundPassage]
    documents_waiting_for_reindex: int  # not searched until the next reindex


def build_model_tools(knowledge: KnowledgeService) -> list[ModelTool]:
    def search_knowledge(ctx: TenantContext, args: SearchKnowledge) -> FoundPassages:
        found = knowledge.search(ctx, args.query, args.limit)
        # Bounded, as what an answer is made from is: ten passages of three chunks each can be long.
        return FoundPassages(
            passages=[FoundPassage(title=p.title, label=p.label, text=p.text) for p in within(found.passages)],
            documents_waiting_for_reindex=found.waiting_for_reindex,
        )

    return [
        ModelTool(
            name="search_knowledge",
            label="Search the knowledge base",
            description="Passages from the documents added to the current workspace's knowledge base that are nearest "
            "a question or words, with each document's title and the place in it. Cite them by title when you use "
            "them.",
            input=SearchKnowledge,
            requirement=KNOWLEDGE_READ,
            run=search_knowledge,
            untrusted=True,  # whoever wrote a document wrote what it says
        )
    ]
