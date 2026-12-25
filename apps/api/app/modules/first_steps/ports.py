"""What the service needs from storage: whether the caller put the list away, and nothing about any step."""

from __future__ import annotations

from typing import Protocol

from app.kernel.tenancy import TenantContext


class DismissalRepository(Protocol):
    """The caller's own dismissal in the context of ``ctx``: never another user's, never another context's."""

    def is_dismissed(self, ctx: TenantContext) -> bool: ...

    def dismiss(self, ctx: TenantContext) -> None:
        """Keep the caller's dismissal. Twice keeps one row."""
        ...

    def restore(self, ctx: TenantContext) -> None:
        """Delete the caller's dismissal. Twice deletes nothing."""
        ...
