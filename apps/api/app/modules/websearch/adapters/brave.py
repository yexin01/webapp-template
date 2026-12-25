"""Brave's Search API.

Facts this relies on, read on 2026-12-22 at https://api-dashboard.search.brave.com/documentation/services/web-search,
https://api-dashboard.search.brave.com/documentation/guides/authentication,
https://api-dashboard.search.brave.com/documentation/guides/rate-limiting and
https://api-dashboard.search.brave.com/openapi.json: ``POST https://api.search.brave.com/res/v1/web/search`` with
``X-Subscription-Token: <key>`` and a JSON body (``GET`` takes the same parameters in the address, which would put the
query there); ``q`` at most 600 characters and 75 words (the answer to a longer one is not documented); ``count`` 1 to
20; ``freshness`` ``pd``, ``pw``, ``pm`` or ``py``; ``result_filter`` a list; ``text_decorations: false`` leaves
highlighting out of the text; there are no parameters to include or exclude domains, and ``q`` takes search operators
instead: ``site:``, ``OR`` and ``NOT``, the last two in capitals (how Brave groups them with the words is not said:
what comes back is filtered all the same). A 200 is ``{"type": "search",
...}``, in which ``web`` may be absent or null (nothing was found); results are ``web.results[]`` with ``title``,
``url``, ``description`` and ``page_age`` (ISO 8601 without a zone). Any other 200 without results, an
``ErrorResponse`` among them, is not a search's answer. An error is ``{"error": {"code": ...}}``: 429
``RATE_LIMITED`` (wait the first value of ``X-RateLimit-Reset``), 429 ``QUOTA_LIMITED`` (the month's quota: its second
value is the seconds until the month ends), 402 ``CREDIT_EXHAUSTED`` or ``USAGE_LIMIT_EXCEEDED``. A refused key is 422
``SUBSCRIPTION_TOKEN_INVALID`` or 403 ``SUBSCRIPTION_TOKEN_INACTIVE``, ``SUBSCRIPTION_TOKEN_DEACTIVATED``,
``API_KEY_NOT_GRANTED``, ``API_KEY_PLAN_INACTIVE`` or ``API_KEY_EXPIRED``; what the plan does not include is 400
``OPTION_NOT_IN_PLAN``, which an operator has to fix, whatever the query.
"""

from __future__ import annotations

from typing import Any

from app.kernel.errors import DomainError, ProviderRejectedError
from app.kernel.infrastructure.provider_http import whole_seconds
from app.modules.websearch.adapters.http import HttpSearchEngine, Refusal, used_up
from app.modules.websearch.domain import MAX_RESULTS, Freshness, SearchResult, WebSearch

_FRESHNESS = {Freshness.DAY: "pd", Freshness.WEEK: "pw", Freshness.MONTH: "pm", Freshness.YEAR: "py"}
# The most Brave takes in a query. The words past the first are not sent.
_MAX_WORDS = 75
_MAX_CHARACTERS = 600


def _closed(words: str) -> str:
    """``words`` without what would take an operator put after them as their own: a quotation mark that is never closed,
    and a ``NOT`` or ``OR`` at the end."""
    if words.count('"') % 2:
        words = "".join(words.rsplit('"', 1))
    kept = words.split()
    while kept and kept[-1] in ("NOT", "OR"):
        del kept[-1]
    return " ".join(kept)


def _query(search: WebSearch) -> str:
    """The words searched for, then the caller's domains as operators, as far as the bounds of ``q`` allow. The wanted
    domains go all together or not at all, since a part of them would leave out the rest; of the unwanted ones, as many
    as fit."""
    typed = " ".join(search.query.split()[:_MAX_WORDS])
    query = closed = _closed(typed)
    wanted = " OR ".join(f"site:{domain}" for domain in search.include_domains)
    for operators in [wanted, *(f"NOT site:{domain}" for domain in search.exclude_domains)]:
        longer = f"{query} {operators}".lstrip()
        if operators and len(longer) <= _MAX_CHARACTERS and len(longer.split()) <= _MAX_WORDS:
            query = longer
    return typed if query == closed else query  # as typed where no operator follows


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
        if "SUBSCRIPTION_TOKEN" in code or code == "OPTION_NOT_IN_PLAN":
            return ProviderRejectedError()
        if refusal.status == 429 and code == "QUOTA_LIMITED":
            resets = _resets(refusal)
            return used_up(whole_seconds(resets[1]) if len(resets) > 1 else None)
        return used_up() if refusal.status == 402 else None

    def wait_hint(self, refusal: Refusal) -> float | None:
        return whole_seconds(_resets(refusal)[0]) or super().wait_hint(refusal)

    def search(self, search: WebSearch) -> tuple[SearchResult, ...]:
        # The domains are asked for in the query and filtered here all the same, so the most results are asked for.
        filtered = search.include_domains or search.exclude_domains
        body: dict[str, Any] = {
            "q": _query(search),
            "count": MAX_RESULTS if filtered else search.count,
            "result_filter": ["web"],
            "text_decorations": False,
        }
        if search.freshness:
            body["freshness"] = _FRESHNESS[search.freshness]
        answer = self._fetch("/res/v1/web/search", body)
        web = answer.get("web")
        if web is None and answer.get("type") == "search":  # nothing was found
            return ()
        items = web.get("results") if isinstance(web, dict) else None
        return self._results(items, snippet=lambda item: item.get("description"), published="page_age")
