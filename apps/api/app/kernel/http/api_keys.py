"""The HTTP side of an API key (``app.kernel.api_keys``): the permission a route takes a key for, the read-only
transactions a request a key made runs in, and what the OpenAPI document says of both.

Sign-in calls ``key_identity`` for a token the keys claim, and wraps itself in ``reading_only``, so that whatever
the request does after it runs read-only: a write is refused by PostgreSQL even on a route declared wrongly (KEY-03).
"""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the dependency of ``reading_only``, which names
# its caller's function, when it is defined.

from collections.abc import AsyncIterator, Callable, Iterable, Sequence
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, iter_route_contexts

from app.kernel.api_keys import ApiKeys, KeyIdentity
from app.kernel.authorization import Permission
from app.kernel.http.auth import Requires
from app.kernel.infrastructure.db import read_only_transactions
from app.kernel.request_context import request_id_var
from app.kernel.tenancy import VerifiedIdentity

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
session token. Any other operation answers a key with 401, as it answers an unknown token."""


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


def key_identity(keys: ApiKeys, request: Request, token: str) -> KeyIdentity:
    """Sign a request in with the key ``token``, for the route and the organization it is served on."""
    return keys.authenticate(
        token,
        accepted_permission(request.scope.get("route")),
        request.path_params.get("org_id"),
        request_id_var.get(),
    )


def reading_only(authenticate: Callable[..., VerifiedIdentity]) -> Callable[..., Any]:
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
