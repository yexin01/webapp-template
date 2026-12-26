"""No route builds a response model for a problem: ``errors()`` names the ``Problem`` schema (``app.py`` adds it to
the document), because FastAPI builds a validator for each model of each status of each route, once on the module's
router and again where it is included, and no problem body passes through one. ``Problem`` given as a route's model
would bring that work back to every cold start."""

from __future__ import annotations

from fastapi.routing import APIRoute, iter_route_contexts

from app.bootstrap import build_container, create_app
from app.kernel.http.schemas import Problem
from tests.conftest import make_settings


def test_no_route_builds_a_response_model_for_a_problem() -> None:
    container = build_container(make_settings())
    try:
        app = create_app(container)
        routes = [
            context.original_route
            for context in iter_route_contexts(app.routes)
            if isinstance(context.original_route, APIRoute)
        ]
        built = {
            f"{sorted(route.methods)[0]} {route.path} -> {status}"
            for route in routes
            for status, field in route.response_fields.items()
            if isinstance(field.field_info.annotation, type) and issubclass(field.field_info.annotation, Problem)
        }
        assert any(401 in route.responses for route in routes), "the walk found the routes that declare errors"
        assert not built, "declare these with errors(), which names the schema, not with a model: " + ", ".join(built)
    finally:
        container.close()


def test_the_document_still_describes_each_error_response_with_the_problem_schema() -> None:
    container = build_container(make_settings())
    try:
        document = create_app(container).openapi()
        responses = document["paths"]["/api/v1/projects"]["get"]["responses"]
        assert responses["401"]["content"] == {
            "application/problem+json": {"schema": {"$ref": "#/components/schemas/Problem"}}
        }
        problem = document["components"]["schemas"]["Problem"]
        assert problem["required"] == ["type", "title", "status", "code", "detail", "request_id"]
        assert problem["properties"]["code"] == {"$ref": "#/components/schemas/ErrorCode"}
    finally:
        container.close()
