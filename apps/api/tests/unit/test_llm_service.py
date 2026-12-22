"""LLMService.check_as_operator: an operator's run of the direct route is audited (ADM-01), and nothing else is.

The route and the database are tests/integration/test_llm_access.py. Here are the branches the route cannot reach,
and when the audit is written: once the provider call is over, in a transaction of its own.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import pytest

from app.kernel.application.rate_limit import RateLimiter
from app.kernel.errors import BudgetExceededError, DependencyUnavailableError, ForbiddenError, RateLimitedError
from app.kernel.infrastructure.config import REPO_ROOT
from app.kernel.ports import AuditEntry
from app.kernel.tenancy import ContextKind, TenantContext
from app.modules.llm.domain import NOT_CONFIGURED, LLMCheckResult
from app.modules.llm.service import LLMService
from app.modules.llm.service import check as llm_service

OPERATOR = TenantContext(uuid.uuid4(), "user_ops", ContextKind.PERSONAL)
OK = LLMCheckResult(ok=True, provider="recording", model="model-x", latency_ms=3)
REFUSED = LLMCheckResult(ok=False, provider="recording", model="model-x", latency_ms=3, error_code="auth_failed")


class _Store:
    def __init__(self) -> None:
        # What a bucket's counter reads after the hit: 1 (far from every limit) unless a test sets it.
        self.counts: dict[str, int] = {}
        # Buckets the storage cannot count right now (it is down for them): none unless a test sets one.
        self.down: set[str] = set()

    def increment_counter(self, bucket_key: str, window_start: datetime) -> int:
        if bucket_key in self.down:
            raise DependencyUnavailableError()
        return self.counts.get(bucket_key, 1)


class _Tx:
    def __init__(self) -> None:
        self.repo = _Store()
        self.audits: list[AuditEntry] = []

    def audit(self, entry: AuditEntry) -> None:
        self.audits.append(entry)


class _Transactions:
    """Opens the one fake transaction, and knows how many blocks are open."""

    def __init__(self) -> None:
        self.tx = _Tx()
        self.open_blocks = 0

    @contextmanager
    def _block(self) -> Iterator[_Tx]:
        self.open_blocks += 1
        try:
            yield self.tx
        finally:
            self.open_blocks -= 1

    def as_tenant(self, ctx: TenantContext) -> Any:
        return self._block()

    def as_system(self) -> Any:
        return self._block()


class _Clock:
    def now(self) -> datetime:
        return datetime(2026, 1, 1, tzinfo=UTC)


class _Analytics:
    def __init__(self) -> None:
        self.events: list[tuple[uuid.UUID, str, dict[str, Any]]] = []

    def capture(self, user_id: uuid.UUID, event: str, properties: dict[str, Any]) -> None:
        self.events.append((user_id, event, properties))


class _Provider:
    """A provider that records the transactions open, and the audits written, when it is called."""

    name = "recording"

    def __init__(self, tx: _Transactions, result: LLMCheckResult = OK, error: Exception | None = None) -> None:
        self.seen: list[tuple[int, int]] = []
        self._tx, self._result, self._error = tx, result, error

    def check(self) -> LLMCheckResult:
        self.seen.append((self._tx.open_blocks, len(self._tx.tx.audits)))
        if self._error is not None:
            raise self._error
        return self._result


def service(tx: _Transactions, provider: Any, *, concurrent: int = 4) -> LLMService:
    return LLMService(
        provider,
        RateLimiter(tx, _Clock()),  # type: ignore[arg-type]
        _Analytics(),
        transactions=tx,  # type: ignore[arg-type]
        checks_per_user_per_minute=5,
        checks_global_per_day=200,
        max_concurrent_checks=concurrent,
    )


def audited(tx: _Transactions) -> list[tuple[Any, ...]]:
    return [
        (a.actor_user_id, a.org_id, a.action, a.target_type, a.target_id, a.outcome, a.request_id) for a in tx.tx.audits
    ]


def entry(outcome: str) -> tuple[Any, ...]:
    return (OPERATOR.user_id, None, "llm:check", "integration", "llm", outcome, "req-1")


def test_a_run_is_audited_once_the_provider_call_is_over_in_a_transaction_of_its_own() -> None:
    tx = _Transactions()
    provider = _Provider(tx)
    assert service(tx, provider).check_as_operator(OPERATOR, "req-1") is OK
    assert provider.seen == [(0, 0)]  # no transaction open, and nothing written yet, while the provider is called
    assert audited(tx) == [entry("succeeded")]
    assert tx.open_blocks == 0


def test_a_check_the_provider_says_no_to_is_audited_as_failed() -> None:
    tx = _Transactions()
    assert service(tx, _Provider(tx, REFUSED)).check_as_operator(OPERATOR, "req-1") is REFUSED
    assert audited(tx) == [entry("failed")]


def test_a_disabled_integration_is_no_run_and_writes_nothing() -> None:
    """LLM_MODE=disabled answers not_configured without a call and without a limit, so nothing bounds how many
    entries an operator could ask for, and the audit log is kept indefinitely."""
    tx = _Transactions()
    for _ in range(3):
        result = service(tx, None).check_as_operator(OPERATOR, "req-1")
        assert (result.ok, result.error_code) == (False, NOT_CONFIGURED)
    assert tx.tx.audits == []


def test_the_web_reads_the_code_a_disabled_integration_answers() -> None:
    """The web's LLM card shows its "turned off" notice for this one error_code. The OpenAPI document types
    error_code as a string, so nothing else ties the two copies: renamed on one side, every suite and the contract
    check would still pass, and the card would show a failed check instead."""
    assert REPO_ROOT is not None
    card = REPO_ROOT / "apps" / "web" / "src" / "features" / "llm" / "llm-check.tsx"
    declared = re.search(r'^const NOT_CONFIGURED = "([^"]*)";$', card.read_text(encoding="utf-8"), re.MULTILINE)
    assert declared is not None, f"{card.name} no longer declares NOT_CONFIGURED as a string: tie its new form here"
    assert declared[1] == NOT_CONFIGURED


def test_a_check_that_raises_is_audited_as_failed_and_raises_again() -> None:
    tx = _Transactions()
    broke = RuntimeError("the adapter broke")
    with pytest.raises(RuntimeError) as raised:
        service(tx, _Provider(tx, error=broke)).check_as_operator(OPERATOR, "req-1")
    assert raised.value is broke
    assert audited(tx) == [entry("failed")]
    assert tx.open_blocks == 0


def test_a_refusal_by_the_permission_writes_nothing_and_raises_again(monkeypatch: pytest.MonkeyPatch) -> None:
    """No run, like a refusal by a limit, and not a failed one. The route's context is personal, which LLM_CHECK
    allows, and the route refuses any other first, so only a permission that changes gets here."""
    denial = ForbiddenError()

    def deny(ctx: TenantContext, permission: Any) -> None:
        raise denial

    monkeypatch.setattr(llm_service, "authorize", deny)
    tx = _Transactions()
    provider = _Provider(tx)
    with pytest.raises(ForbiddenError) as raised:
        service(tx, provider).check_as_operator(OPERATOR, "req-1")
    assert raised.value is denial
    assert provider.seen == []
    assert tx.tx.audits == []


def refusal_by_the_callers_limit(tx: _Transactions) -> type[RateLimitedError]:
    tx.tx.repo.counts[f"llm:user:{OPERATOR.user_id}"] = 6  # the 6th check this minute, against a limit of 5
    return RateLimitedError


def refusal_by_the_shared_budget(tx: _Transactions) -> type[RateLimitedError]:
    tx.tx.repo.counts["llm:global"] = 201  # the 201st check today, against a budget of 200
    return BudgetExceededError


@pytest.mark.parametrize("refusal", [refusal_by_the_callers_limit, refusal_by_the_shared_budget])
def test_a_refusal_by_a_limit_writes_nothing(refusal: Any) -> None:
    """A 429 is no run: the limits come before the audited part, as in diagnostics."""
    tx = _Transactions()
    provider = _Provider(tx)
    expected = refusal(tx)
    with pytest.raises(RateLimitedError) as raised:
        service(tx, provider).check_as_operator(OPERATOR, "req-1")
    assert type(raised.value) is expected
    assert provider.seen == []
    assert tx.tx.audits == []


@pytest.mark.parametrize("bucket", [f"llm:user:{OPERATOR.user_id}", "llm:global"], ids=["callers-limit", "budget"])
def test_a_limit_that_cannot_be_counted_is_no_run_and_writes_nothing(bucket: str) -> None:
    """The limits come before the audited part, as in diagnostics: when their storage fails, nothing was called, so
    there is no run to audit, and the check's place among those in flight is free again."""
    tx = _Transactions()
    provider = _Provider(tx)
    checks = service(tx, provider, concurrent=1)
    tx.tx.repo.down.add(bucket)
    with pytest.raises(DependencyUnavailableError):
        checks.check_as_operator(OPERATOR, "req-1")
    assert provider.seen == []
    assert tx.tx.audits == []
    tx.tx.repo.down.clear()  # the storage is back
    assert checks.check_as_operator(OPERATOR, "req-1") is OK  # the one place in flight was given back
    assert audited(tx) == [entry("succeeded")]


def test_a_check_that_is_over_gives_its_place_in_flight_back_however_it_ended() -> None:
    """LLM-05 bounds the provider calls in flight on an instance; a check that failed or succeeded holds none."""
    tx = _Transactions()
    provider = _Provider(tx, error=RuntimeError("the adapter broke"))
    checks = service(tx, provider, concurrent=1)
    with pytest.raises(RuntimeError):
        checks.check_as_operator(OPERATOR, "req-1")
    provider._error = None  # the adapter works again
    for _ in range(2):
        assert checks.check_as_operator(OPERATOR, "req-1") is OK
    assert audited(tx) == [entry("failed"), entry("succeeded"), entry("succeeded")]


def test_a_refusal_by_the_concurrency_bound_writes_nothing() -> None:
    tx = _Transactions()
    provider = _Provider(tx)
    busy = service(tx, provider, concurrent=1)
    assert busy._in_flight.acquire(blocking=False)  # another check is in flight
    with pytest.raises(RateLimitedError) as raised:
        busy.check_as_operator(OPERATOR, "req-1")
    assert type(raised.value) is RateLimitedError
    assert provider.seen == []
    assert tx.tx.audits == []


def test_check_itself_writes_nothing_so_the_probes_run_is_audited_only_by_diagnostics() -> None:
    tx = _Transactions()
    assert service(tx, _Provider(tx)).check(OPERATOR) is OK
    assert tx.tx.audits == []
