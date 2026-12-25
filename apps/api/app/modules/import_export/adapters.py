"""The rows of an import in the request's one transaction: all of them, or none (CSV-05)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from app.kernel.infrastructure.db import Database, keeping_the_request_transaction
from app.kernel.ports import Transactions
from app.kernel.tenancy import TenantContext


class RequestRowWrites:
    """Every row of one import joins the request transaction, which a route of its own opens (``request_transaction``).

    A request transaction commits when the request raises a refusal (a ``DomainError``), so that a refusal's audit
    entry persists. An import must not: a failed block rolls the whole transaction back, so any exception is raised out
    of one. And no row may commit early: ``release()`` is refused while the rows are written.
    """

    def __init__(self, database: Database, transactions: Transactions[object]) -> None:
        self._database = database
        self._transactions = transactions

    @contextmanager
    def every_row_or_none(self, ctx: TenantContext) -> Iterator[None]:
        with self._transactions.as_tenant(ctx):
            pass  # the request transaction is open from here, so every row joins it
        if not self._database.in_request_transaction():
            raise RuntimeError("An import runs in the request transaction (request_transaction), to be undone as one.")
        with keeping_the_request_transaction():
            try:
                yield
            except BaseException:
                if self._database.in_request_transaction():
                    with self._transactions.as_tenant(ctx):
                        raise  # a block that raises rolls the request transaction back
                raise
