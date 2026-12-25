"""Exa's search API.

Facts this relies on, read on 2026-12-22 at https://exa.ai/docs/reference/search and
https://exa.ai/docs/reference/error-codes: ``POST https://api.exa.ai/search`` with ``x-api-key: <key>`` and a JSON
body; ``numResults`` 1 to 100; ``type: "auto"``; ``includeDomains`` and ``excludeDomains``; ``startPublishedDate``
(an ISO 8601 date and time) keeps pages published after it; ``contents.highlights`` returns passages about the query,
here the snippet. Results are ``results[]`` with ``title``, ``url``, ``publishedDate`` and ``highlights``. An error is
``{"error": ..., "tag": ...}``: 401 ``INVALID_API_KEY``; 402 for credits or a budget used up (``NO_MORE_CREDITS``,
``API_KEY_BUDGET_EXCEEDED``, ``TEAM_BUDGET_EXCEEDED``), or ``X402_PAYMENT_REQUIRED`` when no key was accepted; 403
for a blocked key or team, and for a query its content filter refuses; 429 rate limit; 503 overloaded. Read again on
2026-12-25: a 400 is also ``NUM_RESULTS_EXCEEDED`` (the plan allows fewer results) or
``FEATURE_UNAVAILABLE_IN_REGION``, which the operator has to fix, whatever the query.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from app.kernel.errors import DomainError, InvalidRequestError, ProviderRejectedError
from app.modules.websearch.adapters.http import REFUSED_QUERY, HttpSearchEngine, Refusal, used_up
from app.modules.websearch.domain import MAX_SNIPPET_LENGTH, Freshness, SearchResult, WebSearch

_AGE = {Freshness.DAY: 1, Freshness.WEEK: 7, Freshness.MONTH: 31, Freshness.YEAR: 365}
_REFUSED_QUERIES = frozenset({"PROHIBITED_CONTENT", "CONTENT_FILTER_ERROR"})
# What a 400 names that no other query would change.
_PLAN_OR_REGION = frozenset({"NUM_RESULTS_EXCEEDED", "FEATURE_UNAVAILABLE_IN_REGION"})


class ExaSearch(HttpSearchEngine):
    name = "exa"
    code_path = ("tag",)

    def __init__(
        self,
        *,
        api_key: str,
        timeout_seconds: float,
        base_url: str = "https://api.exa.ai",
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        **calls: Any,
    ) -> None:
        super().__init__(base_url=base_url, headers={"x-api-key": api_key}, timeout_seconds=timeout_seconds, **calls)
        self._now = now

    def final_error(self, refusal: Refusal) -> DomainError | None:
        tag = refusal.code(*self.code_path)
        if refusal.status == 402:
            return ProviderRejectedError() if tag == "X402_PAYMENT_REQUIRED" else used_up()
        if refusal.status == 403 and tag in _REFUSED_QUERIES:
            return InvalidRequestError(REFUSED_QUERY)
        return ProviderRejectedError() if tag in _PLAN_OR_REGION else None

    def search(self, search: WebSearch) -> tuple[SearchResult, ...]:
        body: dict[str, Any] = {
            "query": search.query,
            "numResults": search.count,
            "type": "auto",
            "contents": {"highlights": {"maxCharacters": MAX_SNIPPET_LENGTH}},
        }
        if search.freshness:
            since = self._now() - timedelta(days=_AGE[search.freshness])
            body["startPublishedDate"] = since.strftime("%Y-%m-%dT%H:%M:%S.000Z")
        if search.include_domains:
            body["includeDomains"] = list(search.include_domains)
        if search.exclude_domains:
            body["excludeDomains"] = list(search.exclude_domains)
        answer = self._fetch("/search", body)
        return self._results(answer.get("results"), snippet=_passages, published="publishedDate")


def _passages(item: dict[str, Any]) -> object:
    highlights = item.get("highlights")
    if isinstance(highlights, list):
        return " ".join(part for part in highlights if isinstance(part, str))
    return item.get("text")
