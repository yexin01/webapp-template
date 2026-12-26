"""Authentication contract between the identity module and every other module.

The identity module implements ``AuthDeps``. Other modules receive it at
composition and build their routes from it, so they never import the
identity module. Every protected route depends on ``AuthDeps.authenticate``,
directly or through a context dependency, and declares what authorizes it with
``requires``; a route-manifest test enforces both (TEN-02). The declaration is
also checked as each request completes, against what the request did (see
``requires``).

What the request did is recorded from the sign-in on: ``authenticate`` depends on
``recording_request``, so a context resolved by a router's or an include's
dependency, or by a route dependency listed before ``requires``, is recorded
too.

A router that uses the request-scoped transaction lists
``Depends(auth.authenticate)`` before it, so a bad token is rejected before it
takes an admission place. FastAPI caches the result for the request, so the
token is still verified once.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from fastapi import Depends, Request, params
from fastapi.dependencies.models import Dependant
from fastapi.dependencies.utils import get_parameterless_sub_dependant
from fastapi.routing import APIRoute
from starlette.routing import BaseRoute

from app.kernel.authorization import Access, Permission, recording_evaluations
from app.kernel.errors import ForbiddenError
from app.kernel.tenancy import KeyGrant, TenantContext, VerifiedIdentity

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class AuthDeps:
    """FastAPI dependency callables.

    - ``authenticate`` verifies the bearer token.
    - ``personal`` resolves the caller's personal context.
    - ``organization`` resolves the organization named by the ``{org_id}``
      path parameter, after verifying membership.
    - ``key_context`` resolves the context the request's key was made for, for a
      route that answers a key about itself (``answers_keys``); a session has none.
    """

    authenticate: Callable[..., VerifiedIdentity]
    personal: Callable[..., TenantContext]
    organization: Callable[..., Any]
    key_context: Callable[..., Any]


async def recording_request() -> AsyncIterator[None]:
    """Open the request's record before anything resolves a context for it (``AuthDeps.authenticate`` depends on
    this), and close it when the request is done.

    It runs in the request's own context, not in a worker thread: the variable it sets is seen by every dependency
    after it, and the sync ones add to the same record.
    """
    with recording_evaluations():
        yield


@dataclass(frozen=True, slots=True)
class Requires:
    """The dependency behind ``requires``. The route manifest finds a route's declaration by this type.

    It reads the request's record: the one the sign-in opened, or a new one when the declaration comes first. Once
    the route completed, it fails the request unless what the request did meets the declaration: the rule is in
    ``EvaluationRecord.unmet``, applied with the ``{org_id}`` of the path the request was served on.
    """

    requirement: Permission | Access
    # The route describes the key that asks, whatever its scopes and context (``admit_key``).
    answers_keys: bool = False

    async def __call__(self, request: Request) -> AsyncIterator[None]:
        with recording_evaluations() as record:
            yield
        # Reached only when the route completed: a refusal or any other error skips it.
        if (problem := record.unmet(self.requirement, request.path_params.get("org_id"))) is not None:
            raise RuntimeError(problem)


def requires(requirement: Permission | Access, *, answers_keys: bool = False) -> Any:
    """Declare what authorizes a route (TEN-02): ``dependencies=[requires(PROJECT_READ)]``.

    Every protected route declares exactly one, on the route itself. The use case still
    decides, inside its transaction, and writes the audit entry of a denial (NT-07, ADM-01).
    A request that completes without meeting the declaration fails (a 500), so a mistake in
    a route is found by the first test of it. What it wrote through the request transaction
    is rolled back, what it wrote after a membership refresh included: a refresh commits only
    the work before it (``Transactions.release``). That holds while the declaration runs after
    the request transaction among the route's dependencies, as a route's own does: listed
    before it, on a router, it would be checked after the commit
    (``tests/integration/test_route_contexts.py`` refuses that). What meets the declaration:

    - a ``Permission``: the use case evaluated it and was granted it, in the context the path
      fits: the personal context on a path without ``{org_id}``, the organization context of
      that ``{org_id}`` on a path with one (``authorize``, or ``is_allowed`` with its answer
      acted on), and the request resolved a context of that kind and organization
      (``AuthDeps.personal`` or ``AuthDeps.organization``). Evaluating it only to be refused,
      in another organization or kind of context, or in one built by hand for an
      organization the request never resolved, does not meet it. Only the kind and the
      organization are compared, not the role or the user.
    - ``Access.ANY_MEMBER``: the context resolver resolved the organization context of the
      path's ``{org_id}``, so the caller's membership was verified (``AuthDeps.organization``).
    - ``Access.OPERATOR``: the operator policy granted the caller.
    - ``Access.OWN_ACCOUNT``: nothing more than the sign-in.

    The declaration is also what decides whether the route takes a key (``admit_key``): one that declares a
    ``Permission`` does, within the key's scopes and context, and one that declares an ``Access`` kind does not.
    ``answers_keys`` is for a route that tells a key what it is: it takes any key, and its use case reads nothing but
    that key.

    A ``Permission`` must be one a module registers, defined in its ``domain.py``: startup refuses
    a route that declares another (``app.bootstrap.registered_permissions``).
    """
    return Depends(Requires(requirement, answers_keys), scope="function")


def admit_key(request: Request, key: KeyGrant) -> None:
    """Refuse a key for a route that does not take it (``ForbiddenError``): the one place a key is held to a route
    (TEN-02). ``AuthDeps.authenticate`` calls it as soon as a key is verified, so it runs before any context is
    resolved, before the handler, and whatever order the route lists its dependencies in. It reads what the matched
    route declares with ``requires``: a route that declares nothing takes no key.
    """
    route = request.scope.get("route")
    if isinstance(route, APIRoute):
        # The route as included, so that a declaration added where its router is included is read too.
        effective = request.scope.get("fastapi", {}).get("effective_route_context")
        declared = requirements_of((getattr(effective, "dependant", None) or route.dependant).dependencies)
    else:
        declared = []
    refusal = _key_refusal(key, declared, request.path_params.get("org_id"))
    if refusal is not None:
        logger.warning("key_refused", extra={"key_id": str(key.key_id), "cause": refusal.cause})
        raise ForbiddenError(refusal.detail)


@dataclass(frozen=True, slots=True)
class _Refusal:
    cause: str  # for the log
    detail: str  # for the caller


def _key_refusal(key: KeyGrant, declared: Sequence[Requires], org: str | None) -> _Refusal | None:
    """Why a route that declares ``declared``, asked on a path whose ``{org_id}`` is ``org``, does not take ``key``."""
    if len(declared) == 1 and declared[0].answers_keys:
        return None
    if len(declared) != 1 or not isinstance(requirement := declared[0].requirement, Permission):
        return _Refusal("no_keys", "This operation does not accept a key. Sign in with a session.")
    if requirement.name not in key.scopes:
        return _Refusal("scope", f"This key does not have the scope {requirement.name}.")
    if org != key.external_org_id:
        return _Refusal("context", "This key was made for another context.")
    return None


def requirements_of(dependencies: Iterable[Dependant]) -> list[Requires]:
    """Each ``requires(...)`` among ``dependencies`` and what they depend on."""
    found: list[Requires] = []
    for dependency in dependencies:
        if isinstance(dependency.call, Requires):
            found.append(dependency.call)
        found += requirements_of(dependency.dependencies)
    return found


def route_requirements(
    routes: Iterable[BaseRoute], prefix: str = "", included_with: Sequence[params.Depends] = ()
) -> list[tuple[str, Permission | Access]]:
    """What each of ``routes`` declares with ``requires(...)``, paired with the route, as ``"GET /api/v1/projects"``
    (``prefix`` leads the path), wherever FastAPI takes it from when it serves the route: the route's dependencies (its
    router's among them), the dependencies of each include that added it (``included_with``: the including router's
    own, then those given to ``include_router``), and the dependencies all of those depend on (TEN-02). The routes of a
    router included in another are read, and those of an application mounted in it, which no include's dependencies
    reach.
    """
    found: list[tuple[str, Permission | Access]] = []
    for route in routes:
        if isinstance(route, APIRoute):
            # FastAPI runs the includes' dependencies before the route's own.
            inherited = [get_parameterless_sub_dependant(depends=d, path=route.path_format) for d in included_with]
            declared = [r.requirement for r in requirements_of([*inherited, *route.dependant.dependencies])]
            methods = sorted(route.methods or ())
            found += [(f"{method} {prefix}{route.path_format}", d) for method in methods for d in declared]
        elif (included := getattr(route, "original_router", None)) is not None:
            # FastAPI keeps a router included in another one whole, beside what it was included with: the prefix, and
            # the dependencies it runs before each of that router's routes.
            context = getattr(route, "include_context", None)
            found += route_requirements(
                included.routes,
                prefix + getattr(context, "prefix", ""),
                [*included_with, *getattr(context, "dependencies", ())],
            )
        elif (nested := getattr(route, "routes", None)) is not None:
            # A Mount: the routes of the application it mounts, under its path. That application runs them with their
            # own dependencies only.
            found += route_requirements(list(nested), prefix + getattr(route, "path", ""))
    return found
