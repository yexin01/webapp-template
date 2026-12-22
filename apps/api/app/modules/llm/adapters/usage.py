"""The tokens used, in PostgreSQL (LLM-15; migration 20261222000100).

The counts are added with ``INSERT ... ON CONFLICT DO UPDATE``, so calls that end at once add up. A call of a user or
an organization that was deleted meanwhile still counts for everyone's day: it was billed."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from uuid import UUID

import psycopg

from app.modules.llm.domain import Caller, FeatureUsage, Usage

# Nothing is inserted for a user that is gone, and an organization that is gone is left out. The names are cut to what
# the columns take, so that no name can keep a call from being counted.
_ADD_ROW = """
INSERT INTO app.llm_usage AS u
  (day, user_id, org_id, feature, provider, model, requests, input_tokens, cached_input_tokens, output_tokens)
SELECT %(day)s, id, (SELECT o.id FROM app.organizations o WHERE o.id = %(org)s), left(%(feature)s, 64),
       left(%(provider)s, 40), left(%(model)s, 200), 1, %(input)s, %(cached)s, %(output)s
FROM app.users WHERE id = %(user)s
ON CONFLICT (day, user_id, org_id, feature, provider, model, detached) DO UPDATE SET
  requests = u.requests + 1,
  input_tokens = u.input_tokens + excluded.input_tokens,
  cached_input_tokens = u.cached_input_tokens + excluded.cached_input_tokens,
  output_tokens = u.output_tokens + excluded.output_tokens
"""
_ADD_DAY = """
INSERT INTO app.llm_usage_days AS d (day, tokens) VALUES (%(day)s, %(total)s)
ON CONFLICT (day) DO UPDATE SET tokens = d.tokens + excluded.tokens
"""
# Read before every call. The update in it writes no row, and makes the statement one that a read-only transaction
# refuses (an agent tool's, ``read_only_transactions``): a count that could never be written is refused here, before the
# provider is asked, and not lost after it has billed.
_TOKENS = """
WITH countable AS (UPDATE app.llm_usage_days SET tokens = tokens WHERE false)
SELECT (SELECT coalesce(sum(input_tokens + output_tokens), 0) FROM app.llm_usage
        WHERE day = %(day)s AND user_id = %(user)s),
       (SELECT coalesce(sum(tokens), 0) FROM app.llm_usage_days WHERE day = %(day)s)
"""
_BY_FEATURE = """
SELECT feature, sum(input_tokens + output_tokens) FROM app.llm_usage
WHERE day = %(day)s AND user_id = %(user)s GROUP BY feature ORDER BY feature
"""
_PRUNE_ROWS = """
DELETE FROM app.llm_usage
WHERE id IN (SELECT id FROM app.llm_usage WHERE day < %(before)s ORDER BY day LIMIT %(limit)s)
"""
_PRUNE_DAYS = """
DELETE FROM app.llm_usage_days
WHERE day IN (SELECT day FROM app.llm_usage_days WHERE day < %(before)s ORDER BY day LIMIT %(limit)s)
"""


class PgUsageRepository:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def add(self, day: date, caller: Caller, provider: str, model: str, usage: Usage) -> None:
        values = {
            "day": day,
            "user": caller.user_id,
            "org": caller.org_id,
            "feature": caller.feature,
            "provider": provider,
            "model": model,
            "input": usage.input_tokens,
            "cached": usage.cached_input_tokens,
            "output": usage.output_tokens,
            "total": usage.total_tokens,
        }
        self._conn.execute(_ADD_ROW, values)
        self._conn.execute(_ADD_DAY, values)

    def tokens(self, day: date, user_id: UUID) -> tuple[int, int]:
        row = self._conn.execute(_TOKENS, {"day": day, "user": user_id}).fetchone()
        if row is None:  # pragma: no cover - two sums are always one row
            raise RuntimeError("The counts were not read.")
        return int(row[0]), int(row[1])

    def by_feature(self, day: date, user_id: UUID) -> Sequence[FeatureUsage]:
        found = self._conn.execute(_BY_FEATURE, {"day": day, "user": user_id}).fetchall()
        return [FeatureUsage(feature, int(used)) for feature, used in found]

    def prune(self, before: date, limit: int) -> int:
        values = {"before": before, "limit": limit}
        deleted = self._conn.execute(_PRUNE_ROWS, values).rowcount
        return deleted + self._conn.execute(_PRUNE_DAYS, values).rowcount
