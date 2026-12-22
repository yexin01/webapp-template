"""Tavily's search API.

Facts this relies on, read on 2026-12-22 at https://docs.tavily.com/documentation/api-reference/endpoint/search:
``POST https://api.tavily.com/search`` with ``Authorization: Bearer <key>`` and a JSON body; ``max_results`` 0 to 20;
``search_depth: "basic"`` costs one credit; ``time_range`` takes ``day``, ``week``, ``month`` or ``year``, and keeps
pages that have no date unless ``filter_by_published_date`` is true (as
https://docs.tavily.com/documentation/api-reference/openapi.json says);
``include_published_date`` (beta) adds ``published_date`` such as "Tue, 11 Mar 2025 17:00:00 GMT", which may be
null; ``include_domains`` and ``exclude_domains`` restrict the search. 429 is a rate limit (with ``Retry-After``),
432 the key's or plan's limit, 433 the pay-as-you-go limit.
"""

from __future__ import annotations

from typing import Any

from app.kernel.errors import DomainError
from app.modules.websearch.adapters.http import HttpSearchEngine, Refusal, used_up
from app.modules.websearch.domain import SearchResult, WebSearch

_PLAN_USED_UP = frozenset({432, 433})


class TavilySearch(HttpSearchEngine):
    name = "tavily"

    def __init__(
        self, *, api_key: str, timeout_seconds: float, base_url: str = "https://api.tavily.com", **calls: Any
    ) -> None:
        headers = {"Authorization": f"Bearer {api_key}"}
        super().__init__(base_url=base_url, headers=headers, timeout_seconds=timeout_seconds, **calls)

    def final_error(self, refusal: Refusal) -> DomainError | None:
        return used_up() if refusal.status in _PLAN_USED_UP else None

    def search(self, search: WebSearch) -> tuple[SearchResult, ...]:
        body: dict[str, Any] = {
            "query": search.query,
            "max_results": search.count,
            "search_depth": "basic",
            "include_published_date": True,
        }
        if search.freshness:
            body["time_range"] = search.freshness.value
            body["filter_by_published_date"] = True  # else pages without a date are kept, however old
        if search.include_domains:
            body["include_domains"] = list(search.include_domains)
        if search.exclude_domains:
            body["exclude_domains"] = list(search.exclude_domains)
        answer = self._fetch("/search", body)
        results = answer.get("results")
        return self._results(results, snippet=lambda item: item.get("content"), published="published_date")
