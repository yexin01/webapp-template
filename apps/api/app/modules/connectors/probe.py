"""The diagnostics check of the connectors (CONN-10): which servers answer, and which of the listed tools they offer.

It is made only when an operator runs the check (the /integrations page, ``pnpm check:setup``). It lists tools and
calls none.
"""

from __future__ import annotations

from app.kernel.diagnostics import IntegrationInfo, Outcome, Verdict
from app.kernel.tenancy import TenantContext
from app.modules.connectors.service import ConnectorsService, Listing


class ConnectorsProbe:
    def __init__(self, info: IntegrationInfo, service: ConnectorsService) -> None:
        self._info = info
        self._service = service

    @property
    def info(self) -> IntegrationInfo:
        return self._info

    def check(self, ctx: TenantContext) -> Verdict:
        listings = self._service.listings()  # within what a run waits, so that this says what a run gets
        complete = all(listing.failure is None and not listing.not_offered for listing in listings)
        return Verdict(
            Outcome.PASSED if complete else Outcome.FAILED,
            " ".join(_said(listing) for listing in listings) or "No server is configured.",
        )


def _said(listing: Listing) -> str:
    if listing.failure is not None:
        status = f" (HTTP {listing.status})" if listing.status else ""
        return f"{listing.server} does not answer: {listing.failure.value.replace('_', ' ')}{status}."
    offered = ", ".join(offer.declared for offer in listing.offers) or "no listed tool"
    said = f"{listing.server} answers and offers {offered}."
    if listing.not_offered:
        missing = "; ".join(f"{one.declared}, as {one.reason}" for one in listing.not_offered)
        said += f" Not offered: {missing}."
    return said
