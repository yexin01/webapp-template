"""The one gate every tool call of a run goes through (AST-03, AST-05).

A call runs when its tool is one this caller is offered, its arguments validate, the caller is still allowed, and
the address it opens, if it opens one, was shown by the user or an earlier result. What it returns is cut, and what
goes wrong is told to the model without anything internal.
"""

from __future__ import annotations

import json
import logging
import traceback
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import PurePath
from typing import Any

from pydantic import BaseModel, ValidationError

from app.kernel.authorization import Access, Permission, is_allowed
from app.kernel.errors import DomainError
from app.kernel.model_tools import ModelTool
from app.kernel.tenancy import ContextKind, TenantContext
from app.kernel.text import visible
from app.modules.assistant.domain import (
    MAX_FAILURES_OF_A_CALL,
    MAX_RESULT_CHARS,
    MAX_SOURCES,
    MAX_STORED_LINKS,
    NOTE_RESULT_CUT,
    Result,
    document_titles,
)
from app.modules.assistant.domain.addresses import Addresses, found_in, opened
from app.modules.llm.api import ToolCall

logger = logging.getLogger(__name__)

NOT_A_TOOL = "There is no tool of this name."
NOT_JSON = "The arguments were not a JSON object."
NOT_SHOWN = (
    "Only an address that the user wrote, or that an earlier result contained, can be opened; "
    "one from long ago has to be written again."
)
TOO_MANY_OPENED = "No more addresses can be opened in this answer."
TOOL_FAILED = "The tool failed."
NO_MORE_TOOLS = "Not run: a call failed again and again, so no more tools run in this answer."


class RunGoneError(Exception):
    """The conversation is gone, or the caller may no longer use the assistant: the run ends."""


def offered_to(tool: ModelTool, ctx: TenantContext) -> bool:
    """Whether the caller meets the tool's requirement, so that the model is told of it."""
    if isinstance(tool.requirement, Permission):
        return is_allowed(ctx, tool.requirement)
    if ctx.scopes is not None:
        return False  # a key reaches nothing that no permission names, whatever asks on its behalf
    if tool.requirement is Access.OWN_ACCOUNT:
        return ctx.kind is ContextKind.PERSONAL
    return ctx.kind is ContextKind.ORGANIZATION


@dataclass(frozen=True)
class Outcome:
    result: Result  # ``content`` as the model gets it, before it is wrapped
    sources: tuple[str, ...] = ()


class ToolGate:
    """The calls of one run.

    ``check`` is asked before a tool runs, with its requirement: it returns the context the tool gets, raises
    ``RunGoneError`` when the run has to end, and ``ForbiddenError`` when the caller lost the permission since the run
    began. At most ``max_opens`` addresses are opened, since which of the addresses on a page is opened says a little to
    its owner.
    """

    def __init__(
        self,
        ctx: TenantContext,
        offered: Mapping[str, ModelTool],
        addresses: Addresses,
        max_opens: int,
        check: Callable[[Permission | Access], TenantContext],
    ) -> None:
        self._ctx = ctx
        self._offered = offered
        self._addresses = addresses
        self._opens_left = max_opens
        self._check = check
        self._failures: dict[tuple[str, str], int] = {}
        self.exhausted = False

    def label(self, name: str) -> str:
        tool = self._offered.get(name)
        return "Unknown tool" if tool is None else tool.label

    def run(self, call: ToolCall) -> Outcome:
        if self.exhausted:
            return Outcome(self._refused(call, NO_MORE_TOOLS))
        outcome = self._run(call)
        if outcome.result.is_error:
            key = (call.name, json.dumps(call.arguments, sort_keys=True, default=str))
            self._failures[key] = self._failures.get(key, 0) + 1
            self.exhausted = self._failures[key] >= MAX_FAILURES_OF_A_CALL
        return outcome

    def refused(self, call: ToolCall, reason: str) -> Outcome:
        """A call that is not run at all, answered with why."""
        self._addresses.note_arguments(call.arguments)
        return Outcome(self._refused(call, reason))

    def _run(self, call: ToolCall) -> Outcome:
        tool = self._offered.get(call.name)
        # What the model wrote, before anything can come back. Not the address a tool opens: the tool gets the
        # spelling it was shown in, so the model's reaches nobody.
        opens = None if tool is None else tool.opens
        self._addresses.note_arguments({name: value for name, value in call.arguments.items() if name != opens})
        if tool is None:
            return Outcome(self._refused(call, NOT_A_TOOL))
        if call.malformed:
            return Outcome(self._refused(call, NOT_JSON, tool))
        try:
            args = tool.input.model_validate(call.arguments)
        except ValidationError as error:
            return Outcome(self._refused(call, _invalid(error), tool))
        try:
            ctx = self._check(tool.requirement)
            if tool.opens is not None:
                args = self._opened(tool, tool.opens, args, call)
                if isinstance(args, str):
                    return Outcome(self._refused(call, args, tool))
            return self._returned(call, tool, tool.run(ctx, args))  # a result that cannot be written fails here
        except RunGoneError:
            raise
        except DomainError as error:
            return Outcome(self._refused(call, error.public_message, tool))
        except Exception as error:  # noqa: BLE001 - the model hears that the tool failed, and the run goes on
            _log_failure(tool.name, error)
            return Outcome(self._refused(call, TOOL_FAILED, tool))

    def _opened(self, tool: ModelTool, opens: str, args: Any, call: ToolCall) -> Any:
        """``args`` with the address in the spelling it was shown in, or why it is not opened."""
        if not self._opens_left:
            return TOO_MANY_OPENED
        spelled = self._addresses.match(getattr(args, opens))
        if spelled is None:
            return NOT_SHOWN
        self._opens_left -= 1
        return tool.input.model_validate({**call.arguments, opens: spelled})

    def _returned(self, call: ToolCall, tool: ModelTool, value: BaseModel | str) -> Outcome:
        # Whatever the tool did, nothing that hides or reorders text goes on to the model or the database.
        content = visible(value.model_dump_json() if isinstance(value, BaseModel) else str(value))
        # Before anything is learned from the result: a tool that cannot say its documents failed.
        documents = () if tool.documents is None else document_titles(tool.documents(value))
        # Before the cut, so that an address cut through is not read as another one. A tool that cannot promise that
        # its result repeats no argument teaches nothing, and no address of it is listed as one it returned.
        found = found_in(content, end=MAX_RESULT_CHARS, most=MAX_STORED_LINKS) if tool.teaches_addresses else ()
        learned = self._addresses.learn_from_result(found)
        shown = {opened(url) for url in found}
        links = tuple(url for url in learned if url in shown)
        also = tuple(url for url in learned if url not in shown)[:MAX_STORED_LINKS]
        if len(content) > MAX_RESULT_CHARS:
            content = content[:MAX_RESULT_CHARS] + NOTE_RESULT_CUT.format(limit=MAX_RESULT_CHARS)
        result = Result(
            call.id, tool.name, content, untrusted=tool.untrusted, links=links, documents=documents, also=also
        )
        return Outcome(result, links[:MAX_SOURCES])

    def _refused(self, call: ToolCall, why: str, tool: ModelTool | None = None) -> Result:
        untrusted = tool is not None and tool.untrusted
        return Result(call.id, call.name, visible(why), is_error=True, untrusted=untrusted)


def _invalid(error: ValidationError) -> str:
    """At most ten problems, each its place and message, without the values, which the model wrote itself."""
    problems = (f"{'.'.join(map(str, e['loc'])) or 'the arguments'}: {e['msg']}" for e in error.errors()[:10])
    return "The arguments are not valid. " + "; ".join(problems)


def _log_failure(tool: str, error: Exception) -> None:
    """The tool, the kind of error and where it was raised: never its message or a traceback, which may hold an
    argument or a result (AST-09)."""
    frames = traceback.extract_tb(error.__traceback__)
    where = f"{PurePath(frames[-1].filename).name}:{frames[-1].lineno}" if frames else ""
    logger.warning("assistant_tool_failed", extra={"tool": tool, "error_type": type(error).__name__, "at": where})
