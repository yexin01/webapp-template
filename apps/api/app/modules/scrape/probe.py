"""Diagnostics probe for reading web pages: Firecrawl's account, which costs nothing to ask about. The ``direct``
provider has no account, so there is nothing to check."""

from __future__ import annotations

from collections.abc import Callable

from app.kernel.diagnostics import IntegrationInfo, Outcome, Verdict
from app.kernel.tenancy import TenantContext


class ScrapeProbe:
    def __init__(self, info: IntegrationInfo, credits: Callable[[], int | None] | None) -> None:
        self._info = info
        self._credits = credits

    @property
    def info(self) -> IntegrationInfo:
        return self._info

    def check(self, ctx: TenantContext) -> Verdict:
        if self._credits is None:
            return Verdict(Outcome.SKIPPED, "No account to check: the direct provider reads pages itself.")
        remaining = self._credits()  # a key Firecrawl refuses fails here
        left = "" if remaining is None else f" {remaining:,} credits are left."
        return Verdict(Outcome.PASSED, f"Firecrawl accepted the API key.{left}")
