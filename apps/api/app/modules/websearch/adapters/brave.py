"""Brave's Search API.

Facts this relies on, read on 2026-12-22 at https://api-dashboard.search.brave.com/api-reference/web/search/get and
https://api-dashboard.search.brave.com/documentation/guides/rate-limiting: ``GET
https://api.search.brave.com/res/v1/web/search`` with ``X-Subscription-Token: <key>``; the query is the ``q``
parameter of the address (at most 600 characters and 75 words); ``count`` 1 to 20; ``freshness`` ``pd``, ``pw``,
``pm`` or ``py``; ``text_decorations=false`` leaves highlighting out of the text; there are no parameters to include
or exclude domains. A 200 is ``{"type": "search", ...}``, in which ``web`` may be absent or null (nothing was found);
results are ``web.results[]`` with ``title``, ``url``, ``description`` and ``page_age`` (ISO 8601 without a zone).
Any other 200 without results, an ``ErrorResponse`` among them, is not a search's answer. An error is
``{"error": {"code": ...}}``: 429 ``RATE_LIMITED`` (wait the first value of ``X-RateLimit-Reset``), 429
``QUOTA_LIMITED`` (the month's quota: its second value is the seconds until the month ends), 402
``CREDIT_EXHAUSTED`` or ``USAGE_LIMIT_EXCEEDED``. A refused key is reported by its users as 401 or 422 with a code
naming the subscription token.

The query is in the address, so no log line, error or trace may hold the address (WEB-05).
"""

from __future__ import annotations

from typing import Any

from app.kernel.errors import DomainError, ProviderRejectedError
from app.modules.websearch.adapters.http import HttpSearchEngine, Refusal, seconds, used_up
from app.modules.websearch.domain import MAX_RESULTS, Freshness, SearchResult, WebSearch

_FRESHNESS = {Freshness.DAY: "pd", Freshness.WEEK: "pw", Freshness.MONTH: "pm", Freshness.YEAR: "py"}


def _resets(refusal: Refusal) -> list[str]:
    return refusal.headers.get("x-ratelimit-reset", "").split(",")


class BraveSearch(HttpSearchEngine):
    name = "brave"
    code_path = ("error", "code")

    def __init__(
        self, *, api_key: str, timeout_seconds: float, base_url: str = "https://api.search.brave.com", **calls: Any
    ) -> None:
        headers = {"X-Subscription-Token": api_key, "Accept": "application/json"}
        super().__init__(base_url=base_url, headers=headers, timeout_seconds=timeout_seconds, **calls)

    def final_error(self, refusal: Refusal) -> DomainError | None:
        code = refusal.code(*self.code_path)
        if "SUBSCRIPTION_TOKEN" in code:
            return ProviderRejectedError()
        if refusal.status == 429 and code == "QUOTA_LIMITED":
            resets = _resets(refusal)
            return used_up(seconds(resets[1]) if len(resets) > 1 else None)
        return used_up() if refusal.status == 402 else None

    def wait_hint(self, refusal: Refusal) -> float | None:
        return seconds(_resets(refusal)[0]) or super().wait_hint(refusal)

    def search(self, search: WebSearch) -> tuple[SearchResult, ...]:
        # The domains are filtered here, after the search, so the most results are asked for when there are any.
        filtered = search.include_domains or search.exclude_domains
        params = {
            "q": search.query,
            "count": str(MAX_RESULTS if filtered else search.count),
            "result_filter": "web",
            "text_decorations": "false",
        }
        if search.freshness:
            params["freshness"] = _FRESHNESS[search.freshness]
        answer = self._fetch("GET", "/res/v1/web/search", params=params)
        web = answer.get("web")
        if web is None and answer.get("type") == "search":  # nothing was found
            return ()
        items = web.get("results") if isinstance(web, dict) else None
        return self._results(items, snippet=lambda item: item.get("description"), published="page_age")
