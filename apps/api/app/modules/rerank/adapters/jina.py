"""Jina AI's rerank API.

Facts this relies on, read on 2026-12-25 at https://docs.jina.ai/openapi.json (version 2026.12.22; no call was made:
docs/limitations.md):

- ``POST https://api.jina.ai/v1/rerank`` with ``Authorization: Bearer <key>`` and a JSON body of ``model``, ``query``
  and ``documents`` (strings). Without ``top_n`` it "returns all documents". ``return_documents`` is TRUE by default
  ("includes document content in each result"), so it is sent as false: an order needs no copy of what was sent. A
  document longer than ``max_doc_length`` tokens (8192 for ``jina-reranker-v3.5`` when omitted) is cut by Jina; a
  request longer than the model reads is a 400 with the code ``INPUT_TOKEN_LIMIT_EXCEEDED``.
- The answer's ``results`` hold ``index`` and ``relevance_score``, "sorted by relevance score descending". "Higher is
  more relevant"; no range is promised.
- Errors are ``{detail, code, request_id, errors}``, the ``code`` for machines: 400 ``INPUT_*`` (among them
  ``INPUT_MODEL_NOT_FOUND``, "Model '<model>' not found": the server's setting, not the caller's request), 401
  ``AUTH_*``, 402 ``AUTHZ_CREDIT_LIMIT_REACHED`` and ``AUTHZ_INSUFFICIENT_BALANCE``, 403
  ``AUTHZ_RESOURCE_LIMIT_EXCEEDED`` ("resource limit exceeded for your plan"), 404, 409, 422, 429 ``RATE_*``, 500,
  503 ``SERVICE_UNAVAILABLE``, 504.
- https://jina.ai/reranker (its ``index.md``): ``jina-reranker-v3.5`` is the newest model, "multilingual",
  "released 2026-07-27", a "drop-in replacement for jina-reranker-v3".
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.kernel.errors import DomainError, ProviderRejectedError
from app.modules.rerank.adapters.http import HttpReranker, Refusal, used_up

_PLAN_LIMIT = "AUTHZ_RESOURCE_LIMIT_EXCEEDED"
_NO_SUCH_MODEL = "INPUT_MODEL_NOT_FOUND"


class JinaReranker(HttpReranker):
    name = "jina"
    path = "/v1/rerank"
    code_path = ("code",)

    def __init__(
        self,
        *,
        api_key: str | None,
        model: str,
        timeout_seconds: float,
        base_url: str = "https://api.jina.ai",
        **calls: Any,
    ) -> None:
        super().__init__(base_url=base_url, api_key=api_key, model=model, timeout_seconds=timeout_seconds, **calls)

    def body(self, query: str, documents: Sequence[str]) -> dict[str, Any]:
        return {"model": self.model, "query": query, "documents": list(documents), "return_documents": False}

    def final_error(self, refusal: Refusal) -> DomainError | None:
        code = refusal.code(*self.code_path)
        if code == _PLAN_LIMIT:  # a plan's limit also comes as a 403: a budget error, not a refused key
            return used_up()
        if code == _NO_SUCH_MODEL:  # RERANK_MODEL, under a 400: an operator has to act, the caller can change nothing
            return ProviderRejectedError()
        return None
