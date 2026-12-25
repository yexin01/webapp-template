"""The list of first steps as a caller is told of it (STEP-03). Standard library and kernel only.

The steps themselves are the modules' (``app.kernel.first_steps``). Nothing about them is stored: whether one is done
is asked of the module that declares it at every read, so a step whose row was deleted is open again (STEP-02).
"""

from __future__ import annotations

from dataclasses import dataclass

from app.kernel.authorization import ALL_ROLES, Permission

# Anyone signed in may read the list and put it away. Which steps a caller is told of is decided step by step, by the
# permission that taking it needs (``FirstStep.permission``).
FIRST_STEPS_USE = Permission("first_steps:use", personal=True, org_roles=ALL_ROLES)


@dataclass(frozen=True, slots=True)
class StepState:
    """A step: what to do and on which page, and whether it is done in the caller's context."""

    key: str
    title: str
    description: str
    path: str
    done: bool


@dataclass(frozen=True, slots=True)
class Checklist:
    """The caller's steps in their order, and whether the caller put the list away in this context."""

    steps: tuple[StepState, ...]
    dismissed: bool

    @property
    def complete(self) -> bool:
        """Every listed step is done. A list with no step is not complete: there was nothing to do."""
        return bool(self.steps) and all(step.done for step in self.steps)
