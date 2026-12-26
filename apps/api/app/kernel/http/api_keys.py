"""The HTTP side of an API key (``app.kernel.api_keys``): the permission a route takes a key for, the read-only
transactions a request a key made runs in, and what the OpenAPI document says of both.

Sign-in calls ``key_identity`` for a token the keys claim, and wraps itself in ``reading_only``, so that whatever
the request does after it runs read-only: a write is refused by PostgreSQL even on a route declared wrongly (KEY-03).

A key is looked up in the database before anyone is known, on a request thread and outside the request's admission, so
that anyone can have any number looked up, made-up keys too. A request with a key therefore takes its turn
(``key_turns``) before it is signed in: the ones that wait do so on the event loop, holding no thread and no
connection, so that however many keys are asked about, the database places of signed-in users stay theirs.
"""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the dependency of ``reading_only``, which names
# its caller's function, when it is defined.

import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Annotated, Any

import anyio
from anyio.lowlevel import RunVar
from fastapi import APIRouter, Depends, Request
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, iter_route_contexts
from starlette.concurrency import run_in_threadpool

from app.kernel.api_keys import ApiKeysOutlet, KeyIdentity
from app.kernel.authorization import Permission
from app.kernel.errors import DependencyUnavailableError
from app.kernel.http.auth import Requires
from app.kernel.infrastructure.db import WORKER_ROLE, Database, read_only_transactions
from app.kernel.request_context import request_id_var
from app.kernel.tenancy import VerifiedIdentity

logger = logging.getLogger(__name__)

_BUSY = "The server is busy with other requests made with a key. Try again shortly."

# The second security scheme of the operations that take a key, beside the session token's.
API_KEY_AUTH = "apiKeyAuth"
_API_KEY_SCHEME = {
    "type": "http",
    "scheme": "bearer",
    "description": "A key of this app, made on its API keys page, in the Authorization header: Bearer <key>. It reads "
    "with its owner's rights in one context, and changes nothing.",
}
_DESCRIPTION = """

**API keys.** An operation that also names `apiKeyAuth` takes a key of this app as the bearer token in place of the \
session token. Any other operation with the `bearerAuth` requirement answers a key with 401, as it answers an unknown \
token."""


def accepted_permission(route: object) -> Permission | None:
    """The permission for which ``route`` takes a key: what its one declaration that says so names. None: it takes
    none, as every route does unless it says otherwise, and every route that is not a GET."""
    if not isinstance(route, APIRoute) or route.methods != {"GET"}:
        return None
    declared = [call for call in _declarations(route.dependant) if call.accepts_api_key]
    if len(declared) != 1:
        return None
    requirement = declared[0].requirement
    return requirement if isinstance(requirement, Permission) else None


def _declarations(dependant: Dependant) -> Iterable[Requires]:
    for dependency in dependant.dependencies:
        if isinstance(dependency.call, Requires):
            yield dependency.call
        yield from _declarations(dependency)


def key_turns(database: Database) -> Callable[[], AbstractAsyncContextManager[None]]:
    """A turn to sign a key in: half as many of them as there are places to wait for a worker connection, so that the
    other half stays free for the rest, at most the connect timeout each to wait for one, then a 503.

    One gate per event loop, as admission has (``app.kernel.http.request_scope``): an AnyIO semaphore cannot wake a
    waiter on another loop. Waiting for one's turn holds neither a thread nor a connection."""
    places = max(1, database.role_waiters_limits[WORKER_ROLE] // 2)
    gates: RunVar[anyio.Semaphore] = RunVar("api_key_turns")

    @asynccontextmanager
    async def turn() -> AsyncIterator[None]:
        try:
            gate = gates.get()
        except LookupError:
            gate = anyio.Semaphore(places)
            gates.set(gate)
        taken = False
        with anyio.move_on_after(database.connect_timeout):
            await gate.acquire()
            taken = True
        if not taken:
            logger.warning("api_key_admission_timeout", extra={"limit": places})
            raise DependencyUnavailableError(_BUSY)
        try:
            yield
        finally:
            gate.release()

    return turn


async def key_identity(keys: ApiKeysOutlet, request: Request, token: str) -> KeyIdentity:
    """Sign a request in with the key ``token``, for the route and the organization it is served on, in its turn."""
    async with keys.turn():
        return await run_in_threadpool(
            keys.authenticate,
            token,
            accepted_permission(request.scope.get("route")),
            request.path_params.get("org_id"),
            request_id_var.get(),
        )


def reading_only(authenticate: Callable[..., Awaitable[VerifiedIdentity]]) -> Callable[..., Any]:
    """``authenticate``, and the rest of a request that a key made run in read-only transactions: a request
    transaction begun after it, and every other (``app.kernel.infrastructure.db.read_only_transactions``).

    It runs in the request's own context, not in a worker thread, so that what it sets is seen by every dependency
    and handler after it.
    """

    async def read_only_for_a_key(
        identity: Annotated[VerifiedIdentity, Depends(authenticate)],
    ) -> AsyncIterator[VerifiedIdentity]:
        if not isinstance(identity, KeyIdentity):
            yield identity
            return
        with read_only_transactions("A request made with an API key"):
            yield identity

    return read_only_for_a_key


def routes_taking_keys(routers: Iterable[APIRouter]) -> dict[str, Permission]:
    """``"GET /path" -> permission`` for every route of ``routers`` that takes a key, routers included in them too."""
    found: dict[str, Permission] = {}
    for router in routers:
        for context in iter_route_contexts(router.routes):
            if (permission := accepted_permission(context.original_route)) is not None:
                found[f"GET {context.path_format}"] = permission
    return found


def document_api_keys(document: dict[str, Any], routes: Sequence[Any]) -> dict[str, Any]:
    """Add ``apiKeyAuth`` as an alternative to the operations whose route takes a key, and say so once."""
    taking = {
        context.path_format
        for context in iter_route_contexts(routes)
        if accepted_permission(context.original_route) is not None
    }
    operations = [item["get"] for path, item in document.get("paths", {}).items() if path in taking and "get" in item]
    if operations:
        for operation in operations:
            operation["security"] = [*operation.get("security", []), {API_KEY_AUTH: []}]
        document.setdefault("components", {}).setdefault("securitySchemes", {})[API_KEY_AUTH] = dict(_API_KEY_SCHEME)
        document["info"]["description"] += _DESCRIPTION
    return document
