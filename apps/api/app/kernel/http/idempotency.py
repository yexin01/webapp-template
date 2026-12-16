"""An optional ``Idempotency-Key`` on creates (API-05): a create sent again with the same key takes effect once.

A create route takes the dependency (``Kernel.idempotent_creates``) and runs its use case through it::

    Idempotent = Annotated[IdempotentCreate, Depends(idempotent_creates.dependency)]

    @router.post("/projects", response_model=Project, status_code=201,
                 responses={**CREATE_ERRORS, **idempotency_responses()}, dependencies=[requires(PROJECT_CREATE)])
    def create_project(body: ProjectCreate, ctx: Personal, idempotent: Idempotent) -> Project | Response:
        return idempotent.run(ctx, lambda: Project.from_record(projects.create(ctx, body.name)))

Without the header, ``run`` calls the use case and returns its result: nothing changes. With it:

1. In the request transaction, the key's advisory lock is taken without waiting. While another transaction holds it,
   the same key is still in flight: 409 ``IDEMPOTENCY_KEY_IN_USE``. Then the key's row is read:

   - a live row with the request's fingerprint: its status and body are sent again, with ``Idempotent-Replayed:
     true``, and the use case does not run;
   - a live row with another fingerprint: 422, the key was used for a different request;
   - an expired row is deleted, and the request goes on as a new one.

   Each of these answers (the 409, the 422, a replay) comes from the key alone, without the use case, which is what
   decides who may create: so first the permission the route declares with ``requires`` is evaluated here, and a
   caller who may no longer create is refused (403) even a replay. That refusal is not audited.
2. Otherwise the use case runs, and decides as it does without a key: it evaluates the permission, and audits a
   refusal if it audits them (``guarded_write``, NT-07). Its result is serialized with the route's
   ``response_model``, the row is inserted in the same transaction, so it commits with what the use case wrote or
   not at all, and those bytes are the response.
3. A use case that raises stores nothing: a 4xx commits the transaction without a row, anything else rolls it back.
   So a failed create is run again when it is sent again.

A key is one per user, context (an organization, or none), method and route template, for 24 hours. The fingerprint is
the SHA-256 of the request's path parameters, query and JSON body in a canonical form, so spacing and the order of
object keys do not matter. The route must run in the request transaction (``request_transaction``) and must not
``release()`` it between the claim and the insert, or the lock and the row would not belong to the create's
transaction: such a route fails with a 500 on its first keyed request. The key is never logged; the log events carry
the first 12 hex digits of its SHA-256.
"""

# No ``from __future__ import annotations`` here: FastAPI reads the dependency's annotations at definition time.

import hashlib
import json
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated, Any

from fastapi import Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import AfterValidator, TypeAdapter
from pydantic_core import PydanticCustomError
from starlette.responses import Response

from app.kernel.application.outbox import prune_in_batches
from app.kernel.authorization import Access, Permission, authorize
from app.kernel.errors import IdempotencyKeyInUseError
from app.kernel.http.auth import Requires
from app.kernel.http.schemas import errors
from app.kernel.infrastructure.db import Database, PgTransactions
from app.kernel.infrastructure.idempotency import KeyScope, PgIdempotencyKeys, StoredResponse
from app.kernel.ports import Clock
from app.kernel.tenancy import TenantContext

HEADER = "Idempotency-Key"
REPLAYED_HEADER = "Idempotent-Replayed"
MAX_KEY_LENGTH = 255
# How long a key's response is kept. The table's CHECK allows no longer (migration 20261216000200).
LIFETIME = timedelta(hours=24)
_PRUNE_BATCH = 1_000
_JSON = "application/json"
REUSED = "idempotency_key_reused"

logger = logging.getLogger(__name__)


def idempotency_responses(status: int = 201) -> dict[int | str, dict[str, object]]:
    """What a route that takes an ``Idempotency-Key`` adds to its ``responses``: the replay header on its success
    status, and the 409 of a key still in flight. A key used for a different request is a 422, which every route with a
    body already declares. A new dict each time, since FastAPI keeps it by reference."""
    replayed = {
        "description": f"`true` when this is the stored response of an earlier request with the same `{HEADER}`: the "
        "create took effect then, and nothing was created now.",
        "schema": {"type": "string", "enum": ["true"]},
    }
    return {status: {"headers": {REPLAYED_HEADER: replayed}}, **errors(409)}


def _visible_ascii(key: str | None) -> str | None:
    if key is not None and not all("!" <= character <= "~" for character in key):
        raise PydanticCustomError(
            "idempotency_key_characters", "Use 1 to 255 visible ASCII characters, without spaces."
        )
    return key


KeyHeader = Annotated[
    str | None,
    Header(
        alias=HEADER,
        min_length=1,
        max_length=MAX_KEY_LENGTH,
        description=(
            "Optional: 1 to 255 visible ASCII characters (a UUID, say), new for each create. Sent again with the same "
            f"request within 24 hours, it gets the first response back, with `{REPLAYED_HEADER}: true`, and nothing "
            "more is created; with a different request it is refused (422), and while the first is still running, so "
            "is the retry (409). A request that failed stored nothing: sent again, it runs again."
        ),
    ),
    AfterValidator(_visible_ascii),
]


def fingerprint(path_params: Mapping[str, Any], query: Sequence[tuple[str, str]], body: bytes) -> bytes:
    """SHA-256 of the request's canonical form: its path parameters, its query parameters in the order of their names
    (the values of a repeated name keep their order, which can matter), and its JSON body with sorted object keys and
    no spacing. So the same request gives the same bytes however a client spaced its JSON or ordered its keys."""
    try:
        parsed = json.loads(body) if body else None
    except ValueError:  # not JSON: such a body is refused before the route runs, so this only keeps the function total
        return hashlib.sha256(b"\x00" + body).digest()
    canonical = {
        "path": {name: str(value) for name, value in path_params.items()},
        "query": sorted(query, key=lambda parameter: parameter[0]),  # a stable sort
        "body": parsed,
    }
    return hashlib.sha256(json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode()).digest()


def key_digest(key: str) -> str:
    """What the log events show of a key: the first 12 hex digits of its SHA-256, never the key."""
    return hashlib.sha256(key.encode()).hexdigest()[:12]


def _declared_permission(route: APIRoute) -> Permission | None:
    """The permission the route declares with ``requires``; ``None`` when it declares an access that the context
    resolution has already met (``Access.ANY_MEMBER``, ``Access.OWN_ACCOUNT``)."""
    pending = list(route.dependant.dependencies)
    while pending:
        dependant = pending.pop()
        if isinstance(dependant.call, Requires):
            requirement = dependant.call.requirement
            if isinstance(requirement, Permission):
                return requirement
            if requirement is Access.OPERATOR:
                raise RuntimeError(f"{route.path}: an operator route cannot take an {HEADER}.")
            return None
        pending += dependant.dependencies
    return None


@dataclass(frozen=True, slots=True)
class _Claim:
    """What the key's row says about this request."""

    in_use: bool = False  # another transaction holds the key's lock: the first request is still running
    reused: bool = False  # the key's live row is of a different request
    replay: StoredResponse | None = None  # the key's live row is of this request: send it again
    transaction_id: str = ""  # the request transaction, which must still be the one that saves the row


class IdempotentCreates:
    """The dependency of create routes (``dependency``) and the job step that deletes expired keys (``prune``)."""

    def __init__(self, database: Database, clock: Clock) -> None:
        self._database = database
        self._clock = clock
        self._keys: PgTransactions[PgIdempotencyKeys] = PgTransactions(database, PgIdempotencyKeys)
        self._serializers: dict[Any, TypeAdapter[Any]] = {}

    async def dependency(self, request: Request, key: KeyHeader = None) -> "IdempotentCreate":
        """Reads the optional header: a key outside its bounds is a 422 before the route runs."""
        body = await request.body() if key is not None else b""
        return IdempotentCreate(self, request, key, body)

    def prune(self, time_budget_seconds: float) -> int:
        """Delete the keys that expired by the application's clock, in batches (``prune-expired``)."""
        now = self._clock.now()

        def batch() -> int:
            with self._keys.as_system() as t:
                return t.repo.prune(now, _PRUNE_BATCH)

        return prune_in_batches(batch, _PRUNE_BATCH, time_budget_seconds)

    def once(
        self, request: Request, key: str, body: bytes, ctx: TenantContext, create: Callable[[], object]
    ) -> Response:
        """Run ``create`` for the first request with ``key``; answer any later one from its stored response."""
        route = request.scope.get("route")
        if not isinstance(route, APIRoute):
            raise RuntimeError(f"Only a FastAPI route can take an {HEADER}.")
        permission = _declared_permission(route)  # an operator route fails here, at its first keyed request
        scope = KeyScope(ctx.user_id, ctx.org_id, request.method, route.path, key)
        request_fingerprint = fingerprint(request.path_params, request.query_params.multi_items(), body)
        log = {"route": route.path, "method": request.method, "key_digest": key_digest(key)}
        claim = self._claim(ctx, scope, request_fingerprint)
        if permission is not None and (claim.in_use or claim.reused or claim.replay is not None):
            # Answered from the key alone: only for a caller who may still create. A first request is left to the use
            # case, which decides, and audits a refusal if it audits them (NT-07).
            authorize(ctx, permission)
        if claim.in_use:
            logger.info("idempotency_key_in_use", extra=log)
            raise IdempotencyKeyInUseError()
        if claim.reused:
            logger.warning("idempotency_key_reused", extra=log)
            raise RequestValidationError(
                [
                    {
                        "type": REUSED,
                        "loc": ("header", HEADER),
                        "msg": "This key was already used for a different request. Use a new key for a new request.",
                    }
                ]
            )
        if claim.replay is not None:
            logger.info("idempotent_create_replayed", extra=log)
            headers = {REPLAYED_HEADER: "true"}
            return Response(claim.replay.body.encode(), claim.replay.status, headers, media_type=_JSON)
        status, content = self._serialize(route, create())
        self._save(ctx, scope, claim.transaction_id, request_fingerprint, status, content.decode())
        return Response(content, status, media_type=_JSON)

    def _claim(self, ctx: TenantContext, scope: KeyScope, request_fingerprint: bytes) -> _Claim:
        """Lock the key and read its row, in the request transaction. Decides only: the caller raises, after the
        block, so a refusal does not roll back what the request did before it."""
        with self._keys.as_tenant(ctx) as t:
            transaction_id = t.repo.try_lock(scope)
            if transaction_id is None:
                return _Claim(in_use=True)
            stored = t.repo.find(scope)
            if stored is not None and stored.expires_at <= self._clock.now():
                t.repo.forget(stored)
                stored = None
        if not self._database.in_request_transaction():
            raise RuntimeError(f"{scope.route}: a route that takes an {HEADER} runs in the request transaction.")
        if stored is not None and stored.fingerprint != request_fingerprint:
            return _Claim(reused=True, transaction_id=transaction_id)
        return _Claim(replay=stored, transaction_id=transaction_id)

    def _save(
        self, ctx: TenantContext, scope: KeyScope, claimed_in: str, request_fingerprint: bytes, status: int, body: str
    ) -> None:
        now = self._clock.now()
        with self._keys.as_tenant(ctx) as t:
            saved_in = t.repo.save(
                scope,
                fingerprint=request_fingerprint,
                status=status,
                body=body,
                created_at=now,
                expires_at=now + LIFETIME,
            )
            if saved_in != claimed_in:
                # Raised inside the block, so the transaction rolls back: the row and what the create wrote after the
                # release go together. What committed before the release cannot be undone here.
                raise RuntimeError(
                    f"{scope.route}: the request transaction was released between the {HEADER} claim and the "
                    "create, so the key's lock no longer covered the create. Do not release() in such a route."
                )

    def _serialize(self, route: APIRoute, result: Any) -> tuple[int, bytes]:
        """The status and body FastAPI would send for ``result``: validated and dumped with the route's model."""
        model = route.response_model
        if model is None:
            raise RuntimeError(f"{route.path}: a route that takes an {HEADER} declares its response_model.")
        serializer = self._serializers.get(model)
        if serializer is None:
            serializer = self._serializers.setdefault(model, TypeAdapter(model))
        value = serializer.validate_python(result, from_attributes=True)
        content = serializer.dump_json(
            value,
            include=route.response_model_include,
            exclude=route.response_model_exclude,
            by_alias=bool(route.response_model_by_alias),
            exclude_unset=route.response_model_exclude_unset,
            exclude_defaults=route.response_model_exclude_defaults,
            exclude_none=route.response_model_exclude_none,
        )
        return route.status_code or 200, content


@dataclass(frozen=True, slots=True)
class IdempotentCreate:
    """One request's ``Idempotency-Key``, if it sent one: ``run`` the create through it."""

    creates: IdempotentCreates
    request: Request
    key: str | None
    body: bytes

    def run[T](self, ctx: TenantContext, create: Callable[[], T]) -> T | Response:
        """``create()``, unless the request has a key: then the create runs once per key, and a later request with the
        key gets the stored response (``IdempotentCreates.once``)."""
        if self.key is None:
            return create()
        return self.creates.once(self.request, self.key, self.body, ctx, create)
