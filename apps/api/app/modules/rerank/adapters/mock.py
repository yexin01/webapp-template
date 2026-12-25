"""The mock reranker: an order that means something, the same every time, without a key or a call (RRK-01).

A document scores the share of the query's distinct words it holds, in lower case: 1 when it holds them all, 0 when it
holds none or the query has no word. Equal scores stay in the order given. It knows nothing of meaning: "refund" and
"refunds" are two words to it.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from app.modules.rerank.domain import Ranked

# A run of letters, digits and underscores, taken whole: the pattern gives nothing back, so a long run is read once.
_WORD = re.compile(r"\w++")


def _words(text: str) -> frozenset[str]:
    return frozenset(_WORD.findall(text.lower()))


class MockReranker:
    name = "mock"
    model = "shared-words"

    def rerank(
        self, query: str, documents: Sequence[str], *, timeout_seconds: float | None = None
    ) -> tuple[Ranked, ...]:
        asked = _words(query)
        scored = [
            Ranked(index, len(asked & _words(document)) / len(asked) if asked else 0.0)
            for index, document in enumerate(documents)
        ]
        return tuple(sorted(scored, key=lambda ranked: -ranked.score))  # stable: ties in the order given
