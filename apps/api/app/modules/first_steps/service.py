"""The list of first steps: which steps the caller is told of, whether each is done, and putting the list away
(STEP-02 to STEP-04).

Nothing about a step is stored. Each check is the declaring module's own read, asked with the caller's context at
every request: a step is done for what the caller can see there, and open again when that is gone.
"""

from __future__ import annotations

import logging

from app.kernel.application.tenant_writes import require_member
from app.kernel.authorization import authorize, is_allowed
from app.kernel.errors import DomainError
from app.kernel.first_steps import FirstStep, FirstSteps
from app.kernel.ports import Transactions
from app.kernel.tenancy import TenantContext
from app.modules.first_steps.domain import FIRST_STEPS_USE, Checklist, StepState
from app.modules.first_steps.ports import DismissalRepository

logger = logging.getLogger(__name__)


class FirstStepsService:
    def __init__(self, tx: Transactions[DismissalRepository], steps: FirstSteps) -> None:
        self._tx = tx
        self._steps = steps  # filled by the composition once every module is built

    def list(self, ctx: TenantContext) -> Checklist:
        authorize(ctx, FIRST_STEPS_USE)
        # One check after another, each in the transactions its own module opens, then the block for the dismissal.
        states = tuple(state for step in self._steps.all() if (state := self._state(ctx, step)) is not None)
        with self._tx.as_tenant(ctx) as t:
            return Checklist(states, t.repo.is_dismissed(ctx))

    def set_dismissed(self, ctx: TenantContext, dismissed: bool) -> bool:
        """Put the caller's list away in this context, or show it again. Returns what the list is now."""
        authorize(ctx, FIRST_STEPS_USE)
        with self._tx.as_tenant(ctx) as t:
            require_member(t, ctx, FIRST_STEPS_USE)
            if dismissed:
                t.repo.dismiss(ctx)
            else:
                t.repo.restore(ctx)
        return dismissed

    def _state(self, ctx: TenantContext, step: FirstStep) -> StepState | None:
        """The step as this caller is told of it, or ``None`` when it is not a step for them."""
        # A step is listed only to a caller who could take it. Asked before the check, so a caller without the
        # permission reads nothing of the module (STEP-03).
        if not is_allowed(ctx, step.permission):
            return None
        try:
            done = step.done(ctx)
        except DomainError as error:
            # A 403 is the module's read refused to this caller: it asks for more than the step's permission, or for
            # something their plan lacks. That step is left out and the rest is answered, never the refusal. Anything
            # else is a check that failed, and fails the list.
            if error.status != 403:
                raise
            logger.warning("first_step_check_refused", extra={"step": step.key})
            return None
        return StepState(step.key, step.title, step.description, step.path, done)
