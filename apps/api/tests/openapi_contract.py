"""The committed OpenAPI document (packages/contracts/openapi.json) as a checker of what the API sends.

DEC-007 makes that document the frontend's source of truth, so a response is right only if the document
says it can happen: its status is declared for the operation, its content type is the declared one, and its
body validates against the declared schema, and it carries the headers declared required, each matching its
schema. Standard library only: the validator below understands exactly
the keywords the document uses and raises for any other, so a new keyword cannot be silently ignored.

Test code only. ``Recorder`` is an ASGI middleware that the test harness puts around every app it builds;
``tests/conftest.py`` checks everything it saw when the session ends. The check also runs the other way at the end of
a full run (``Contract.coverage``): every (operation, status) pair the document declares was answered by some test,
apart from the pairs ``STATUS_EXEMPTIONS`` lists with a reason.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

CONTRACT_PATH = Path(__file__).resolve().parents[3] / "packages" / "contracts" / "openapi.json"
MAX_BODY_BYTES = 1_000_000

# A declared response of an operation: (method, path template, status key as the document writes it: "404", "4XX" or
# "default"). The reverse check compares the pairs the tests answered with the pairs the document declares.
Pair = tuple[str, str, str]

# Declared pairs that no test has to answer, each with the reason. Empty: every declared pair is answered by a test.
# Prefer a test that answers a pair (tests/integration/test_contract_conformance.py drives each status class across
# every operation that declares it), and remove a declaration that no code path can answer from the route's
# errors(...). An entry with no reason exempts nothing, and it fails the run, as does one that the document no longer
# declares or that a test answers after all.
STATUS_EXEMPTIONS: dict[Pair, str] = {}

# Statuses the platform answers outside any operation's own logic: the body-size limit and the
# last-resort handler. They are not declared per operation, but their bodies are still a Problem.
PLATFORM_STATUSES = {413, 500}
PROBLEM = "#/components/schemas/Problem"
PROBLEM_MEDIA_TYPE = "application/problem+json"
# A stream of server-sent events: the document's schema is that of the JSON in each event's ``data:``.
EVENT_STREAM = "text/event-stream"

VALIDATING = {"$ref", "type", "properties", "required", "additionalProperties", "items", "enum", "const", "anyOf"}
STRING_RULES = {"format", "minLength", "maxLength"}
NUMBER_RULES = {"minimum"}
ANNOTATIONS = {"title", "description", "default", "examples", "example", "deprecated", "readOnly", "writeOnly"}
HEADER_KEYWORDS = {"description", "required", "schema"}


class UnsupportedSchemaError(AssertionError):
    """The document uses a keyword the checker does not understand: teach it before trusting a pass."""


def _type_matches(value: Any, name: str) -> bool:
    match name:
        case "string":
            return isinstance(value, str)
        case "integer":
            return isinstance(value, int) and not isinstance(value, bool)
        case "number":
            return isinstance(value, int | float) and not isinstance(value, bool)
        case "boolean":
            return isinstance(value, bool)
        case "null":
            return value is None
        case "array":
            return isinstance(value, list)
        case "object":
            return isinstance(value, dict)
    raise UnsupportedSchemaError(f"type {name!r}")


def _same(left: Any, right: Any) -> bool:
    return type(left) is type(right) and left == right


def _describe(value: Any) -> str:
    return "null" if value is None else type(value).__name__


def _format_problem(name: str, value: str) -> str | None:
    try:
        if name == "uuid":
            uuid.UUID(value)
        elif name == "date":
            if date.fromisoformat(value).isoformat() != value:  # it also reads forms the format does not allow
                return "not a valid date"
        elif name == "date-time":
            if datetime.fromisoformat(value).tzinfo is None:
                return "a date-time needs a UTC offset"
        else:
            raise UnsupportedSchemaError(f"format {name!r}")
    except ValueError:
        return f"not a valid {name}"
    return None


def validate(schema: dict[str, Any], value: Any, document: dict[str, Any], path: str = "$") -> list[str]:
    """What is wrong with ``value`` under ``schema``, one line each; empty when it conforms.

    An object with declared properties is closed unless the schema says otherwise: a field the document does
    not name is as much a contract breach as a missing one, because clients are generated from the document.
    """
    errors: list[str] = []
    if "$ref" in schema:
        target: Any = document
        for part in schema["$ref"].removeprefix("#/").split("/"):
            target = target[part.replace("~1", "/").replace("~0", "~")]
        errors += validate(target, value, document, path)
    unknown = set(schema) - VALIDATING - STRING_RULES - NUMBER_RULES - ANNOTATIONS
    if unknown:
        raise UnsupportedSchemaError(
            f"{path}: keyword(s) {sorted(unknown)} are not understood by tests/openapi_contract.py"
        )

    if "anyOf" in schema:
        failures = [validate(branch, value, document, path) for branch in schema["anyOf"]]
        if all(failures):
            errors.append(
                f"{path}: matches none of {len(failures)} alternatives ({'; '.join(sorted({e for f in failures for e in f}))[:300]})"
            )
    if "const" in schema and not _same(value, schema["const"]):
        errors.append(f"{path}: must be {schema['const']!r}")
    if "enum" in schema and not any(_same(value, option) for option in schema["enum"]):
        errors.append(f"{path}: {value!r} is not one of {schema['enum']}")
    if "type" in schema:
        names = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_type_matches(value, name) for name in names):
            return [*errors, f"{path}: expected {' or '.join(names)}, got {_describe(value)}"]

    if isinstance(value, dict):
        properties = schema.get("properties", {})
        errors += [
            f"{path}: missing required property {name!r}" for name in schema.get("required", []) if name not in value
        ]
        for name, child in properties.items():
            if name in value:
                errors += validate(child, value[name], document, f"{path}.{name}")
        extra = schema.get("additionalProperties", not properties)
        for name in value.keys() - properties.keys():
            if extra is False:
                errors.append(f"{path}: the document does not declare property {name!r}")
            elif isinstance(extra, dict):
                errors += validate(extra, value[name], document, f"{path}.{name}")
    elif isinstance(value, list) and "items" in schema:
        for index, item in enumerate(value):
            errors += validate(schema["items"], item, document, f"{path}[{index}]")
    elif isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            errors.append(f"{path}: shorter than {schema['minLength']}")
        if len(value) > schema.get("maxLength", len(value)):
            errors.append(f"{path}: longer than {schema['maxLength']}")
        if "format" in schema and (problem := _format_problem(schema["format"], value)):
            errors.append(f"{path}: {problem}")
    elif isinstance(value, int | float) and not isinstance(value, bool):
        if value < schema.get("minimum", value):
            errors.append(f"{path}: less than {schema['minimum']}")
    return errors


def _header_value(name: str, value: str, schema: dict[str, Any]) -> Any:
    """A header is text: an integer schema takes the ASCII digits of a non-negative integer, as Retry-After."""
    kind = schema.get("type")
    if kind == "integer":
        return int(value) if re.fullmatch(r"[0-9]+", value) else value
    if kind != "string":
        raise UnsupportedSchemaError(f"header {name}: type {kind!r} is not understood by tests/openapi_contract.py")
    return value


@dataclass(frozen=True)
class Record:
    method: str
    path: str
    status: int
    content_type: str
    body: bytes
    # Names in lower case. A record made without them has none, so a required header is then missing.
    headers: dict[str, str] = field(default_factory=dict, hash=False)


@dataclass(frozen=True)
class Operation:
    method: str
    template: str
    spec: dict[str, Any]
    pattern: re.Pattern[str]

    @property
    def literal_length(self) -> int:
        return len(re.sub(r"\{[^}]+\}", "", self.template))


class Contract:
    def __init__(self, document: dict[str, Any] | None = None) -> None:
        self.document: dict[str, Any] = document if document is not None else json.loads(CONTRACT_PATH.read_text())
        self.operations: list[Operation] = [
            Operation(
                method.upper(),
                template,
                spec,
                re.compile("^" + re.sub(r"\\\{[^}]+\\\}", "[^/]+", re.escape(template)) + "$"),
            )
            for template, item in self.document["paths"].items()
            for method, spec in item.items()
        ]

    def operation(self, method: str, path: str) -> Operation | None:
        """The operation a request belongs to, the most literal template when several fit."""
        found = [op for op in self.operations if op.method == method.upper() and op.pattern.match(path)]
        return max(found, key=lambda op: op.literal_length, default=None)

    def conformance(self, record: Record) -> list[str]:
        """Why a response does not match the document; empty when it does or belongs to no operation."""
        operation = self.operation(record.method, record.path)
        if operation is None:
            return []
        label = f"{operation.method} {operation.template} -> {record.status}"
        responses = operation.spec["responses"]
        declared = (
            responses.get(str(record.status)) or responses.get(f"{record.status // 100}XX") or responses.get("default")
        )
        if declared is None:
            if record.status not in PLATFORM_STATUSES:
                return [f"{label}: the document declares only {', '.join(sorted(responses))}"]
            declared = {"content": {PROBLEM_MEDIA_TYPE: {"schema": {"$ref": PROBLEM}}}}
        found = self._header_problems(declared, record.headers) + self._body_problems(declared, record)
        return [f"{label}: {problem}" for problem in found]

    def _header_problems(self, declared: dict[str, Any], headers: dict[str, str]) -> list[str]:
        problems: list[str] = []
        for name, header in sorted(declared.get("headers", {}).items()):
            unknown = set(header) - HEADER_KEYWORDS
            if unknown:
                raise UnsupportedSchemaError(
                    f"header {name}: keyword(s) {sorted(unknown)} are not understood by tests/openapi_contract.py"
                )
            value = headers.get(name.lower())
            if value is None:
                if header.get("required", False):
                    problems.append(f"the required header {name} is missing")
                continue
            schema = header.get("schema", {})
            problems += validate(schema, _header_value(name, value, schema), self.document, f"header {name}")
        return problems

    def _body_problems(self, declared: dict[str, Any], record: Record) -> list[str]:
        content = declared.get("content")
        if not content:
            return ["the document declares no body, but one was sent"] if record.body else []
        media = record.content_type.split(";")[0].strip().lower()
        if media not in content:
            return [f"sent as {media or 'no content type'}, the document declares {', '.join(sorted(content))}"]
        if media == EVENT_STREAM:
            return self._event_problems(content[media]["schema"], record.body)
        # pack:import-export:start
        if media == "text/csv":
            try:
                text = record.body.decode("utf-8")
            except UnicodeDecodeError:
                return ["the body is not UTF-8"]
            return validate(content[media]["schema"], text, self.document)
        # pack:import-export:end
        try:
            body = json.loads(record.body)
        except ValueError:
            return ["the body is not JSON"]
        return validate(content[media]["schema"], body, self.document)

    def _event_problems(self, schema: dict[str, Any], body: bytes) -> list[str]:
        problems: list[str] = []
        number = 0
        for block in body.decode("utf-8", "replace").split("\n\n"):
            # Lines end with "\n": the separators str.splitlines also knows are ordinary characters in an event.
            lines = [line for line in block.split("\n") if line and not line.startswith(":")]
            if not lines:
                continue
            number += 1
            if not all(line.startswith("data:") for line in lines):
                problems.append(f"event {number}: a line that is neither data nor a comment")
                continue
            try:
                data = json.loads("\n".join(line.removeprefix("data:").removeprefix(" ") for line in lines))
            except ValueError:
                problems.append(f"event {number}: its data is not JSON")
                continue
            problems += validate(schema, data, self.document, f"event {number}")
        return problems if number else ["the stream holds no event"]

    def check(self, records: list[Record]) -> list[str]:
        """Every distinct problem of ``records``, with how many responses had it."""
        counts: dict[str, int] = {}
        for record in records:
            for problem in self.conformance(record):
                counts[problem] = counts.get(problem, 0) + 1
        return [f"{problem} (x{count})" if count > 1 else problem for problem, count in sorted(counts.items())]

    def declared(self) -> set[Pair]:
        """Every (operation, status) pair the document declares."""
        return {(op.method, op.template, status) for op in self.operations for status in op.spec["responses"]}

    def answered(self, records: Iterable[Record]) -> set[Pair]:
        """The declared pairs that ``records`` answered: each response counts for the entry of its operation that
        ``conformance`` checks it against. A response of no operation, or of a status the operation does not declare
        (a platform 413 or 500), answers none."""
        found: set[Pair] = set()
        for record in records:
            operation = self.operation(record.method, record.path)
            if operation is None:
                continue
            responses = operation.spec["responses"]
            status = next(
                (key for key in (str(record.status), f"{record.status // 100}XX", "default") if key in responses), None
            )
            if status is not None:
                found.add((operation.method, operation.template, status))
        return found

    def coverage(self, answered: Iterable[Pair], exemptions: Mapping[Pair, str]) -> tuple[list[str], list[str]]:
        """The declared pairs that nothing answered and no exemption covers, and the exemptions that do not apply (no
        reason given: it exempts nothing; the pair is not declared; or a test answered it): each as
        ``METHOD /path -> status``, sorted."""
        declared, seen = self.declared(), set(answered)
        reasoned = {pair for pair, reason in exemptions.items() if reason.strip()}
        unanswered = sorted(declared - seen - reasoned)

        def why(pair: Pair) -> str | None:
            if pair not in reasoned:
                return "no reason given"
            if pair not in declared:
                return f"not declared ({exemptions[pair]})"
            return f"answered ({exemptions[pair]})" if pair in seen else None

        stale = [f"{_label(pair)}: {reason}" for pair in sorted(exemptions) if (reason := why(pair)) is not None]
        return [_label(pair) for pair in unanswered], stale


def _label(pair: Pair) -> str:
    method, template, status = pair
    return f"{method} {template} -> {status}"


class Recorder:
    """ASGI middleware that records every HTTP response into ``sink`` and changes nothing.

    While ``paused`` it records nothing: a test that makes a route raise an error the route cannot raise, to
    test the platform around it, is no evidence about the contract (the ``contract_exempt`` marker)."""

    paused = False

    def __init__(self, app: Any, sink: list[Record]) -> None:
        self.app = app
        self.sink = sink

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started: dict[str, Any] = {}
        chunks: list[bytes] = []

        async def capture(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                started["status"] = message["status"]
                started["headers"] = {k.decode().lower(): v.decode() for k, v in message["headers"]}
            elif message["type"] == "http.response.body" and sum(map(len, chunks)) < MAX_BODY_BYTES:
                chunks.append(message.get("body", b""))
            await send(message)

        try:
            await self.app(scope, receive, capture)
        finally:
            if started and not Recorder.paused:
                self.sink.append(
                    Record(
                        scope["method"],
                        scope["path"],
                        started["status"],
                        started["headers"].get("content-type", ""),
                        b"".join(chunks),
                        started["headers"],
                    )
                )


RECORDS: list[Record] = []
