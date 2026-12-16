"""RFC 9457 problem-details error contract (API-02).

Responses carry a stable ``code`` and the request ID. They never include
stack traces, SQL, submitted values, or raw vendor messages.
"""

from __future__ import annotations

import logging
from http import HTTPMethod, HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.routing import Match

from app.kernel.errors import (
    AuthenticationError,
    DomainError,
    InvalidRequestError,
    NotConfiguredError,
    NotFoundError,
    ProviderRejectedError,
    RateLimitedError,
)
from app.kernel.http.schemas import MAX_VALIDATION_ERRORS
from app.kernel.infrastructure.observability import report_server_error
from app.kernel.request_context import request_id_var

logger = logging.getLogger(__name__)

PROBLEM_MEDIA_TYPE = "application/problem+json"

# A problem's title: the reason phrase of its status (RFC 9457 §4.2.1, type about:blank). Written here, not taken from
# Python's HTTPStatus, whose phrases change with its version (3.13 renamed 413 and 422): RFC 9110's for every 4xx and
# 5xx it defines (418 is reserved: §15.5.19), and for the other 4xx a DomainError may declare, RFC 6585's (428, 429,
# 431), RFC 4918's (423, 424), RFC 8470's (425) and RFC 7725's (451).
REASON_PHRASES: dict[int, str] = {
    400: "Bad Request",
    401: "Unauthorized",
    402: "Payment Required",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
    406: "Not Acceptable",
    407: "Proxy Authentication Required",
    408: "Request Timeout",
    409: "Conflict",
    410: "Gone",
    411: "Length Required",
    412: "Precondition Failed",
    413: "Content Too Large",
    414: "URI Too Long",
    415: "Unsupported Media Type",
    416: "Range Not Satisfiable",
    417: "Expectation Failed",
    421: "Misdirected Request",
    422: "Unprocessable Content",
    423: "Locked",
    424: "Failed Dependency",
    425: "Too Early",
    426: "Upgrade Required",
    428: "Precondition Required",
    429: "Too Many Requests",
    431: "Request Header Fields Too Large",
    451: "Unavailable For Legal Reasons",
    500: "Internal Server Error",
    501: "Not Implemented",
    502: "Bad Gateway",
    503: "Service Unavailable",
    504: "Gateway Timeout",
    505: "HTTP Version Not Supported",
}
# Any other 4xx or 5xx (418, or a code no standard defines): the name RFC 9110 gives its class (§15.5, §15.6).
_CLASS_TITLES = {4: "Client Error", 5: "Server Error"}

# The codes the platform answers with itself. Every other code is the ``code`` of a DomainError class.
VALIDATION_FAILED = "VALIDATION_FAILED"
PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
METHOD_NOT_ALLOWED = "METHOD_NOT_ALLOWED"
INTERNAL_ERROR = DomainError.code
# Any other framework status. None is expected; the code keeps such a response a problem all the same.
HTTP_ERROR = "HTTP_ERROR"
# The framework raises 400 only for a body it could not read (JSON it read but could not parse is a 422).
_FRAMEWORK_CODES = {400: InvalidRequestError.code, 404: NotFoundError.code, 405: METHOD_NOT_ALLOWED}
_FRAMEWORK_DETAILS = {400: "The request body could not be read."}
PLATFORM_CODES = frozenset(
    {VALIDATION_FAILED, PAYLOAD_TOO_LARGE, INTERNAL_ERROR, HTTP_ERROR, *_FRAMEWORK_CODES.values()}
)


def error_codes() -> list[str]:
    """Every ``code`` a problem can carry: the platform's, and those of the DomainError classes the application
    defines (``app.*``; a class a test defines is left out). The classes are the ones loaded when this is called,
    which is when the OpenAPI document is built: a module that declares an error lists its code with no edit
    here (API-07)."""
    codes = set(PLATFORM_CODES)
    pending = DomainError.__subclasses__()
    while pending:
        cls = pending.pop()
        pending += cls.__subclasses__()
        if cls.__module__.startswith("app."):
            codes.add(cls.code)
    return sorted(codes)


class PayloadTooLargeError(StarletteHTTPException):
    """Raised by the body-size middleware while the body is being read.

    An ``HTTPException``, so FastAPI's body parsing re-raises it as is instead
    of turning it into a generic ``400``.
    """

    def __init__(self) -> None:
        super().__init__(status_code=413)


def _title(status: int) -> str:
    """The status's reason phrase, else its class's name. A status that is not an error has neither: it raises here, and
    the request ends as the 500 problem."""
    return REASON_PHRASES.get(status) or _CLASS_TITLES[status // 100]


def _description(status: int) -> str:
    """Python's description of the status, empty for one ``HTTPStatus`` does not know (499, 599), which is titled with
    its class all the same."""
    try:
        return HTTPStatus(status).description
    except ValueError:
        return ""


def problem(
    status: int,
    code: str,
    detail: str,
    *,
    headers: dict[str, str] | None = None,
    extra: dict[str, Any] | None = None,
) -> JSONResponse:
    body: dict[str, Any] = {
        "type": "about:blank",
        "title": _title(status),
        "status": status,
        "code": code,
        "detail": detail,
        "request_id": request_id_var.get(),
    }
    if extra:
        body.update(extra)
    return JSONResponse(body, status_code=status, headers=headers, media_type=PROBLEM_MEDIA_TYPE)


def _allowed_methods(request: Request) -> list[str]:
    """Every method that some route serves at the request's path.

    Starlette's 405 names only the methods of the first route whose path
    matches, but a path often has one route per method.
    """
    routes = request.app.router.routes
    allowed = []
    for method in HTTPMethod:
        # A copy, with FastAPI's routing state of its own: matching records state in the scope.
        probe = {**request.scope, "method": method.value, "fastapi": {}}
        if any(route.matches(probe)[0] is Match.FULL for route in routes):
            allowed.append(method.value)
    return allowed


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(DomainError)
    async def _domain(_request: Request, exc: DomainError) -> JSONResponse:
        status = exc.status
        headers: dict[str, str] = {}
        if isinstance(exc, RateLimitedError):
            headers["Retry-After"] = str(exc.retry_after_seconds)
        if isinstance(exc, AuthenticationError):
            headers["WWW-Authenticate"] = "Bearer"
        if status >= 500:
            cause = type(exc.__cause__).__name__ if exc.__cause__ is not None else None
            logger.warning("dependency_or_configuration_error", extra={"code": exc.code, "cause_type": cause})
            # Expected, so a warning: the public Clerk webhook answers NOT_CONFIGURED while its secret is unset.
            # A key the provider rejects is not waiting to be set: an operator has to act, so that is an error.
            unset = isinstance(exc, NotConfiguredError) and not isinstance(exc, ProviderRejectedError)
            report_server_error(exc, level="warning" if unset else "error")
        return problem(status, exc.code, exc.public_message, headers=headers or None)

    @app.exception_handler(RequestValidationError)
    async def _validation(_request: Request, exc: RequestValidationError) -> JSONResponse:
        # Field locations and messages only; submitted values are never echoed.
        found = exc.errors()
        errors = [
            {
                "loc": [str(p) for p in err.get("loc", ())],
                "msg": str(err.get("msg", "")),
                "type": str(err.get("type", "")),
            }
            for err in found[:MAX_VALIDATION_ERRORS]
        ]
        extra: dict[str, Any] = {"errors": errors}
        if len(found) > MAX_VALIDATION_ERRORS:
            extra["errors_truncated"] = True
        return problem(422, VALIDATION_FAILED, "The request body or parameters are invalid.", extra=extra)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = _FRAMEWORK_CODES.get(exc.status_code, HTTP_ERROR)
        detail = _FRAMEWORK_DETAILS.get(exc.status_code) or _description(exc.status_code) or _title(exc.status_code)
        headers = dict(exc.headers) if exc.headers else {}  # set by the framework, never from the request
        if exc.status_code == 405 and (allowed := _allowed_methods(request)):
            headers["Allow"] = ", ".join(allowed)  # RFC 9110 §15.5.6
        return problem(exc.status_code, code, detail, headers=headers or None)

    @app.exception_handler(PayloadTooLargeError)
    async def _too_large(_request: Request, _exc: PayloadTooLargeError) -> JSONResponse:
        return payload_too_large_response()

    @app.exception_handler(Exception)
    async def _unhandled(_request: Request, exc: Exception) -> JSONResponse:
        # Last resort only: UnhandledExceptionMiddleware (inside CORS), then
        # RequestContextMiddleware, handle unhandled exceptions first, inside
        # the request context. ERROR-level logs are forwarded to error
        # reporting with redaction.
        logger.error("unhandled_exception", exc_info=exc)
        return internal_error_response()


def internal_error_response() -> JSONResponse:
    return problem(500, INTERNAL_ERROR, "An unexpected error occurred.")


def payload_too_large_response() -> JSONResponse:
    """The one 413 (SEC-09): the body-size middleware sends it for a declared length, the handler above for a body
    refused while it is read."""
    return problem(413, PAYLOAD_TOO_LARGE, "The request body is too large.")
