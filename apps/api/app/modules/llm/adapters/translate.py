"""What the chat adapters translate alike: text that arrives in pieces, the arguments of a tool call, token counts,
and JSON schemas for the providers that accept only part of the language.

A provider's answer is data from outside (design R5): every value is taken only as the type it should be, and what is
missing or of another type counts as empty rather than failing the request.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from app.modules.llm.domain import ToolChoice

# ------------------------------------------------------------------------------------------------ values from outside


def as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def as_str(value: Any) -> str:
    return value if isinstance(value, str) else ""


def tokens(value: Any) -> int:
    """A token count, or 0 for anything that is none (a provider leaves usage out of some streams)."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


# ---------------------------------------------------------------------------------------------------------------- text


def whole_characters(text: str) -> str:
    """``text`` with the halves of a surrogate pair put together, and a half that has no other one replaced by
    U+FFFD: a string that can always be written as UTF-8."""
    return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


def cleaned(value: Any) -> Any:
    """``value`` (JSON data) with every string made of whole characters, so that it can be stored and sent."""
    if isinstance(value, str):
        return whole_characters(value)
    if isinstance(value, dict):
        return {cleaned(key): cleaned(item) for key, item in value.items()}
    if isinstance(value, list):
        return [cleaned(item) for item in value]
    return value


class Text:
    """The words of an answer that arrive in pieces.

    A provider may split a character into two escaped halves, one at the end of a piece and one at the start of the
    next: the first half waits for the second, so that every piece passed on can be written."""

    def __init__(self) -> None:
        self._passed: list[str] = []
        self._held = ""

    def add(self, piece: str) -> str:
        """What can be passed on now; empty while only half a character has arrived."""
        piece, self._held = self._held + piece, ""
        if piece and "\ud800" <= piece[-1] <= "\udbff":
            piece, self._held = piece[:-1], piece[-1]
        piece = whole_characters(piece)
        self._passed.append(piece)
        return piece

    def end(self) -> str:
        """What was still waiting once the answer is over."""
        held, self._held = whole_characters(self._held), ""
        self._passed.append(held)
        return held

    @property
    def value(self) -> str:
        return "".join(self._passed)


class Growing:
    """Strings in JSON objects that arrive in pieces, each joined once, at the end. Adding a piece to what has come so
    far would copy all of it for every piece, and an answer comes in as many pieces as a provider likes."""

    def __init__(self) -> None:
        self._held: dict[tuple[int, str], tuple[dict[str, Any], list[str]]] = {}

    def add(self, target: dict[str, Any], key: str, piece: str) -> None:
        """``piece`` goes after what ``target[key]`` holds; ``target[key]`` has it once ``join`` ran."""
        held = self._held.get((id(target), key))
        if held is None:  # the object is held, so that no other can take its ``id``
            held = self._held[id(target), key] = (target, [as_str(target.get(key))])
        held[1].append(piece)

    def join(self) -> None:
        for (_, key), (target, pieces) in self._held.items():
            if isinstance(target.get(key, ""), str):  # else an object has taken the string's place
                target[key] = "".join(pieces)


# ------------------------------------------------------------------------------------------------------ tool arguments


def _not_json(constant: str) -> None:
    raise ValueError(f"{constant} is not JSON")


def tool_arguments(raw: Any, *, cut: bool) -> tuple[dict[str, Any], bool]:
    """``(arguments, malformed)`` of a call whose arguments are a JSON text or an object.

    Anything but a JSON object is malformed (LLM-12): nothing is guessed. No arguments at all is a call that takes
    none, unless ``cut`` says the answer stopped at its token limit, where they may only be missing.
    """
    value = raw
    if isinstance(raw, str):
        text = whole_characters(raw).strip()
        if not text:
            return {}, cut
        try:
            value = json.loads(text, parse_constant=_not_json)
        except (ValueError, RecursionError):
            return {}, True
    elif raw is None:
        return {}, cut
    if not isinstance(value, dict):
        return {}, True
    return cleaned(value), False


# ------------------------------------------------------------------------------------------------------------- schemas


def json_words(schema: Mapping[str, Any]) -> str:
    """The structured output asked for in words, for a model or a schema the provider's own mode cannot take."""
    return (
        "Answer with only a JSON object, without any other text, that fits this JSON Schema:\n"
        f"{json.dumps(schema, ensure_ascii=False)}"
    )


CALL_A_TOOL = "Answer by calling one of the tools."


def forced_tool(choice: ToolChoice, without: frozenset[str]) -> tuple[ToolChoice, frozenset[str], str | None]:
    """The tool choice to send; what the request then carries that a model may refuse; and, where this model refused
    a forced choice, the words that ask for a tool instead."""
    if choice is not ToolChoice.REQUIRED:
        return choice, frozenset(), None
    if "tool_choice" in without:
        return ToolChoice.AUTO, frozenset(), CALL_A_TOOL
    return choice, frozenset({"tool_choice"}), None


# Keywords OpenAI's strict mode does not take; ``default`` and ``discriminator`` are not in its subset either.
_NOT_STRICT = frozenset(
    {"allOf", "oneOf", "not", "if", "then", "else", "dependentRequired", "dependentSchemas", "patternProperties"}
    | {"default", "discriminator", "prefixItems"}
)
# Where a schema holds other schemas: under a name, as one value, or as a list.
_NAMED = ("properties", "$defs", "definitions")
_LISTED = ("anyOf", "allOf", "oneOf", "prefixItems")


def _is_object(node: Mapping[str, Any]) -> bool:
    kind = node.get("type")
    return kind == "object" or (isinstance(kind, list) and "object" in kind) or "properties" in node


def _holds_anything(node: Mapping[str, Any]) -> bool:
    """A map, or an object whose fields nothing names (pydantic's ``dict[str, Any]``): closed, as the providers'
    strict modes take objects, the model could only answer ``{}``."""
    if node.get("additionalProperties", False) is not False:
        return True
    return not any(key in node for key in ("properties", "$ref", "anyOf", "oneOf", "allOf"))


def strict_schema(schema: Mapping[str, Any]) -> dict[str, Any] | None:
    """``schema`` closed with ``additionalProperties: false``, if OpenAI's strict mode accepts it: an object at the
    root, every property required, no map or free-form object, and no keyword outside its subset. A ``$ref`` is left
    by itself: strict mode takes nothing beside it. None if it does not accept the schema, and then it is sent as it
    is, for the model to follow as well as it can (the answer is validated here either way)."""
    if schema.get("type") != "object" or "anyOf" in schema or "$ref" in schema:
        return None

    def closed(node: Any) -> Any:
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return {"$ref": node["$ref"]}
        if _NOT_STRICT & node.keys():
            raise LookupError
        out = dict(node)
        for key in _NAMED:
            if key in out:
                out[key] = {name: closed(child) for name, child in as_dict(out[key]).items()}
        for key in ("anyOf", "items"):
            if key in out:
                child = out[key]
                out[key] = [closed(item) for item in child] if isinstance(child, list) else closed(child)
        if _is_object(out):
            if _holds_anything(out):
                raise LookupError
            if set(as_dict(out.get("properties"))) - set(as_list(out.get("required"))):
                raise LookupError
            out["additionalProperties"] = False
        return out

    try:
        result: dict[str, Any] = closed(dict(schema))
    except LookupError:
        return None
    return result


# What Anthropic's structured output refuses; what it says goes into the description, where the model reads it.
_ANTHROPIC_LIMITS = (
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "maxItems",
    "uniqueItems",
    "minProperties",
    "maxProperties",
    "minLength",
    "maxLength",
)


def anthropic_schema(schema: Mapping[str, Any]) -> dict[str, Any] | None:
    """``schema`` as Anthropic's structured output takes it: objects closed, limits it cannot enforce moved into the
    description, ``oneOf`` as ``anyOf``. None for what it cannot express at all (maps and free-form objects, ``not``, a
    schema that contains itself), which is then asked for in words."""

    def adapted(node: Any, seen: frozenset[str]) -> Any:
        if not isinstance(node, dict):
            return node
        if "not" in node or "patternProperties" in node:
            raise LookupError
        out = {
            key: value
            for key, value in node.items()
            if key not in _ANTHROPIC_LIMITS and key not in ("discriminator", "nullable") and not key.startswith("x-")
        }
        if "$ref" in out:
            name = str(out["$ref"])
            if name in seen:
                raise LookupError
            adapted(_referred(schema, name), seen | {name})
        if "oneOf" in out:
            out["anyOf"] = out.pop("oneOf")
        notes = [f"{key}: {node[key]}" for key in _ANTHROPIC_LIMITS if key in node]
        if "minItems" in out and out["minItems"] not in (0, 1):
            notes.append(f"minItems: {out.pop('minItems')}")
        if notes:
            out["description"] = " ".join(filter(None, [as_str(out.get("description")), f"({', '.join(notes)})"]))
        for key in _NAMED:
            if key in out:
                out[key] = {name: adapted(child, seen) for name, child in as_dict(out[key]).items()}
        if "items" in out:
            out["items"] = adapted(out["items"], seen)
        for key in _LISTED:
            if key in out:
                out[key] = [adapted(child, seen) for child in as_list(out[key])]
        if _is_object(out):
            if _holds_anything(out):
                raise LookupError
            out["additionalProperties"] = False
        return out

    try:
        result: dict[str, Any] = adapted(dict(schema), frozenset())
    except LookupError:
        return None
    return result


def _referred(root: Mapping[str, Any], reference: str) -> Any:
    """What a ``#/…`` reference points to; a reference elsewhere cannot be followed."""
    node: Any = root
    if not reference.startswith("#/"):
        raise LookupError
    for key in reference.removeprefix("#/").split("/"):
        node = as_dict(node).get(key)
        if node is None:
            raise LookupError
    return node
