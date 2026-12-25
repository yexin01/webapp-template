"""Voyage AI's rerank API.

Facts this relies on, read on 2026-12-25 (no call was made: docs/limitations.md):

- https://docs.voyageai.com/reference/reranker-api: ``POST https://api.voyageai.com/v1/rerank`` with ``Authorization:
  Bearer <key>`` and a JSON body of ``query``, ``documents`` (a list of strings, at most 1,000) and ``model``. The
  number of results is ``top_k``, not ``top_n``: "if not specified, the reranking results of all documents will be
  returned". ``return_documents`` is false by default. With ``truncation`` (true by default) "the query and documents
  will be truncated to fit within the context length limit"; with false "an error will be raised". The answer's
  ``data`` holds ``index`` and ``relevance_score``, "sorted by the descending order of relevance scores". No range of
  a score is promised.
- https://docs.voyageai.com/docs/error-codes: 400 is an invalid request (too many tokens among them), 401 the key,
  403 a forbidden address of the caller, 429 a rate limit, 500 and 502 to 504 the service. Errors carry a ``detail``
  and no code. No status is documented for an account that cannot be billed: a 402, should one come, is read as a
  used-up plan.
- https://docs.voyageai.com/docs/reranker: ``rerank-3`` is the "recommendation for most applications" (multilingual,
  32,000 tokens), ``rerank-3-lite`` the faster one. The reference's own example still names ``rerank-2.5``.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.modules.rerank.adapters.http import HttpReranker


class VoyageReranker(HttpReranker):
    name = "voyage"
    path = "/v1/rerank"
    list_names = ("data",)

    def __init__(
        self,
        *,
        api_key: str | None,
        model: str,
        timeout_seconds: float,
        base_url: str = "https://api.voyageai.com",
        **calls: Any,
    ) -> None:
        super().__init__(base_url=base_url, api_key=api_key, model=model, timeout_seconds=timeout_seconds, **calls)

    def body(self, query: str, documents: Sequence[str]) -> dict[str, Any]:
        return {
            "model": self.model,
            "query": query,
            "documents": list(documents),
            "return_documents": False,
            # Said although it is the default: a text longer than the model reads is cut, not refused.
            "truncation": True,
        }
