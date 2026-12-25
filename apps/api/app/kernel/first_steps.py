"""The first steps of a new user or organization (STEP-01, STEP-02): how a module says what to do first, and how to
tell that it was done.

A module declares a ``FirstStep`` in ``Contribution.first_steps``: a key, a title and a description, the page of this
application where the step is taken, the permission the step needs, and ``done``, which asks the module's own use case,
with the caller's context, whether the thing is there. Nothing about a step is stored: it is done while the thing
exists. The first-steps module lists the steps whose permission the caller holds, and asks each.

The rules of a declaration are here, not in the module that lists, so that a module that breaks one stops startup in
every app that keeps the pack.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from app.kernel.authorization import Permission
from app.kernel.notices import is_app_path
from app.kernel.tenancy import TenantContext
from app.kernel.text import one_line

# The most steps of one application: each is one more read for each request of the list.
MAX_STEPS = 12
MAX_KEY_LENGTH = 80
MAX_TITLE_LENGTH = 80
MAX_DESCRIPTION_LENGTH = 200
# "<module>.<name>", two words as a module and a table are named.
_KEY = re.compile(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*")


@dataclass(frozen=True)
class FirstStep:
    """One thing a new user does first.

    ``key`` is ``<module>.<name>``, beginning with the declaring module's name, and declared once. ``title`` and
    ``description`` say it to a person, each on one line. ``path`` is the page of this application where the step is
    taken. ``permission`` is the one the step needs: a caller who does not hold it is not told to take it.
    ``done(ctx)`` is whether the thing is there, asked of the module's own use case with the caller's context, so that
    its authorization, its tenant predicates and row-level security hold as for its list.
    """

    key: str
    title: str
    description: str
    path: str
    permission: Permission
    done: Callable[[TenantContext], bool]

    def __post_init__(self) -> None:
        if not isinstance(self.key, str) or len(self.key) > MAX_KEY_LENGTH or not _KEY.fullmatch(self.key):
            raise ValueError(f"the key of a first step is '<module>.<name>' in lower case: {self.key!r}")
        for name, limit in (("title", MAX_TITLE_LENGTH), ("description", MAX_DESCRIPTION_LENGTH)):
            said = getattr(self, name)
            if not isinstance(said, str) or not said or one_line(said, limit) != said:
                raise ValueError(f"the {name} of {self.key!r} is not 1 to {limit} characters of plain text on one line")
        if not isinstance(self.path, str) or not is_app_path(self.path):
            raise ValueError(f"the path of {self.key!r} is not a path of this application: {self.path!r}")
        if not isinstance(self.permission, Permission):
            raise ValueError(f"the permission of {self.key!r} is not a Permission")
        if not callable(self.done):
            raise ValueError(f"'done' of {self.key!r} is not a function of the caller's context")


class FirstSteps:
    """Every module's steps (``Contribution.first_steps``), in the order they are registered."""

    def __init__(self) -> None:
        self._steps: dict[str, FirstStep] = {}

    def register(self, module: str, steps: Iterable[FirstStep]) -> None:
        for step in steps:
            if not step.key.startswith(f"{module}."):
                raise ValueError(f"the first step {step.key!r} of module {module!r} does not begin with '{module}.'")
            if step.key in self._steps:
                raise ValueError(f"the first step {step.key!r} is declared twice")
            if len(self._steps) == MAX_STEPS:
                raise ValueError(f"at most {MAX_STEPS} first steps: {step.key!r} is one more")
            self._steps[step.key] = step

    def all(self) -> tuple[FirstStep, ...]:
        return tuple(self._steps.values())
