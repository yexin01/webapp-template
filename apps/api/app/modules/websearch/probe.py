"""The diagnostics check of web search: one search for a fixed harmless word (WEB-06).

It is made only when an operator runs the check (the /integrations page, ``pnpm check:setup``), and it costs what a
search costs: it counts against the limits, and against the provider's plan.
"""

from __future__ import annotations

from app.kernel.diagnostics import IntegrationInfo, Outcome, Verdict
from app.kernel.tenancy import TenantContext
from app.modules.websearch.domain import WebSearch
from app.modules.websearch.service import WebSearchService

PROBE_WORD = "example"


class WebSearchProbe:
    def __init__(self, info: IntegrationInfo, search: WebSearchService) -> None:
        self._info = info
        self._search = search

    @property
    def info(self) -> IntegrationInfo:
        return self._info

    def check(self, ctx: TenantContext) -> Verdict:
        found = self._search.search(ctx, WebSearch(query=PROBE_WORD, count=1))
        answered = "answered" if found else "answered, with no result"
        return Verdict(
            Outcome.PASSED,
            f'The search provider accepted the API key and {answered}. The check searched for "{PROBE_WORD}", which '
            "counts against the limits and costs one search of your plan.",
        )
