"""The diagnostics check of scholarly works: one lookup of a fixed DOI (SCH-01, SCH-06).

It is made only when an operator runs the check (the /integrations page, ``pnpm check:setup``), and it costs what a
lookup costs: it counts against the limits as one search, and against the index's allowance.
"""

from __future__ import annotations

from app.kernel.diagnostics import IntegrationInfo, Outcome, Verdict
from app.kernel.tenancy import TenantContext
from app.modules.scholar.service import ScholarService

# The article that OpenAlex's own documentation looks up in its examples (read 2026-12-25), registered with Crossref.
PROBE_DOI = "10.7717/peerj.4375"


class ScholarProbe:
    def __init__(self, info: IntegrationInfo, scholar: ScholarService) -> None:
        self._info = info
        self._scholar = scholar

    @property
    def info(self) -> IntegrationInfo:
        return self._info

    def check(self, ctx: TenantContext) -> Verdict:
        cost = "The check counts against the limits as one search, and against the index's allowance."
        if self._scholar.lookup(ctx, PROBE_DOI) is None:
            # An address that moved answers "no such work" to everything: not a pass.
            return Verdict(
                Outcome.FAILED,
                f"The scholarly index answered that it has no work with the DOI {PROBE_DOI}, which it should have: "
                f"its address or its answers may have changed. {cost}",
                error_code="not_found",
            )
        return Verdict(Outcome.PASSED, f"The scholarly index answered a lookup of the DOI {PROBE_DOI}. {cost}")
