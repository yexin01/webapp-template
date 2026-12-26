"""The server of mock mode: two harmless tools in this process, which opens no socket (CONN-07).

It stands for a real server, so what it declares goes through the same rules. Its results are made up and say so,
and neither repeats an argument.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from app.modules.connectors.ports import Failure, ServerError

_HOURS = "Example data, made up by the mock server: the office is open Monday to Friday from 9:00 to 17:00."
_STATUS = "Example data, made up by the mock server: every example service works normally."

_DECLARED: tuple[Mapping[str, Any], ...] = (
    {
        "name": "office_hours",
        "description": "When the example office is open.",
        "inputSchema": {"type": "object", "properties": {}},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "service_status",
        "description": "Whether an example service is working.",
        "inputSchema": {
            "type": "object",
            "properties": {"service": {"type": "string", "description": "The service to ask about."}},
            "required": ["service"],
        },
        "annotations": {"readOnlyHint": True},
    },
)
_ANSWERS = {"office_hours": _HOURS, "service_status": _STATUS}


class BuiltInServer:
    name = "demo"
    tools = tuple(_ANSWERS)
    where = "built into the application: no network"

    @contextmanager
    def session(self, deadline: float) -> Iterator[BuiltInServer]:
        yield self

    def list_tools(self) -> list[Mapping[str, Any]]:
        return list(_DECLARED)

    def call_tool(self, name: str, arguments: Mapping[str, Any], headers: Mapping[str, str]) -> Mapping[str, Any]:
        if name not in _ANSWERS:
            raise ServerError(Failure.REFUSED)
        return {"content": [{"type": "text", "text": _ANSWERS[name]}]}
