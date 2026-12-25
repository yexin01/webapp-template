"""The scholarly index port (SCH-01). Each adapter turns one index's requests, answers and failures into this shape
and kernel errors, so an index's wire format never leaves its adapter (ARCH-04)."""

from __future__ import annotations

from typing import Protocol

from app.modules.scholar.domain import Work, WorkSearch


class ScholarIndex(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def max_concurrent(self) -> int | None:
        """The most calls the index takes from one caller at a time, or ``None`` where it names no such bound. The
        service never has more in flight (SCH-03)."""
        ...

    def search(self, search: WorkSearch) -> tuple[Work, ...]:
        """What the index found, in the order asked for, cleaned (``Work.from_index``). A filter it lacks or applies
        loosely is not applied here, and there may be duplicates: the caller applies both (``domain.filter_works``).

        Raises ``InvalidRequestError`` for a query it refused, ``ProviderRejectedError`` for a key or a request it
        refused, ``BudgetExceededError`` for a used-up plan, and ``DependencyUnavailableError`` for an outage or a
        rate limit of its own.
        """
        ...

    def lookup(self, doi: str) -> Work | None:
        """The work that has ``doi``, a DOI in its one form (``domain.normalize_doi``), or ``None`` when the index
        has no such work. Raises what ``search`` raises."""
        ...
