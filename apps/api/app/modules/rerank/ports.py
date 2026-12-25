"""The reranker port (RRK-01). Each adapter turns one provider's request, answer and failures into this shape and
kernel errors, so a provider's wire format never leaves its adapter (ARCH-04)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from app.modules.rerank.domain import Ranked


class Reranker(Protocol):
    @property
    def name(self) -> str:
        """The provider, as RERANK_PROVIDER names it, or "mock"."""
        ...

    @property
    def model(self) -> str:
        """The model that is asked for, or "" where a server of one's own chooses it."""
        ...

    def rerank(
        self, query: str, documents: Sequence[str], *, timeout_seconds: float | None = None
    ) -> tuple[Ranked, ...]:
        """One ``Ranked`` for each of ``documents``, its index the document's place in that list: all of them, each
        once, best first. ``domain.checked`` makes exactly that of a provider's answer, or refuses it (RRK-04).

        ``documents`` are what ``domain.prepare`` sends: cleaned, cut, each distinct text once, none empty. There is
        no ``top_n`` here: every document is ranked, so that a missing one is seen, and the service cuts the order.
        ``timeout_seconds`` is the time the caller has left, where that is less than the adapter's own; with none
        left, nothing is sent.

        Raises ``InvalidRequestError`` for a request the provider refused, ``ProviderRejectedError`` for a key or an
        address it refused, ``BudgetExceededError`` for a used-up plan, and ``DependencyUnavailableError`` for an
        outage, a rate limit of its own, or an answer that is no order of the documents.
        """
        ...
