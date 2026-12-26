"""What a module offers to the assistant: the tools its model may call (design R6, T-28, T-29).

A module contributes ``ModelTool`` objects next to its routers, from its ``tools.py``. Like a route, each tool declares
exactly one requirement (TEN-02): a ``Permission`` its domain registers, or an ``Access`` kind. The assistant offers a
tool only to a caller who meets it, and runs it with that caller's own ``TenantContext``, so the module's use case
still decides through ``authorize()``: a tool can do nothing its user could not do.

Two declarations keep text from outside from steering what the assistant does:

- ``untrusted`` marks a result that holds text someone else wrote (a web page, a file, another member's project name).
  The assistant hands it to the model as data, inside a wrapper that says so. It is true unless the tool says
  otherwise, so that forgetting it is the safe mistake: say ``untrusted=False`` only for a result that holds nothing
  anyone wrote (the time).
- ``opens`` names the argument that is an address the tool will request. A model that a page has talked into it could
  put what it read into such an address and so send it out; the assistant therefore accepts only an address the user
  wrote or an earlier result contained.

Tools only read. One that changes something needs the user's confirmation, which the assistant does not have.

A tool whose result comes from documents says which, with ``documents``: from what ``run`` returned, their titles, best
first, so that the user sees them with the answer (AST-10). They are plain text that someone else may have written, so
whoever shows one shows it as text; the assistant cleans each and keeps only so many. They are not sent to the model
again. A tool whose result has no document leaves ``documents`` out, and so does one that returns a list to choose from:
a list is not where an answer came from.

A tool's result never repeats an argument, in the message of an error either: "Nothing was found.", never "Nothing was
found for <query>.". What a result contains, the assistant may let the model open, so an argument that came back would
teach it an address the model composed (AST-05, T-29). ``tests/model_tool_rules.py`` checks a tool for it. A tool that
cannot promise this, because another system writes its result, says ``teaches_addresses=False`` instead: then nothing
is learned from what it returns, so no address in it can be opened, and none is listed as one it returned.

Most tools are known when the application starts. A ``ModelToolSource`` gives those that are not: another system says
what they are, so they are asked for at the start of each run. Such a tool tells the model what arguments it takes with
``parameters``, and its ``input`` only bounds what is passed on.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from app.kernel.authorization import Access, Permission
from app.kernel.strict_input import StrictInput
from app.kernel.tenancy import TenantContext

# The strictest of the model providers' rules for a function's name.
_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
# The most characters of JSON that one result of a tool holds: no call then fills a model's context, and it is under
# what the assistant keeps of a result (20,000), where a longer one would be cut and lose its end.
MAX_RESULT_CHARACTERS = 18_000


def fitting[Item: BaseModel](result: BaseModel, items: Iterable[Item]) -> list[Item]:
    """The first of ``items`` that ``result``, which holds none of them yet, has room for within
    ``MAX_RESULT_CHARACTERS`` of JSON, each whole. ``items`` is read no further than the first that does not fit."""
    size = len(result.model_dump_json())
    kept: list[Item] = []
    for item in items:
        size += len(item.model_dump_json()) + 1  # and the comma before it
        if size > MAX_RESULT_CHARACTERS:
            break
        kept.append(item)
    return kept


@dataclass(frozen=True)
class ModelTool:
    """One read-only operation the assistant's model may call.

    ``description`` is written for the model: what the tool returns and when to use it. ``label`` is what the user
    sees while it runs ("Search the web"). ``run(ctx, args)`` takes a validated ``input`` and calls the same use case
    as the module's route; what it raises as a ``DomainError`` reaches the model as the tool's error, with its public
    message.
    """

    name: str
    label: str
    description: str
    input: type[StrictInput]
    requirement: Permission | Access
    run: Callable[[TenantContext, Any], BaseModel | str]
    untrusted: bool = True
    opens: str | None = None
    documents: Callable[[Any], Sequence[str]] | None = None
    # The JSON schema of an object that the model is told the arguments are, when that is not ``input``'s own.
    parameters: Mapping[str, Any] | None = None
    # False for a tool whose result may repeat its arguments (the rule above).
    teaches_addresses: bool = True

    def schema(self) -> dict[str, Any]:
        """The arguments as the model is told of them."""
        return self.input.model_json_schema() if self.parameters is None else dict(self.parameters)


# The tools of one run that are not known when the application starts. The assistant asks it with the caller and the
# seconds the run still has; it returns what that caller may be offered, waits no longer than that, and raises nothing
# for what another system did: a run goes on with the tools it has. A tool it returns never takes the name of one of
# the application's own.
ModelToolSource = Callable[[TenantContext, float], Sequence[ModelTool]]


def model_tool_problems(tools: Sequence[ModelTool]) -> list[str]:
    """What is wrong with a set of tools, one line per problem; empty when they may be offered.

    Whether a ``Permission`` is one a module registers is checked by the composition root, as for a route
    (``app.bootstrap.registered_permissions``)."""
    problems: list[str] = []
    seen: set[str] = set()
    for tool in tools:
        where = f"model tool {tool.name!r}"
        if not _NAME.fullmatch(tool.name):
            problems.append(f"{where}: a name is lower case, starts with a letter, and has at most 64 characters")
        if tool.name in seen:
            problems.append(f"{where}: another tool has the same name")
        seen.add(tool.name)
        if not tool.label.strip() or not tool.description.strip():
            problems.append(f"{where}: needs a label and a description")
        if not (isinstance(tool.input, type) and issubclass(tool.input, StrictInput)):
            problems.append(f"{where}: its input must be a StrictInput model")
        elif tool.opens is not None:
            field = tool.input.model_fields.get(tool.opens)
            if field is None or field.annotation is not str:
                problems.append(f"{where}: opens names {tool.opens!r}, which is not a string argument of its input")
        if tool.parameters is not None:
            if tool.parameters.get("type") != "object":
                problems.append(f"{where}: parameters is the JSON schema of an object")
            if tool.opens is not None:
                problems.append(f"{where}: opens names an argument of its input, which parameters replaces")
        if tool.documents is not None and not callable(tool.documents):
            problems.append(f"{where}: documents is a function of the result, not {tool.documents!r}")
        if tool.requirement is Access.OPERATOR:
            problems.append(f"{where}: operator operations are not offered to the assistant")
        elif not isinstance(tool.requirement, Permission | Access):
            problems.append(f"{where}: declares {tool.requirement!r}, not a Permission or an Access kind")
    return problems


def validate_model_tools(tools: Sequence[ModelTool]) -> None:
    """Refuse to start with a tool that ``model_tool_problems`` reports."""
    if problems := model_tool_problems(tools):
        raise ValueError("invalid model tools: " + "; ".join(problems))
