"""Feature flags over HTTP: a route closed while a flag is off (FLAG-06), and one read of the rules for each request
(FLAG-04). The flags themselves are ``app.kernel.feature_flags``.
"""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the dependency annotations of requires_flag
# at definition time.

from collections.abc import Callable
from contextvars import Context
from http import HTTPStatus
from typing import Annotated, Any

from fastapi import Depends, Request
from starlette.types import ASGIApp, Receive, Scope, Send

from app.kernel.authorization import Access, Permission, is_allowed
from app.kernel.errors import NotFoundError
from app.kernel.feature_flags import FeatureFlag, Flags, one_read_per_request
from app.kernel.http.auth import route_requirements
from app.kernel.tenancy import TenantContext


class OneReadPerRequest:
    """Opens each request's memory of the rules it has read, however many flags it asks for."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        with one_read_per_request():
            await self._app(scope, receive, send)


def requires_flag(flag: FeatureFlag, *, flags: Flags, context: Callable[..., Any]) -> Any:
    """Close a route while ``flag`` is off for the caller: ``dependencies=[requires(P), requires_flag(...)]``, and
    ``errors(404)`` in its responses. ``context`` is the dependency that gives the route's context (``auth.personal``
    or ``auth.organization``). ``Kernel.requires_flag`` is this with the application's flags.

    A flag is not a permission (FLAG-06): the route declares what authorizes it with ``requires``, and this comes
    after the sign-in and the context are resolved. A caller the permission refuses goes on to the use case, which
    refuses them and records it as it would without a flag. Anyone else is answered, while the flag is off, as a path
    that does not exist: the kernel's not-found error, with that path's detail.

    A route that declares no ``requires``, one that declares ``Access.OPERATOR`` (which only its use case decides),
    and a ``context`` of the other kind than the route's path fail the request (a 500), before the flag is read.
    """

    def closed_while_off(request: Request, ctx: Annotated[TenantContext, Depends(context)]) -> None:
        requirement = _requirement(request, flag)
        if ctx.external_org_id != request.path_params.get("org_id"):
            raise RuntimeError(
                f"requires_flag({flag.key!r}) got a context that does not fit the route's path: give it "
                "auth.organization on a path with {org_id}, auth.personal on any other"
            )
        # Asked outside the request's record, so that it meets no declaration: the use case evaluates the permission.
        if isinstance(requirement, Permission) and not Context().run(is_allowed, ctx, requirement):
            return
        if not flags.enabled(ctx, flag):
            raise NotFoundError(HTTPStatus.NOT_FOUND.description)

    return Depends(closed_while_off)


def _requirement(request: Request, flag: FeatureFlag) -> Permission | Access:
    """What the route declares with ``requires``, on itself or on its router."""
    declared = {requirement for _, requirement in route_requirements([request.scope["route"]])}
    if len(declared) != 1:
        raise RuntimeError(
            f"requires_flag({flag.key!r}) closes a route that declares requires(...) once, on itself or its router: "
            "a flag is not a permission"
        )
    requirement = declared.pop()
    if requirement is Access.OPERATOR:
        raise RuntimeError(
            f"requires_flag({flag.key!r}) cannot close a route that declares Access.OPERATOR, whose grant only its "
            "use case decides: the flag would come before the authorization"
        )
    return requirement
