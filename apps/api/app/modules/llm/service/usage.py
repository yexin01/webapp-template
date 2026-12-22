"""The tokens of a day (LLM-15): the budgets asked before a call, the count written after it, and what a user used.

A day is a day in UTC. A call is counted when it ends, on the day it ends, in a transaction of its own as the worker:
it stays counted when the caller fails afterwards, and no connection is held while the provider works. A count lost in
a crash between the two is lost: the budgets guard the bill, they do not reconcile it."""

from __future__ import annotations

import logging
import math
import threading
from datetime import UTC, date, datetime, time, timedelta

from app.kernel.application.outbox import prune_in_batches
from app.kernel.errors import BudgetExceededError
from app.kernel.ports import Clock, Transactions
from app.kernel.tenancy import TenantContext
from app.modules.llm.domain import Caller, DailyUsage, Usage, estimated_tokens
from app.modules.llm.ports import UsageStore

logger = logging.getLogger(__name__)

RETENTION = timedelta(days=400)  # a year and its comparison
_PRUNE_BATCH = 1_000
_MODEL_CHARACTERS = 200  # as many as the column takes


def charged(usage: Usage, *, sent: int, written: int, refused: bool = False) -> Usage:
    """What a call is counted as: what the provider said, and where it said nothing, an estimate from the characters
    ``sent`` and ``written``. A request that a filter turned away before it ran (``refused``, with nothing written
    and nothing counted) costs nothing."""
    if refused and not written and not usage.total_tokens:
        return usage
    return Usage(
        usage.input_tokens or estimated_tokens(sent),
        usage.output_tokens or estimated_tokens(written),
        usage.cached_input_tokens,
    )


class UsageMeter:
    def __init__(
        self,
        transactions: Transactions[UsageStore],
        clock: Clock,
        *,
        tokens_per_user_per_day: int,
        tokens_global_per_day: int,
    ) -> None:
        self._tx = transactions
        self._clock = clock
        self._per_user = tokens_per_user_per_day
        self._overall = tokens_global_per_day
        # The budgets already said to be used up, so that a day of refused calls is one line in the log.
        self._said: set[tuple[date, str]] = set()
        self._saying = threading.Lock()

    def check(self, caller: Caller) -> None:
        """``BudgetExceededError`` when the caller's tokens of today, or everyone's, have reached their budget. Calls
        under way may pass a budget by their own size: what they use is known only when they end."""
        today = self._today()
        with self._tx.as_system() as t:
            mine, everyones = t.repo.tokens(today, caller.user_id)
        if everyones >= self._overall:
            scope, whose = "global", "The language model's allowance for everyone is used up today."
        elif mine >= self._per_user:
            scope, whose = "user", "Today's allowance of the language model is used up."
        else:
            return
        resets = _resets(today)
        self._say_once(today, scope)
        seconds = math.ceil((resets - self._clock.now()).total_seconds())
        raise BudgetExceededError(max(seconds, 1), f"{whose} It is renewed at 00:00 UTC on {resets:%Y-%m-%d}.")

    def record(self, caller: Caller, provider: str, model: str, usage: Usage) -> None:
        """Count one call. It never raises: the call ran and is billed, and losing its count must not lose its
        answer too."""
        try:
            with self._tx.as_system() as t:
                t.repo.add(self._today(), caller, provider, model[:_MODEL_CHARACTERS], usage)
        except Exception as error:  # noqa: BLE001 - and only its type is logged: a database error quotes the row
            logger.warning(
                "llm_usage_not_recorded",
                extra={"error_type": type(error).__name__, "provider": provider, "tokens": usage.total_tokens},
            )

    def today(self, ctx: TenantContext) -> DailyUsage:
        """What the caller used today, in every workspace, read under row-level security: their own rows only."""
        today = self._today()
        with self._tx.as_tenant(ctx) as t:
            features = tuple(t.repo.by_feature(today, ctx.user_id))
        return DailyUsage(today, sum(f.used for f in features), self._per_user, _resets(today), features)

    def prune(self, time_budget_seconds: float) -> int:
        """Delete the counts of days older than 400 days, in batches."""
        before = self._today() - RETENTION

        def batch() -> int:
            with self._tx.as_system() as t:
                return t.repo.prune(before, _PRUNE_BATCH)

        return prune_in_batches(batch, _PRUNE_BATCH, time_budget_seconds)

    def _today(self) -> date:
        return self._clock.now().astimezone(UTC).date()

    def _say_once(self, day: date, scope: str) -> None:
        with self._saying:
            if (day, scope) in self._said:
                return
            self._said = {said for said in self._said if said[0] == day} | {(day, scope)}
        logger.warning("llm_budget_exhausted", extra={"scope": scope, "resets_at": _resets(day).isoformat()})


def _resets(day: date) -> datetime:
    return datetime.combine(day + timedelta(days=1), time(), UTC)
