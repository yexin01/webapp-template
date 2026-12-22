"""Rules every tool for the assistant keeps (``app.kernel.model_tools``).

What it returns, the message of an error included, repeats none of its arguments (AST-05). The assistant may let the
model open an address that a result contains, so an argument that came back would teach it an address the model
composed. Nor do the titles of its documents, which the user is shown with the answer (AST-10).

What it returns, given the most its module can hold, is no longer than the assistant keeps of a result: the assistant
cuts a longer one, and what stands past the cut is lost, without the model being able to ask for it.

Call them for each tool from the module's ``test_<pack>_model_tools.py``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import unquote

from pydantic import BaseModel

from app.kernel.errors import DomainError
from app.kernel.model_tools import ModelTool
from app.kernel.tenancy import TenantContext
from app.kernel.text import visible
from app.modules.assistant.domain import MAX_RESULT_CHARS  # the number is the assistant's, and so is this file

# No result holds it by chance, and it survives any change of letters' case and percent-encoding.
MARKER = "echomarker7q4"


def _is_free_text(field: Mapping[str, Any]) -> bool:
    """A string the model may write anything into: not one of fixed choices, and not of a format such as a UUID."""
    return field.get("type") == "string" and not field.keys() & {"enum", "const", "format"}


def _marked(field: Mapping[str, Any]) -> Any:
    """A value holding the marker, for a field of free text or a list of it; None for any other."""
    for choice in field.get("anyOf", [field]):
        if _is_free_text(choice):
            return MARKER
        if choice.get("type") == "array" and _is_free_text(choice.get("items", {})):
            return [MARKER]
    return None


def assert_never_repeats_arguments(
    tool: ModelTool, ctx: TenantContext, arguments: Mapping[str, Any] | None = None
) -> None:
    """Run ``tool`` as ``ctx`` with a marker in every argument of free text, and fail if what it returns, or the message
    of the error it raises for the model, holds the marker.

    ``arguments`` gives the values the other fields need, and those of a field of free text with a form of its own (an
    address), which must hold ``MARKER`` too: ``{"url": f"https://{MARKER}.example/{MARKER}"}``.
    """
    given = dict(arguments or {})
    for name, field in tool.input.model_json_schema().get("properties", {}).items():
        marked = _marked(field)
        if marked is None:
            continue
        given.setdefault(name, marked)
        assert MARKER in str(given[name]), f"the value of {name!r} must hold the marker {MARKER!r}"
    try:
        value = tool.run(ctx, tool.input.model_validate(given))
        returned = value.model_dump_json() if isinstance(value, BaseModel) else str(value)
        if tool.documents is not None:
            returned += "\n" + "\n".join(tool.documents(value))
    except DomainError as error:
        returned = error.public_message
    assert MARKER not in unquote(returned).casefold(), f"{tool.name} repeats an argument: {returned[:500]}"


def assert_result_is_kept_whole(tool: ModelTool, ctx: TenantContext, arguments: Mapping[str, Any] | None = None) -> str:
    """Run ``tool`` as ``ctx`` and fail if the assistant would cut what it returns. Call it once the module holds the
    longest things it can, in characters that take two places in JSON (a quotation mark, a line end).

    The result, as the assistant passes it on, so that a test can look at it.
    """
    value = tool.run(ctx, tool.input.model_validate(arguments or {}))
    returned = visible(value.model_dump_json() if isinstance(value, BaseModel) else str(value))
    assert len(returned) <= MAX_RESULT_CHARS, f"{tool.name} returns {len(returned)} characters: {returned[:500]}"
    return returned
