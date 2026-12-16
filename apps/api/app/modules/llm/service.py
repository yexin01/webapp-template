"""LLM connectivity check with per-user and global cost bounds (spec §10)."""

from __future__ import annotations

import threading

from app.kernel.application.rate_limit import RateLimiter
from app.kernel.authorization import authorize
from app.kernel.diagnostics import IntegrationKey
from app.kernel.errors import BudgetExceededError, RateLimitedError
from app.kernel.ports import Analytics, AuditEntry, KernelStore, Transactions
from app.kernel.tenancy import TenantContext
from app.modules.llm.domain import LLM_CHECK, NOT_CONFIGURED, LLMCheckResult
from app.modules.llm.ports import LLMProvider

_DAY = 86_400
# What a check answers while LLM_MODE=disabled: no provider, no call.
_DISABLED = LLMCheckResult(ok=False, provider="none", model="", latency_ms=0, error_code=NOT_CONFIGURED)


class LLMService:
    def __init__(
        self,
        provider: LLMProvider | None,
        rate_limiter: RateLimiter,
        analytics: Analytics,
        *,
        transactions: Transactions[KernelStore],
        checks_per_user_per_minute: int,
        checks_global_per_day: int,
        max_concurrent_checks: int = 4,
    ) -> None:
        self._provider = provider
        self._rate_limiter = rate_limiter
        self._analytics = analytics
        self._tx = transactions
        self._per_user = checks_per_user_per_minute
        self._global = checks_global_per_day
        # LLM-05: a per-instance bound on provider calls in flight.
        self._in_flight = threading.BoundedSemaphore(max_concurrent_checks)

    def check(self, ctx: TenantContext) -> LLMCheckResult:
        provider = self._admit(ctx)
        if provider is None:  # LLM_MODE=disabled: nothing to call, so no quota is used
            return _DISABLED
        return self._call(ctx, provider)

    def check_as_operator(self, ctx: TenantContext, request_id: str | None) -> LLMCheckResult:
        """``check``, for an operator's run of the direct route, which is audited (ADM-01) as a run from the
        Integrations page is.

        That run goes through the probe, which keeps calling ``check``, and ``DiagnosticsService`` audits it: so
        ``check`` writes nothing, and a run is never audited twice. The entry is written once the check is over,
        in its own short transaction, so none is open while the provider is called. What ``_admit`` raises is no
        run and writes nothing, as in diagnostics, where the limits come before the audited part: a refusal, by a
        limit or by the permission, and a limit that cannot be counted. The route refuses a context without the
        permission before it gets here (``requires``), and no limit bounds the refusals of one, so an entry for
        each would let the audit log, which is kept, grow without end.
        """
        provider = self._admit(ctx)
        if provider is None:
            # LLM_MODE=disabled: nothing was called and no limit was used, so there is no run to audit, and nothing
            # bounds how often an operator could ask. The audit log is kept indefinitely.
            return _DISABLED
        try:
            result = self._call(ctx, provider)
        except Exception:
            self._audit(ctx, "failed", request_id)
            raise
        self._audit(ctx, "succeeded" if result.ok else "failed", request_id)
        return result

    def _admit(self, ctx: TenantContext) -> LLMProvider | None:
        """The permission and the limits, before anything is called: the provider to call, or None while the
        integration is disabled. A provider comes with one of the places in flight, which ``_call`` gives back."""
        authorize(ctx, LLM_CHECK)
        if self._provider is None:
            return None
        # The concurrency bound comes first, so a request it refuses uses none of the caller's or the global quota.
        if not self._in_flight.acquire(blocking=False):
            raise RateLimitedError(retry_after_seconds=1)
        try:
            self._rate_limiter.hit(f"llm:user:{ctx.user_id}", self._per_user, 60)
            try:
                self._rate_limiter.hit("llm:global", self._global, _DAY)
            except RateLimitedError as exc:
                raise BudgetExceededError(exc.retry_after_seconds) from exc
        except BaseException:
            self._in_flight.release()
            raise
        return self._provider

    def _call(self, ctx: TenantContext, provider: LLMProvider) -> LLMCheckResult:
        """Calls the provider that ``_admit`` returned, and gives its place in flight back."""
        try:
            result = provider.check()
        finally:
            self._in_flight.release()
        self._analytics.capture(ctx.user_id, "llm_check_run", {"ok": result.ok, "provider": result.provider})
        return result

    def _audit(self, ctx: TenantContext, outcome: str, request_id: str | None) -> None:
        with self._tx.as_tenant(ctx) as t:
            t.audit(
                AuditEntry(
                    ctx.user_id, None, LLM_CHECK.name, "integration", IntegrationKey.LLM.value, outcome, request_id
                )
            )
