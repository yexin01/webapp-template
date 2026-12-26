"""Response models shared by every module. Module-specific models live in each
module's ``routes.py``. Together they form the public API contract, and the
generated OpenAPI document is the frontend's source of truth (DEC-007)."""

from __future__ import annotations

import copy
from typing import Any, Literal

from pydantic import BaseModel, Field

# Handed on to the routes, which take both from here.
from app.kernel.strict_input import MAX_VALIDATION_ERRORS as MAX_VALIDATION_ERRORS
from app.kernel.strict_input import StrictInput as StrictInput


class Problem(BaseModel):
    type: str
    title: str
    status: int
    code: str
    detail: str
    request_id: str | None


class FieldError(BaseModel):
    loc: list[str]
    msg: str
    type: str


def _without_default(schema: dict[str, Any]) -> None:
    # Generated clients treat a property with a default as always present.
    schema.pop("default", None)


class ValidationProblem(Problem):
    """The 422 body: which fields are invalid, at most 20 of them (submitted values are never echoed)."""

    errors: list[FieldError]
    # Present, and true, only when more errors were found than are listed.
    errors_truncated: bool = Field(default=False, json_schema_extra=_without_default)


class Health(BaseModel):
    status: Literal["ok"]


class Readiness(BaseModel):
    status: Literal["ready", "not_ready"]
    checks: dict[str, Literal["ok", "unavailable"]]


class WebhookAck(BaseModel):
    received: Literal[True]
    status: str


# The headers a problem of a status always carries (problem.py sets them), declared so a client can rely on them.
# A challenge is a plain string: a deployment may add parameters to it.
_PROBLEM_HEADERS: dict[int, dict[str, object]] = {
    401: {
        "WWW-Authenticate": {
            "description": "The authentication scheme to use: `Bearer`.",
            "required": True,
            "schema": {"type": "string"},
        }
    },
    429: {
        "Retry-After": {
            "description": "How many seconds to wait before trying again.",
            "required": True,
            "schema": {"type": "integer", "minimum": 1},
        }
    },
}


# Where the document keeps ``Problem``; ``app.py`` puts it there.
PROBLEM_REF = "#/components/schemas/Problem"


def errors(*statuses: int) -> dict[int | str, dict[str, object]]:
    """OpenAPI ``responses`` entries for problem-details errors, with the headers some statuses always carry.

    Each names the schema of ``Problem`` instead of giving it as the response's ``model``. No error body is validated by
    a model (``problem.py`` sends them), and FastAPI builds a validator for each model of each status of each route,
    twice over (on the module's router and again where that router is included): a tenth of a cold start.
    """
    responses: dict[int | str, dict[str, object]] = {}
    for status in statuses:
        responses[status] = {"content": {"application/problem+json": {"schema": {"$ref": PROBLEM_REF}}}}
        if status in _PROBLEM_HEADERS:
            responses[status]["headers"] = copy.deepcopy(_PROBLEM_HEADERS[status])  # FastAPI keeps it by reference
    return responses
