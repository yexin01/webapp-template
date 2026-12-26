"""FastAPI application factory. Modules contribute routers; the factory adds the
platform: error contract, middleware, and CORS."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from http import HTTPStatus
from typing import Any

import anyio
from fastapi import APIRouter, FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.middleware.cors import CORSMiddleware
from fastapi.routing import APIRoute, iter_route_contexts
from starlette.middleware import Middleware

from app.kernel.authorization import Permission
from app.kernel.http.auth import Requires, requirements_of
from app.kernel.http.body_limit import BodySizeLimitMiddleware
from app.kernel.http.middleware import RequestContextMiddleware, UnhandledExceptionMiddleware
from app.kernel.http.problem import VALIDATION_FAILED, error_codes, install_error_handlers, payload_too_large_response
from app.kernel.http.schemas import MAX_VALIDATION_ERRORS, PROBLEM_REF, Problem, ValidationProblem, errors
from app.kernel.infrastructure.config import AppEnv, CoreSettings
from app.kernel.pagination import MAX_PAGE_SIZE
from app.kernel.strict_input import MAX_INPUT_ITEMS

API_PREFIX = "/api/v1"
# The contract's version (info.version). A change that breaks a client of the previous document raises its leading
# non-zero component (0.2.0 -> 0.3.0, 1.4.0 -> 2.0.0) in the same diff: scripts/check-contract-compat.mjs refuses
# a breaking change without it. A compatible change may raise the other components.
API_VERSION = "0.2.0"
_SCHEMAS = "#/components/schemas/"

BEARER_AUTH = "bearerAuth"
_BEARER_SCHEME = {
    "type": "http",
    "scheme": "bearer",
    "bearerFormat": "JWT",
    "description": "A Clerk session token in the Authorization header. Cookies are not accepted.",
}
# A key in place of the session token (app.kernel.access_keys): in the document only where the application takes keys.
API_KEY_AUTH = "apiKeyAuth"
_API_KEY_SCHEME = {
    "type": "http",
    "scheme": "bearer",
    "description": "An API key in the Authorization header. Each requirement names the scope the key needs.",
}
_KEY_DESCRIPTION = """\
**API keys.** An operation that also lists `apiKeyAuth` takes a key of the application as \
`Authorization: Bearer <key>`, within the key's scopes and the context it was made for: its requirement names the \
scope (none: any key). Every other operation refuses a key with 403. A key that asks too often gets 429 with \
`Retry-After`.
"""
# The repository's license (LICENSE, pyproject.toml); test_document_metadata.py keeps them the same.
_LICENSE = {"name": "Apache-2.0", "identifier": "Apache-2.0"}
_BODY_LIMIT = CoreSettings.model_fields["max_request_body_bytes"].default
_DESCRIPTION = f"""\
Every operation lives under `/api/v1`, and every request and response body is JSON.

**Authentication.** An operation with the `bearerAuth` requirement needs `Authorization: Bearer <token>`, where the \
token is a Clerk session token; cookies are not accepted. Without a valid token it answers 401 with \
`WWW-Authenticate: Bearer`, except that a body it cannot read is refused first, before the token is checked: 413 \
when it is larger than the limit, 400 when it is not UTF-8, 422 when its JSON does not parse. The two webhooks are \
authenticated by their provider's signature on the raw body instead.

**Errors** are problem details (RFC 9457) sent as `application/problem+json`: a stable `code` from `ErrorCode`, a \
`detail` written for people, and the `request_id`. A 422 also lists the invalid fields in `errors` (at most \
{MAX_VALIDATION_ERRORS}; `errors_truncated` is then true). Codes may be added within `/api/v1`: treat a code you do \
not know by the status.

**Request IDs.** Every response carries `X-Request-ID`. A request may send its own (8 to 64 letters, digits, `.`, \
`_` or `-`); otherwise the API assigns one. Quote it when you report a problem.

**Pages.** An operation that pages its results answers `items` and `next_cursor`: send that value as `cursor` for \
the next page, until it is null. `limit` is 1 to {MAX_PAGE_SIZE}.

**Limits.** A 429 carries `Retry-After`, in seconds. Any operation may answer 413 for a body larger than the \
configured limit ({_BODY_LIMIT:,} bytes by default) and 500 for an unexpected failure, both as problems. A body \
holds at most {MAX_INPUT_ITEMS:,} list items and object members in all, unless its operation says more: past that \
the answer is one 422.

**Versioning.** `info.version` raises its leading non-zero component when a change breaks a client of the previous \
version. Operations, optional inputs, and response fields may be added within `/api/v1`."""


class _Application(FastAPI):
    """Documents the 422 body the API returns (``ValidationProblem``, see ``problem.py``)
    in place of FastAPI's default ``HTTPValidationError``, for every route that can fail validation,
    every problem response under the content type the API sends it with (``application/problem+json``)
    with its schema (``Problem``), the codes a problem can carry (``ErrorCode``), and who may call each
    operation (``bearerAuth``, and ``apiKeyAuth`` where this application takes keys)."""

    takes_keys = False  # set by build_fastapi

    def openapi(self) -> dict[str, Any]:
        if not self.openapi_schema:
            document = _document_problem_schema(_document_validation_problems(super().openapi()))
            document = _document_error_codes(_document_problem_media_types(_document_event_streams(document)))
            document = _document_security(document, self.routes)
            self.openapi_schema = _document_keys(document, self.routes) if self.takes_keys else document
        return self.openapi_schema


def _declares_requirement(dependant: Dependant) -> bool:
    return any(isinstance(d.call, Requires) or _declares_requirement(d) for d in dependant.dependencies)


def _document_security(document: dict[str, Any], routes: Sequence[Any]) -> dict[str, Any]:
    """An operation whose route declares what authorizes it (``requires``, which the route manifest ties to
    authentication: TEN-02) needs a session token; every other one is open, and says so with an empty list. Derived
    from the routes, so a route declares its access once."""
    protected = {
        (method.lower(), context.path_format)
        for context in iter_route_contexts(routes)
        # The route as included, so a requirement added where its router is included counts too.
        if isinstance(context.original_route, APIRoute)
        and context.dependant is not None
        and _declares_requirement(context.dependant)
        for method in context.methods or ()
    }
    for path, item in document.get("paths", {}).items():
        for method, operation in item.items():
            operation["security"] = [{BEARER_AUTH: []}] if (method, path) in protected else []
    if protected:
        document.setdefault("components", {})["securitySchemes"] = {BEARER_AUTH: dict(_BEARER_SCHEME)}
    return document


def _document_keys(document: dict[str, Any], routes: Sequence[Any]) -> dict[str, Any]:
    """Says which operations also take a key (``admit_key``): each that declares a ``Permission``, with that name, and
    each that answers a key about itself. A key is a second way to sign in, so the requirement gains an alternative and
    loses none; and such an operation can answer what a key brings, 401, 403 and 429."""
    taking = {
        (method.lower(), context.path_format): scopes
        for context in iter_route_contexts(routes)
        if isinstance(context.original_route, APIRoute)
        and context.dependant is not None
        and (scopes := _key_scopes(context.dependant)) is not None
        for method in context.methods or ()
    }
    if not taking:
        return document
    for path, item in document.get("paths", {}).items():
        for method, operation in item.items():
            if (scopes := taking.get((method, path))) is None:
                continue
            operation["security"].append({API_KEY_AUTH: scopes})
            for status in (401, 403, 429):
                operation["responses"].setdefault(str(status), _problem_response(status))
            operation["responses"] = dict(sorted(operation["responses"].items()))
    document["components"]["securitySchemes"][API_KEY_AUTH] = dict(_API_KEY_SCHEME)
    document["info"]["description"] = f"{document['info']['description']}\n\n{_KEY_DESCRIPTION}"
    return document


def _key_scopes(dependant: Dependant) -> list[str] | None:
    """The scopes a key needs on a route that declares ``dependant``; None when the route takes none."""
    declared = requirements_of(dependant.dependencies)
    if len(declared) != 1:
        return None
    if declared[0].answers_keys:
        return []
    requirement = declared[0].requirement
    return [requirement.name] if isinstance(requirement, Permission) else None


def _problem_response(status: int) -> dict[str, Any]:
    """What ``errors(status)`` documents, for an operation whose route declares no such error itself."""
    return {"description": HTTPStatus(status).phrase, **errors(status)[status]}


def _document_event_streams(document: dict[str, Any]) -> dict[str, Any]:
    """The schema of an event stream is that of the JSON in each event's ``data:`` line (``tests/openapi_contract.py``
    reads it so). FastAPI says ``"type": "string"`` beside it, which a reference to the schema cannot have, and it
    gives a route's errors the media type of its answer, which an error never has."""
    for path_item in document.get("paths", {}).values():
        for operation in path_item.values():
            for status, response in operation.get("responses", {}).items():
                content = response.get("content", {})
                if "text/event-stream" not in content:
                    continue
                if status[:1] in "45":
                    content["application/json"] = content.pop("text/event-stream")
                schema = content.get("text/event-stream", content.get("application/json", {})).get("schema", {})
                if "$ref" in schema:
                    schema.pop("type", None)
    return document


_PROBLEM_SCHEMAS = {f"{_SCHEMAS}Problem", f"{_SCHEMAS}ValidationProblem"}


def _document_problem_media_types(document: dict[str, Any]) -> dict[str, Any]:
    """FastAPI documents an error model as application/json; the API sends it as application/problem+json (API-02)."""
    for path_item in document.get("paths", {}).values():
        for operation in path_item.values():
            for status, response in operation.get("responses", {}).items():
                content = response.get("content", {})
                if (
                    status[:1] in "45"
                    and content.get("application/json", {}).get("schema", {}).get("$ref") in _PROBLEM_SCHEMAS
                ):
                    response["content"] = {"application/problem+json": content["application/json"]}
    return document


def _document_error_codes(document: dict[str, Any]) -> dict[str, Any]:
    """A problem's ``code`` is one of the codes the API answers with, so a client can tell outcomes apart by
    name and a typo in a comparison does not compile. The list grows as modules declare errors."""
    schemas = document.get("components", {}).get("schemas", {})
    if "Problem" not in schemas:
        return document
    schemas["ErrorCode"] = {
        "type": "string",
        "enum": error_codes(),
        "title": "ErrorCode",
        "description": "What went wrong, stable and machine-readable. A new code may be added within /api/v1: "
        "treat a code you do not know by the response's status.",
    }
    schemas["Problem"]["properties"]["code"] = {"$ref": f"{_SCHEMAS}ErrorCode"}
    if "ValidationProblem" in schemas:
        schemas["ValidationProblem"]["properties"]["code"] = {"type": "string", "const": VALIDATION_FAILED}
    document["components"]["schemas"] = dict(sorted(schemas.items()))
    return document


def _document_problem_schema(document: dict[str, Any]) -> dict[str, Any]:
    """Adds ``Problem`` where a response names it: ``errors`` gives no response model, so FastAPI adds no schema."""
    referenced = any(
        media.get("schema", {}).get("$ref") == PROBLEM_REF
        for path_item in document.get("paths", {}).values()
        for operation in path_item.values()
        for response in operation.get("responses", {}).values()
        for media in response.get("content", {}).values()
    )
    if referenced:
        schemas = document.setdefault("components", {}).setdefault("schemas", {})
        definition = Problem.model_json_schema(ref_template=f"{_SCHEMAS}{{model}}", mode="serialization")
        schemas.update(definition.pop("$defs", {}), Problem=definition)
    return document


def _document_validation_problems(document: dict[str, Any]) -> dict[str, Any]:
    default = {"$ref": f"{_SCHEMAS}HTTPValidationError"}
    responses = [
        operation["responses"]["422"]
        for path_item in document.get("paths", {}).values()
        for operation in path_item.values()
        if operation.get("responses", {}).get("422", {}).get("content", {}).get("application/json", {}).get("schema")
        == default
    ]
    if not responses:
        return document
    for response in responses:
        response["content"] = {"application/json": {"schema": {"$ref": f"{_SCHEMAS}ValidationProblem"}}}
    schemas = document["components"]["schemas"]
    for unused in ("HTTPValidationError", "ValidationError"):  # FastAPI's, referenced only by its default 422
        schemas.pop(unused, None)
    definition = ValidationProblem.model_json_schema(ref_template=f"{_SCHEMAS}{{model}}", mode="serialization")
    schemas.update(definition.pop("$defs", {}), ValidationProblem=definition)
    document["components"]["schemas"] = dict(sorted(schemas.items()))
    return document


def build_fastapi(
    *,
    settings: CoreSettings,
    title: str,
    routers: Sequence[APIRouter],
    dependencies: Sequence[Any] = (),
    inner_middleware: Sequence[Middleware] = (),
    worker_threads: int,
    on_shutdown: Callable[[], None] = lambda: None,
    flush_telemetry: Callable[[float], None] | None = None,
    takes_keys: bool = False,
    # pack:files:start
    upload_limits: dict[str, int] | None = None,
    # pack:files:end
) -> FastAPI:
    """``inner_middleware`` wraps the routes, inside the platform middleware (request
    context, CORS, the 500 problem, body-size limit), in Starlette's order: the first entry is the outermost.

    ``flush_telemetry(seconds)`` sends the telemetry queued in the background; the request
    context middleware calls it after the response of a request that queued some.

    ``takes_keys`` says that something issues keys (``app.kernel.access_keys``), so the document says which
    operations take one."""

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        # Sync dependencies and handlers run on AnyIO's default thread limiter.
        # Set it explicitly: the database bounds its waiting threads against it.
        anyio.to_thread.current_default_thread_limiter().total_tokens = worker_threads
        yield
        on_shutdown()

    app = _Application(
        title=title,
        version=API_VERSION,
        description=_DESCRIPTION,
        license_info=_LICENSE,
        # The handler's name, such as ``list_projects``: a name a generated client or tool can use, and one that
        # stays when a path changes. FastAPI only warns about a duplicate; tests/integration/test_document_metadata.py
        # refuses one.
        generate_unique_id_function=lambda route: route.name,
        docs_url=None,
        redoc_url=None,
        openapi_url=None if settings.app_env is AppEnv.PRODUCTION else f"{API_PREFIX}/openapi.json",
        lifespan=lifespan,
        dependencies=list(dependencies),
        # A path is matched exactly, so one with a trailing slash is unknown: the 404 problem. FastAPI's default
        # answered an empty 307 to the path without it, built with the scheme the server saw (http behind a proxy that
        # ends TLS). This router is the only one that could redirect: an included router only matches and dispatches.
        redirect_slashes=False,
    )

    app.takes_keys = takes_keys
    install_error_handlers(app)
    for router in routers:
        app.include_router(router, prefix=API_PREFIX)

    for cls, args, kwargs in reversed(inner_middleware):
        app.add_middleware(cls, *args, **kwargs)
    # Inside CORS, so the 413 it sends itself for a declared length carries the CORS headers, as the one the app
    # sends for a streamed body does (SEC-09). CORS reads headers only: no body is read before the limit applies.
    app.add_middleware(
        BodySizeLimitMiddleware,
        max_bytes=settings.max_request_body_bytes,
        too_large=payload_too_large_response,
        # pack:files:start
        uploads={f"{API_PREFIX}{path}": limit for path, limit in (upload_limits or {}).items()},
        # pack:files:end
    )
    # Directly inside CORS, so the 500 for an exception no handler answered carries the CORS headers of any other
    # response, and an origin that may read the API's errors reads that one too (API-02, API-04).
    app.add_middleware(UnhandledExceptionMiddleware)
    # Browsers reach the API same-origin through the web app's rewrites; CORS
    # is limited to the configured app origin for direct calls (API-04).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.app_base_url.rstrip("/")],
        allow_methods=["GET", "POST", "PUT", "DELETE"],  # every method a route takes (tests hold it)
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Request-ID"],
        # A browser hides any other response header from a cross-origin caller: the request ID to report an error
        # with, the wait a 429 or a 503 asks for, and the mark of a replayed write.
        expose_headers=["Idempotent-Replayed", "Retry-After", "X-Request-ID"],
        allow_credentials=False,
        max_age=600,
    )
    app.add_middleware(RequestContextMiddleware, flush_telemetry=flush_telemetry)  # outermost: wraps every response
    return app


def bearer_token(authorization: str) -> str | None:
    """The token from an ``Authorization: Bearer`` header. Cookies are never accepted (API-04)."""
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()
