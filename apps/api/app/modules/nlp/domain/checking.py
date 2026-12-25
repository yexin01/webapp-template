"""What of a model's answer is kept (TXT-04): an answer is checked, never trusted.

Each schema is built from the request, and the answer is checked against the request here, whatever the provider did
with the schema: only labels that were offered, exactly the fields that were asked for and each of its type, a text
that is there and whole. An answer that fails is ``Unusable``, with what is wrong in words the model can act
on: the caller asks once more with them, and then gives up.

Those words are this module's. They name a field as the request named it and never repeat what the model wrote, so
nothing of an answer travels in an error (TXT-06). Standard library and kernel only.
"""

from __future__ import annotations

import datetime
import json
import math
import re
from collections.abc import Mapping, Sequence
from typing import Any

from app.kernel.text import shown_line
from app.modules.nlp.domain.model import Field, FieldType, Label, Scalar, Value, shown

MAX_PROBLEMS = 10  # of one answer that the model is told

_NOT_AN_OBJECT = "The answer is not one JSON object. Write one JSON object and nothing before or after it."
_EMPTY = "The answer is empty."
_CUT = "The answer stopped before its end, at the limit of its length. Write it again, whole, and shorter if it can be."
_STOPPED = "The answer stopped before its end. Write it again, whole."
_DATE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")


class Unusable(Exception):  # noqa: N818 - an answer, not an error of the application
    """An answer that failed the check, with what is wrong with it. Its text as an exception says nothing of the
    answer: the problems are for the model alone."""

    def __init__(self, *problems: str) -> None:
        super().__init__("The model's answer failed the check.")
        self.problems = problems[:MAX_PROBLEMS]


# -- Text ------------------------------------------------------------------------------------------------------------


def checked_text(answer: str, *, cut: bool, stopped: bool = False, most: int | None = None) -> str:
    """A summary or a translation: without the characters that show nothing, not empty, not ``cut`` at the limit of
    its tokens nor ``stopped`` for another reason than that the model was done, and no longer than ``most`` characters
    when a length was asked for."""
    text = shown(answer)
    if not text:
        raise Unusable(_EMPTY)
    if cut:
        raise Unusable(_CUT)
    if stopped:
        raise Unusable(_STOPPED)
    if most is not None and len(text) > most:
        raise Unusable("The answer is much longer than was asked for. Write it again, as short as was asked.")
    return text


def cleaned(found: object) -> object:
    """A value of JSON with each of its texts, the keys of its objects included, as ``shown`` writes it, so that what
    a caller is handed holds no character that shows nothing (TXT-04). An object with two keys that are then the same
    is unusable, as one with a key twice is."""
    try:
        return _cleaned(found)
    except RecursionError:
        raise Unusable(_NOT_AN_OBJECT) from None


def _cleaned(found: object) -> object:
    if isinstance(found, str):
        return shown(found)
    if isinstance(found, list):
        return [_cleaned(item) for item in found]
    if isinstance(found, Mapping):
        made = {shown(key): _cleaned(value) for key, value in found.items()}
        if len(made) != len(found):
            raise Unusable(_NOT_AN_OBJECT)
        return made
    return found


# -- Labels ----------------------------------------------------------------------------------------------------------


def labels_schema(labels: Sequence[Label], multiple: bool) -> dict[str, Any]:
    """The JSON schema of a classification: the enumeration is the names that were offered."""
    name = {"type": "string", "enum": [label.name for label in labels]}
    key, rule = ("labels", {"type": "array", "items": name}) if multiple else ("label", name)
    return {"type": "object", "properties": {key: rule}, "required": [key], "additionalProperties": False}


def checked_labels(answer: str, labels: Sequence[Label], multiple: bool, *, cut: bool = False) -> tuple[str, ...]:
    """The labels the model chose, as the request wrote them and in the request's order: exactly one, or with
    ``multiple`` any number of them, none included. A name is matched without regard to case."""
    found = checked_object(answer, cut=cut)
    key = "labels" if multiple else "label"
    if set(found) != {key}:
        raise Unusable(f'The object has one key, "{key}", and no other.')
    offered = {label.name.casefold(): label.name for label in labels}
    chosen = found[key]
    if not multiple:
        name = offered.get(_folded(chosen)) if isinstance(chosen, str) else None
        if name is None:
            raise Unusable('"label" is the name of one of the labels, written exactly as the label is.')
        return (name,)
    if not isinstance(chosen, list):
        raise Unusable('"labels" is a list of names of the labels.')
    names = {offered.get(_folded(one)) if isinstance(one, str) else None for one in chosen}
    if None in names:
        raise Unusable('Every name in "labels" is the name of one of the labels, written exactly as the label is.')
    return tuple(label.name for label in labels if label.name in names)


def _folded(name: str) -> str:
    return shown_line(name).casefold()


# -- Fields ----------------------------------------------------------------------------------------------------------


def fields_schema(fields: Sequence[Field]) -> dict[str, Any]:
    """The JSON schema of an extraction: an object of exactly the fields. A field that is not required may be null,
    a list that is required has an item. A description is the request's and stays out of the schema: it reaches the
    model as data (``prompts.fields_block``)."""
    return {
        "type": "object",
        "properties": {field.name: _field_schema(field) for field in fields},
        "required": [field.name for field in fields],
        "additionalProperties": False,
    }


def _field_schema(field: Field) -> dict[str, Any]:
    one: dict[str, Any]
    match field.type:
        case FieldType.CHOICE:
            one = {"type": "string", "enum": list(field.values)}
        case FieldType.DATE:
            one = {"type": "string", "description": "A date as YYYY-MM-DD."}
        case _:
            one = {"type": field.type.value}
    if field.many:
        return {"type": "array", "items": one, "minItems": 1} if field.required else {"type": "array", "items": one}
    return one if field.required else {"anyOf": [one, {"type": "null"}]}


def checked_values(answer: str, fields: Sequence[Field], *, cut: bool = False) -> dict[str, Value]:
    """The values of the fields, in the request's order: every field is there, no other key is, and each value is of
    its field's type. A field that is not required is ``None`` where the text did not give it, and a list is empty."""
    found = checked_object(answer, cut=cut)
    problems = [f'The object lacks the key "{field.name}".' for field in fields if field.name not in found]
    more = len(found.keys() - {field.name for field in fields})
    if more:
        problems.append(f"The object has {more} more keys than there are fields. Its keys are the fields' names only.")
    values: dict[str, Value] = {}
    for field in fields:
        if field.name in found:
            try:
                values[field.name] = _value(field, found[field.name])
            except _WrongValue as wrong:
                problems.append(f'"{field.name}" {wrong}')
    if problems:
        raise Unusable(*problems)
    return values


class _WrongValue(Exception):  # noqa: N818 - one problem of an answer
    pass


def _value(field: Field, raw: object) -> Value:
    if field.many:
        items = [] if raw is None else raw
        if not isinstance(items, list):
            raise _WrongValue("is a list.")
        if field.required and not items:
            raise _WrongValue("is required: the list has at least one value from the text.")
        each = _WrongValue(f"is a list of values that are each {_A[field.type]}, none of them empty.")
        try:
            found = tuple(_one(field, item) for item in items)
        except _WrongValue:
            raise each from None
        if None in found:
            raise each
        return found  # type: ignore[return-value]  # no None is in it, and its items are of the field's one type
    value = _one(field, raw)
    if value is None and field.required:
        raise _WrongValue(f"is required: it is {_A[field.type]} from the text, not null and not empty.")
    return value


_A = {
    FieldType.STRING: "a text",
    FieldType.NUMBER: "a number",
    FieldType.INTEGER: "a whole number",
    FieldType.BOOLEAN: "true or false",
    FieldType.DATE: "a date that exists, written YYYY-MM-DD",
    FieldType.CHOICE: "one of the field's values, written exactly as it is",
}


def _one(field: Field, raw: object) -> Scalar | None:
    """One value of the field's type, or None for null and for a text that is empty."""
    if raw is None:
        return None
    wrong = _WrongValue(f"is {_A[field.type]}.")
    match field.type:
        case FieldType.BOOLEAN:
            if isinstance(raw, bool):
                return raw
        case FieldType.NUMBER:
            if isinstance(raw, int | float) and not isinstance(raw, bool) and _held(raw):
                return raw
        case FieldType.INTEGER:
            if isinstance(raw, int) and not isinstance(raw, bool) and _held(raw):
                return raw
            if isinstance(raw, float) and raw.is_integer():
                return int(raw)
        case FieldType.STRING:
            if isinstance(raw, str):
                return shown(raw) or None
        case FieldType.DATE:
            if isinstance(raw, str):
                written = raw.strip()
                if not written:
                    return None
                if (parts := _DATE.fullmatch(written)) and _exists(*map(int, parts.groups())):
                    return written
        case FieldType.CHOICE:
            if isinstance(raw, str):
                if not raw.strip():
                    return None
                for value in field.values:
                    if value.casefold() == _folded(raw):
                        return value
    raise wrong


def _held(number: float) -> bool:
    """Whether the one kind of number JSON's readers have, a double, holds ``number``. JSON sets no limit to the
    digits of a whole number and the parser reads hundreds of them as an ``int``: of one that no double holds the
    question alone raises, and a client that reads numbers as JavaScript does would be given infinity."""
    try:
        return math.isfinite(number)
    except OverflowError:
        return False


def _exists(year: int, month: int, day: int) -> bool:
    try:
        datetime.date(year, month, day)
    except ValueError:
        return False
    return True


# -- JSON ------------------------------------------------------------------------------------------------------------


def checked_object(answer: str, *, cut: bool = False) -> Mapping[str, object]:
    """The one JSON object the answer is, with or without a fence of Markdown around it. Not one with a key twice (a
    reader would see the first value, and a parser keeps the last) or with a number JSON does not have. What its
    keys and values are is for the caller to check."""
    text = _unfenced(shown(answer))
    if not text:
        raise Unusable(_EMPTY)
    if cut:
        raise Unusable(_CUT)
    try:
        found = json.loads(text, object_pairs_hook=_keys_once, parse_constant=_no_such_number)
    except (ValueError, RecursionError):
        # Not chained: the parser's error carries the whole answer.
        raise Unusable(_NOT_AN_OBJECT) from None
    if not isinstance(found, dict):
        raise Unusable(_NOT_AN_OBJECT)
    return found


def _unfenced(text: str) -> str:
    if len(text) < 6 or not (text.startswith("```") and text.endswith("```")):
        return text
    first, _, rest = text[3:-3].partition("\n")
    return rest.strip() if not first.strip() or first.strip().isalnum() else text[3:-3].strip()


def _keys_once(pairs: list[tuple[str, object]]) -> dict[str, object]:
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError("a key twice")
    return found


def _no_such_number(name: str) -> float:
    raise ValueError("not a number of JSON")
