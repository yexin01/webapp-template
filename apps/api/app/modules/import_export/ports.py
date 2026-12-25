"""What an import needs of the database: that its rows are written all together or not at all."""

from __future__ import annotations

from contextlib import AbstractContextManager
from typing import Protocol

from app.kernel.tenancy import TenantContext


class RowWrites(Protocol):
    def every_row_or_none(self, ctx: TenantContext) -> AbstractContextManager[None]:
        """Everything written for ``ctx`` inside the block is committed with the request, or none of it: any exception
        undoes all of it, a refusal (a ``DomainError``, which otherwise commits) included."""
        ...
