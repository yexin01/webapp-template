"""Cohere's rerank API.

Facts this relies on, read on 2026-12-25 (no call was made: docs/limitations.md):

- https://docs.cohere.com/v2/reference/rerank: ``POST https://api.cohere.com/v2/rerank`` with ``Authorization: Bearer
  <key>`` and a JSON body of ``model``, ``query`` and ``documents`` (a list of strings). Without ``top_n``, "all the
  rerank results will be returned". A document longer than ``max_tokens_per_doc`` (4096 by default) is "automatically
  truncated", so a long document is cut by Cohere and not refused. The answer's ``results`` hold ``index`` and
  ``relevance_score``, which is "normalized to be in the range [0, 1]". Errors carry a ``message`` and no code; the
  page lists 400, 401, 403, 404 (the model, for one), 422, 429, 498 ("a request or response contains a deny-listed
  token"), 499, 500, 501, 503 and 504.
- https://docs.cohere.com/reference/errors: 402 means the account has reached the limit of what it may be charged;
  429 is sent "when the rate limit has been exceeded".
- https://docs.cohere.com/docs/rate-limits: a trial key has 10 rerank calls a minute and 1,000 calls a month. How the
  used-up month answers is not said: under a 429 it is read as a rate limit here.
- https://docs.cohere.com/docs/rerank: ``rerank-v5.0-pro`` is "our highest-quality reranker", multilingual, with a
  "calibrated score between 0 and 1"; ``rerank-v5.0-fast`` is the lighter one.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.kernel.errors import DomainError, InvalidRequestError
from app.modules.rerank.adapters.http import REFUSED, HttpReranker, Refusal

_DENY_LISTED = 498


class CohereReranker(HttpReranker):
    name = "cohere"
    path = "/v2/rerank"

    def __init__(
        self,
        *,
        api_key: str | None,
        model: str,
        timeout_seconds: float,
        base_url: str = "https://api.cohere.com",
        **calls: Any,
    ) -> None:
        super().__init__(base_url=base_url, api_key=api_key, model=model, timeout_seconds=timeout_seconds, **calls)

    def body(self, query: str, documents: Sequence[str]) -> dict[str, Any]:
        return {"model": self.model, "query": query, "documents": list(documents)}

    def final_error(self, refusal: Refusal) -> DomainError | None:
        # A word in the request that Cohere refuses: the caller's to change, not an outage.
        return InvalidRequestError(REFUSED) if refusal.status == _DENY_LISTED else None
