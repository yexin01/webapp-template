"""The operations guide lists every event the API logs, by its name, and none that nothing writes (docs/operations.md,
"Log events"): it is what an operator searches the logs and sets alerts by. It holds in an app that keeps some of the
packs too, whose guide has only their events.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
SOURCES = [*sorted((REPO / "apps/api/app").rglob("*.py")), REPO / "apps/api/index.py"]
LEVELS = {"debug", "info", "warning", "error", "exception", "critical", "log"}
EVENT = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)+|request")  # and not the "%s" of a command's own output


def calls() -> Iterator[ast.Call]:
    for path in SOURCES:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call):
                yield node


def logs(function: ast.expr) -> bool:
    """Whether this is ``logger.warning``, ``self._log.info``, ``errors_logger.error`` and the like."""
    if not (isinstance(function, ast.Attribute) and function.attr in LEVELS):
        return False
    owner = function.value
    name = owner.id if isinstance(owner, ast.Name) else owner.attr if isinstance(owner, ast.Attribute) else ""
    return name.endswith(("log", "logger"))


def logged() -> set[str]:
    """The events named where they are logged, or handed by name to a gate that logs its timeouts."""
    found: set[str] = set()
    for call in calls():
        named = [keyword.value for keyword in call.keywords if keyword.arg == "timeout_event"]
        if logs(call.func):
            assert isinstance(call.func, ast.Attribute)
            named += call.args[1:2] if call.func.attr == "log" else call.args[:1]
        found |= {node.value for node in named if isinstance(node, ast.Constant) and EVENT.fullmatch(str(node.value))}
    return found


def written() -> tuple[set[str], list[re.Pattern[str]]]:
    """Every string that a call of the code is given, and the form of those it puts together there."""
    whole: set[str] = set()
    forms: list[re.Pattern[str]] = []
    for call in calls():
        for node in call.args + [keyword.value for keyword in call.keywords]:
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                whole.add(node.value)
            elif isinstance(node, ast.JoinedStr):
                parts = [
                    re.escape(str(part.value)) if isinstance(part, ast.Constant) else "[a-z]+" for part in node.values
                ]
                forms.append(re.compile("".join(parts)))
    return whole, [form for form in forms if form.pattern.startswith("[a-z]+_")]


def listed() -> set[str]:
    guide = (REPO / "docs/operations.md").read_text(encoding="utf-8")
    table = guide.split("\n## Log events\n")[1].split("\n## ")[0]
    return set(re.findall(r"^\| `([a-z0-9_]+)` \|", table, re.MULTILINE))


def test_the_guide_lists_every_event_the_api_logs() -> None:
    events = logged()
    assert {"request", "job_failed"} <= events, "the calls that log are not found any more"
    assert sorted(events - listed()) == [], "add a row for each to docs/operations.md, under Log events"


def test_the_guide_lists_no_event_that_nothing_writes() -> None:
    whole, forms = written()
    unknown = {event for event in listed() - whole if not any(form.fullmatch(event) for form in forms)}
    assert sorted(unknown) == [], "docs/operations.md, under Log events, names what no call of the API is given"
