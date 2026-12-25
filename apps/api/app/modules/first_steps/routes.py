"""The first-steps endpoints: the caller's list and whether they put it away, in their personal context and in an
organization's."""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the
# dependency aliases defined inside the router factory at definition time.

import logging
from collections.abc import AsyncIterator
from typing import Annotated, Any, Self

import anyio
from anyio.lowlevel import RunVar
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.kernel.errors import DependencyUnavailableError
from app.kernel.http.auth import AuthDeps, requires
from app.kernel.http.schemas import StrictInput, errors
from app.kernel.tenancy import TenantContext
from app.modules.first_steps.domain import FIRST_STEPS_USE, Checklist
from app.modules.first_steps.service import FirstStepsService

logger = logging.getLogger(__name__)

# What each operation can answer besides 422, 413 and 500. An organization route also answers 404 to a caller who is
# not a member (TEN-05). A change is also refused when its user sent too many writes (SEC-09), and a body that is not
# readable text is a 400.
READ_ERRORS = errors(401, 403, 503)
CHANGE_ERRORS = errors(400, 401, 403, 429, 503)
NOT_A_MEMBER = errors(404)


class FirstStepState(BaseModel):
    key: str
    title: str
    description: str
    # The page of this application where the step is taken.
    path: str
    # Whether what the step asks for is there now, for the caller, in this context.
    done: bool


class FirstStepsChecklist(BaseModel):
    # The steps the caller could take here, in their order.
    steps: list[FirstStepState]
    # Every listed step is done. False when no step is listed.
    complete: bool
    # The caller put the list away in this context.
    dismissed: bool

    @classmethod
    def from_record(cls, record: Checklist) -> Self:
        steps = [
            FirstStepState(key=s.key, title=s.title, description=s.description, path=s.path, done=s.done)
            for s in record.steps
        ]
        return cls(steps=steps, complete=record.complete, dismissed=record.dismissed)


class FirstStepsDismissalChange(StrictInput):
    dismissed: bool


class FirstStepsDismissal(BaseModel):
    dismissed: bool


class Admission:
    """At most ``places`` reads of the list at once, per event loop (an ASGI server runs one per process).

    A read has no request-scoped transaction: each step's check opens its module's own, so that one refused inside it
    rolls back that one alone, where a request-scoped transaction would be gone for every check after it. So that
    transaction's gate does not admit a read, and this is its own, of the same size and wait (``module.py``). A read
    past the places waits here, holding no thread and no connection; if no place frees within the wait, it gets a 503,
    so a backlog cannot grow without bound.
    """

    def __init__(self, places: int, wait_seconds: float) -> None:
        if places < 1:
            raise ValueError(f"The admission of first steps needs at least one place, not {places}")
        self.places = places
        self.wait_seconds = wait_seconds
        self._gates: RunVar[anyio.Semaphore] = RunVar(f"first_steps_admission_{id(self)}")

    def _gate(self) -> anyio.Semaphore:
        try:
            return self._gates.get()
        except LookupError:
            gate = anyio.Semaphore(self.places)
            self._gates.set(gate)
            return gate

    async def place(self) -> AsyncIterator[None]:
        """Dependency: a place for one request, held until its answer is made."""
        gate = self._gate()
        admitted = False
        with anyio.move_on_after(self.wait_seconds):
            await gate.acquire()
            admitted = True
        if not admitted:
            logger.warning("first_steps_admission_timeout", extra={"limit": self.places})
            raise DependencyUnavailableError("The server is busy. Try again shortly.")
        try:
            yield
        finally:
            gate.release()


def build_router(
    service: FirstStepsService, auth: AuthDeps, request_transaction: Any, admission: Admission, write_limit: Any
) -> APIRouter:
    # The token is verified before a request takes its place. A change is database-only, one request-scoped
    # transaction, and is counted among the user's writes once it has its place.
    router = APIRouter(tags=["first-steps"], dependencies=[Depends(auth.authenticate)])
    reads = [Depends(admission.place, scope="function"), requires(FIRST_STEPS_USE)]
    changes = [Depends(request_transaction, scope="function"), write_limit, requires(FIRST_STEPS_USE)]
    Personal = Annotated[TenantContext, Depends(auth.personal)]
    Organization = Annotated[TenantContext, Depends(auth.organization)]

    # Each handler's name is its operation ID in the OpenAPI document, and its docstring the operation's description.
    @router.get(
        "/first-steps",
        response_model=FirstStepsChecklist,
        responses=READ_ERRORS,
        dependencies=reads,
    )
    def get_first_steps(ctx: Personal) -> FirstStepsChecklist:
        """The first steps for you, each with whether it is done, and whether you put the list away."""
        return FirstStepsChecklist.from_record(service.list(ctx))

    @router.put(
        "/first-steps/dismissal",
        response_model=FirstStepsDismissal,
        responses=CHANGE_ERRORS,
        dependencies=changes,
    )
    def set_first_steps_dismissal(body: FirstStepsDismissalChange, ctx: Personal) -> FirstStepsDismissal:
        """Put your list of first steps away, or show it again. Sent twice, it changes nothing more."""
        return FirstStepsDismissal(dismissed=service.set_dismissed(ctx, body.dismissed))

    @router.get(
        "/orgs/{org_id}/first-steps",
        response_model=FirstStepsChecklist,
        responses={**READ_ERRORS, **NOT_A_MEMBER},
        dependencies=reads,
    )
    def get_org_first_steps(ctx: Organization) -> FirstStepsChecklist:
        """The first steps in the organization that you could take, and whether you put its list away."""
        return FirstStepsChecklist.from_record(service.list(ctx))

    @router.put(
        "/orgs/{org_id}/first-steps/dismissal",
        response_model=FirstStepsDismissal,
        responses={**CHANGE_ERRORS, **NOT_A_MEMBER},
        dependencies=changes,
    )
    def set_org_first_steps_dismissal(body: FirstStepsDismissalChange, ctx: Organization) -> FirstStepsDismissal:
        """Put your list away in this organization, or show it again. It is yours alone; sent twice, it changes
        nothing more."""
        return FirstStepsDismissal(dismissed=service.set_dismissed(ctx, body.dismissed))

    return router
