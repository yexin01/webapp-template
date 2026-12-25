"""The diagnostics check of reranking: one call that orders two fixed sentences (RRK-01).

It is made only when an operator runs the check (the /integrations page, ``pnpm check:setup``), and it costs what a
call costs: it counts against the limits, and against the provider's plan.
"""

from __future__ import annotations

from app.kernel.diagnostics import IntegrationInfo, Outcome, Verdict
from app.kernel.tenancy import TenantContext
from app.modules.rerank.service import RerankService

PROBE_QUERY = "What is the capital of France?"
# The first answers the question and the second does not, so the order that comes back says something of the model.
PROBE_DOCUMENTS = ("Paris is the capital of France.", "A bicycle has two wheels.")


class RerankProbe:
    def __init__(self, info: IntegrationInfo, rerank: RerankService) -> None:
        self._info = info
        self._rerank = rerank

    @property
    def info(self) -> IntegrationInfo:
        return self._info

    def check(self, ctx: TenantContext) -> Verdict:
        ranking = self._rerank.rerank(ctx, PROBE_QUERY, PROBE_DOCUMENTS)
        # A server that answers with an order is reachable, whatever the order: a model that only embeds, served
        # where a reranker was meant, gives one too, so the summary says which sentence it put first.
        first = "the sentence that answers it first" if ranking[0].index == 0 else "the other sentence first"
        doubt = "" if ranking[0].index == 0 else " Check that RERANK_MODEL names a reranker."
        return Verdict(
            Outcome.PASSED,
            f'The reranker answered: asked "{PROBE_QUERY}" about two sentences, it put {first}.{doubt} The check is '
            "one call, which counts against the limits and against your plan.",
        )
