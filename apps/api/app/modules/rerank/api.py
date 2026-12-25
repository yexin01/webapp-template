"""What other modules may use of reranking (RRK-05).

``RerankService.rerank(ctx, query, documents)`` orders texts by how well each answers the query, with the permission,
the bounds and the limits of the route. ``RerankService.order_for_search(ctx, query, texts, seconds_left)`` gives a
search that already has an order the reranker's, or ``None`` to keep its own: it never fails the search.

What is passed is sent to the provider. Pass one caller's texts in one call, and none the caller may not read.
"""

from app.modules.rerank.domain import Ranked
from app.modules.rerank.service import RerankService

__all__ = ["Ranked", "RerankService"]
