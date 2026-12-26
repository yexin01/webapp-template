"""The HTTP side of an API key (``app.kernel.api_keys``): the permission a route takes a key for, the sign-in with
one, and what the OpenAPI document says of both.

Identity puts ``KeySignIn`` before its own sign-in while keys are on. A key waits its turn there, so that many of them
take nothing from the requests of sessions (KEY-07), and whatever a request does after a key signed it in runs
read-only: PostgreSQL refuses a write even on a route declared wrongly (KEY-03).
"""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the dependency of ``KeySignIn.before`` when it
# is defined.

import logging
from collections.abc import AsyncIterator, Callable, Iterable, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from functools import partial
from typing import Annotated, Any
from weakref import WeakValueDictionary

import anyio
from anyio.lowlevel import RunVar
from fastapi import APIRouter, Depends, Request
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, iter_route_contexts
from starlette.concurrency import run_in_threadpool

from app.kernel.api_keys import ApiKeys, KeyIdentity
from app.kernel.authorization import Permission
from app.kernel.errors import DependencyUnavailableError
from app.kernel.http.auth import Requires, bearer_token, recording_request
from app.kernel.http.own_threads import run_apart
from app.kernel.infrastructure.db import read_only_transactions
from app.kernel.request_context import request_id_var
from app.kernel.tenancy import VerifiedIdentity

logger = logging.getLogger(__name__)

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


# The requests with one key that are signed in at once: one that has to ask the identity provider about the key's owner,
# and one that waits for the same answer, for which such a read always has room. So a burst of one key never overruns
# that read, and a slow provider never lets it fill the places of the other keys.
_AT_ONCE_WITH_ONE_KEY = 2


class _Gates:
    """Where the requests with keys wait for their turn, on one event loop (an ASGI server runs one per process)."""

    def __init__(self, places: int) -> None:
        self.all = anyio.Semaphore(places)
        # By key, for as long as a request with it is here: made-up keys leave nothing behind.
        self.by_key: WeakValueDictionary[str, anyio.Semaphore] = WeakValueDictionary()


class KeySignIn:
    """Signs requests in with a key, before the sign-in of sessions (KEY-02).

    A key is looked up in the database before anyone is known, and before the request reaches the gate of request
    transactions. So whoever can reach the API can ask for as many lookups as they like, with keys they made up. At
    most ``places`` requests are signed in at once, two of one key, each on a thread of its own: however many keys
    come, they take from the requests of sessions neither a request thread nor a place to wait for a connection
    (``Database``, "The thread budget"). The others wait here, holding nothing, for at most ``wait_seconds``, and then
    get a ``503``: a burst of one key is answered, not refused (KEY-07). What needs no lookup, a route that takes no key
    or a token that has not the form of one, is refused before any wait.
    """

    def __init__(self, keys: ApiKeys, *, places: int, wait_seconds: float) -> None:
        self._keys = keys
        self._places = places
        self._wait_seconds = wait_seconds
        self._gates: RunVar[_Gates] = RunVar("api_key_turns")

    def before(self, authenticate: Callable[..., VerifiedIdentity]) -> Callable[..., Any]:
        """The sign-in of a request: by its key if it is offered as one, else ``authenticate``, which never sees a
        key. No session token, which always holds a ".", is taken for one.

        What a key signs in runs in read-only transactions from there on: a request transaction begun after it, and
        every other (``app.kernel.infrastructure.db.read_only_transactions``). This dependency runs in the request's
        own context, not in a worker thread, so every dependency and handler after it sees what it sets.
        """

        async def sign_in(
            request: Request, recording: Annotated[None, Depends(recording_request)]
        ) -> AsyncIterator[VerifiedIdentity]:
            token = bearer_token(request.headers.get("authorization", ""))
            if token is None or not self._keys.claims(token):
                yield await run_in_threadpool(authenticate, request, recording)
                return
            accepted = accepted_permission(request.scope.get("route"))
            self._keys.admit(token, accepted)
            async with self._turn(token):
                identity = await run_apart(partial(self._signed_in, request, token, accepted))
            with read_only_transactions("A request made with an API key"):
                yield identity

        return sign_in

    @asynccontextmanager
    async def _turn(self, token: str) -> AsyncIterator[None]:
        """The turn of one request with the key ``token``: among those with the same key, then among all."""
        gates = self._gates_of_this_loop()
        with_this_key = gates.by_key.setdefault(token, anyio.Semaphore(_AT_ONCE_WITH_ONE_KEY))
        async with AsyncExitStack() as held:
            with anyio.move_on_after(self._wait_seconds) as waiting:
                await held.enter_async_context(with_this_key)
                await held.enter_async_context(gates.all)
            if waiting.cancelled_caught:
                logger.warning("api_key_admission_timeout", extra={"limit": self._places})
                raise DependencyUnavailableError("The server is busy. Try again shortly.")
            yield

    def _gates_of_this_loop(self) -> _Gates:
        try:
            return self._gates.get()
        except LookupError:
            gates = _Gates(self._places)
            self._gates.set(gates)
            return gates

    def _signed_in(self, request: Request, token: str, accepted: Permission | None) -> KeyIdentity:
        """The identity of a request with the key ``token``, for a route that takes one for ``accepted`` and the
        organization of its path."""
        return self._keys.authenticate(token, accepted, request.path_params.get("org_id"), request_id_var.get())


def routes_taking_keys(routers: Iterable[APIRouter]) -> dict[str, Permission]:
    """``"GET /path" -> permission`` for every route of ``routers`` that takes a key, routers included in them too."""
    found: dict[str, Permission] = {}
    for router in routers:
        for context in iter_route_contexts(router.routes):
            if (permission := accepted_permission(context.original_route)) is not None:
                found[f"GET {context.path_format}"] = permission
    return found


def document_api_keys(document: dict[str, Any], routes: Sequence[Any]) -> dict[str, Any]:
    """Add ``apiKeyAuth`` as an alternative to the operations whose route takes a key, and say so once. Each such
    operation's description names the permission the key must hold (KEY-11). The requirement names none: it was
    published without, and a client of that contract would take a name added there for a new demand."""
    taking = {
        context.path_format: permission
        for context in iter_route_contexts(routes)
        if (permission := accepted_permission(context.original_route)) is not None
    }
    paths = document.get("paths", {})
    operations = [(paths[path]["get"], held) for path, held in taking.items() if "get" in paths.get(path, {})]
    if operations:
        for operation, permission in operations:
            operation["security"] = [*operation.get("security", []), {API_KEY_AUTH: []}]
            said = f"An API key that holds `{permission.name}` may call it too."
            operation["description"] = f"{operation['description']}\n\n{said}" if operation.get("description") else said
        document.setdefault("components", {}).setdefault("securitySchemes", {})[API_KEY_AUTH] = dict(_API_KEY_SCHEME)
        document["info"]["description"] += _DESCRIPTION
    return document
