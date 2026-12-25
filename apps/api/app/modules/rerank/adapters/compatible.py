"""A reranker of one's own, at RERANK_BASE_URL: a server that takes the request Jina's and Cohere's APIs take.

Facts this relies on, read on 2026-12-25 (no server was called: docs/limitations.md):

- **Infinity**, version 0.0.78
  (https://raw.githubusercontent.com/michaelfeil/infinity/main/docs/assets/openapi.json, and
  https://michaelfeil.eu/infinity/latest/cli_v2/ for its options): ``POST /rerank``, "aligned with Cohere API", takes
  ``query``, ``documents`` (1 to 2,048 strings), ``return_documents`` (false by default), ``top_n`` and an optional
  ``model``; answers ``{"results": [{"relevance_score", "index", "document"}], ...}``. ``--url-prefix`` puts every
  route under a prefix, and ``--api-key`` is the "api_key used for authentication headers".
- **vLLM**, v0.35 (https://docs.vllm.ai/en/latest/models/pooling_models/scoring/ and, for its server's routes,
  https://docs.vllm.ai/en/latest/serving/online_serving/): ``/rerank``, ``/v1/rerank`` and ``/v2/rerank``,
  "compatible with both Jina AI's rerank API interface and Cohere's", take ``query``, ``documents``, an optional
  ``model``, ``top_n`` (all documents without it) and ``return_documents`` (TRUE by default); answer
  ``{"results": [{"index", "document": {"text"}, "relevance_score"}], ...}``. An input longer than the model reads is
  refused ("shorten or split").
- **Text Embeddings Inference**, 1.10.1 (https://huggingface.github.io/text-embeddings-inference/openapi.json) is NOT
  covered: its ``POST /rerank`` names the documents ``texts``, so it does not take this request. Its answer, a bare
  list of ``{"index", "score"}``, is read here, so an adapter for it only words the request
  (docs/features/rerank.md, "Extend it").

What is sent is what the first two share: ``{"query", "documents", "return_documents": false}``, with ``model`` when
RERANK_MODEL names one, to ``<RERANK_BASE_URL>/rerank``. What is read is every shape these servers and the hosted
providers document: the list under ``results`` or ``data`` or alone, a score named ``relevance_score`` or ``score``.
It is checked like any provider's (RRK-04).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.modules.rerank.adapters.http import HttpReranker


class CompatibleReranker(HttpReranker):
    name = "compatible"
    path = "/rerank"
    list_names = ("results", "data")
    score_names = ("relevance_score", "score")
    bare_list = True

    def __init__(
        self, *, base_url: str, api_key: str | None = None, model: str = "", timeout_seconds: float, **calls: Any
    ) -> None:
        super().__init__(base_url=base_url, api_key=api_key, model=model, timeout_seconds=timeout_seconds, **calls)

    def body(self, query: str, documents: Sequence[str]) -> dict[str, Any]:
        body: dict[str, Any] = {"query": query, "documents": list(documents), "return_documents": False}
        if self.model:  # without one the server uses the model it serves
            body["model"] = self.model
        return body
