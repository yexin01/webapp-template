"""What the knowledge base offers to the assistant: a search of it (RAG-08).

The passages are others' text (``untrusted``). The result and every error are free of the query, which the model wrote
and may have filled with what a page told it to."""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel, Field

from app.kernel.http.schemas import StrictInput
from app.kernel.model_tools import ModelTool
from app.kernel.tenancy import TenantContext
from app.modules.rag.domain import KNOWLEDGE_READ, Passage
from app.modules.rag.service import KnowledgeService

# The most a result takes as JSON: the assistant cuts a tool's result at 20,000 characters and marks it as data, and a
# result cut in the middle loses its end.
MAX_RESULT_CHARACTERS = 18_000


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


def _fitting(passages: Sequence[Passage], waiting: int) -> FoundPassages:
    """The first passages whose JSON, with all around them, stays within ``MAX_RESULT_CHARACTERS``. One passage of a
    search always does."""
    result = FoundPassages(passages=[], documents_waiting_for_reindex=waiting)
    size = len(result.model_dump_json())
    for passage in passages:
        entry = FoundPassage(title=passage.title, label=passage.label, text=passage.text)
        size += len(entry.model_dump_json()) + 1  # and the comma before it
        if size > MAX_RESULT_CHARACTERS:
            break
        result.passages.append(entry)
    return result


def _titles(found: FoundPassages) -> list[str]:
    """The documents of the passages given, best first: the assistant shows them with the answer."""
    return [passage.title for passage in found.passages]


def build_model_tools(knowledge: KnowledgeService) -> list[ModelTool]:
    def search_knowledge(ctx: TenantContext, args: SearchKnowledge) -> FoundPassages:
        found = knowledge.search(ctx, args.query, args.limit)
        return _fitting(found.passages, found.waiting_for_reindex)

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
            documents=_titles,
        )
    ]
