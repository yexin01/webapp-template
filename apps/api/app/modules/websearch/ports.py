"""The search provider port (WEB-01). Each adapter turns one provider's requests, answers and failures into this shape
and kernel errors, so a provider's wire format never leaves its adapter (ARCH-04)."""

from __future__ import annotations

from typing import Protocol

from app.modules.websearch.domain import SearchResult, WebSearch


class SearchEngine(Protocol):
    @property
    def name(self) -> str: ...

    def search(self, search: WebSearch) -> tuple[SearchResult, ...]:
        """What the provider found, in its order, cleaned (``SearchResult.from_provider``). A filter it lacks is not
        applied, and there may be duplicates: the caller applies both (``domain.filter_results``).

        Raises ``InvalidRequestError`` for a query it refused, ``ProviderRejectedError`` for a key or a request it
        refused, ``BudgetExceededError`` for a used-up plan, and ``DependencyUnavailableError`` for an outage or a
        rate limit of its own.
        """
        ...
