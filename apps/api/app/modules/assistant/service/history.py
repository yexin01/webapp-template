"""The earlier turns of a conversation as the model is sent them, and the addresses they showed (design §9).

The newest turns that fit are sent, and the oldest are dropped first. A tool's result is never sent without its call,
nor a call without its result.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import replace
from itertools import islice

from app.modules.assistant.domain import (
    HISTORY_CHARS,
    MAX_REPLAYED_ADDRESSES,
    REPLAYED_USER_CHARS,
    STORED_RESULT_CHARS,
    Call,
    ErrorCode,
    MessageRole,
    Part,
    Result,
    StoredMessage,
    Text,
)
from app.modules.assistant.domain.addresses import Addresses, written_by_user
from app.modules.assistant.service.prompt import HeldResult
from app.modules.llm.api import Message, Role, TextPart, ToolCall, ToolResult

# What every provider accepts as a tool's name; a model may have asked for one that no tool has.
_NOT_IN_A_NAME = re.compile(r"[^a-zA-Z0-9_-]")
# Said for an answer that ended after its tools' results, so that those and the next question never share one turn of
# the user (some providers refuse it), and the model knows what happened.
_INTERRUPTED = "(This answer was interrupted.)"


def build_history(messages: Sequence[StoredMessage], budget: int = HISTORY_CHARS) -> list[Message]:
    """``messages``, oldest first and ending with the question to answer, as turns that fit in ``budget``
    characters. The question itself is sent however long it is.

    A turn that the model or its provider declined is left out whole, its question and its results too: sent again it
    would be declined again, and with it every later question of the conversation."""
    turns: list[list[Message]] = []
    ids = _Ids()
    for stored in messages:
        if stored.role is MessageRole.USER:
            turns.append([Message.user(stored.text)])
        elif turns:  # an answer whose question is not in the window is dropped
            if stored.error_code == ErrorCode.REFUSED:
                turns.pop()
            else:
                turns[-1].extend(_replayed(stored.parts, ids))
    sizes = [sum(_size(message) for message in turn) for turn in turns]
    while len(turns) > 1 and sum(sizes) > budget:
        turns.pop(0)
        sizes.pop(0)
    return _merged([message for turn in turns for message in turn])


def shortened(messages: Sequence[Message]) -> list[Message]:
    """``messages`` with each long tool result cut, for a model that says the conversation is too long. None keeps what
    its provider sent (``raw``), which is bound to every earlier message as it was sent."""
    return [
        Message(message.role, tuple(_cut(part) for part in without_blank_text(message.parts))) for message in messages
    ]


def without_blank_text(parts: Sequence[TextPart | ToolCall | ToolResult]) -> list[TextPart | ToolCall | ToolResult]:
    """``parts`` without the texts of only white space: a turn rebuilt from its parts goes without them, since a
    provider may refuse such a block."""
    return [part for part in parts if not isinstance(part, TextPart) or part.text.strip()]


def addresses_from(messages: Sequence[StoredMessage], opens_of: Callable[[str], str | None]) -> Addresses:
    """What the conversation has shown and what the model wrote in it, read in the order it happened, so that a
    result teaches here what it taught then. ``opens_of`` names the argument a tool opens, if any.

    Of the addresses shown, only the newest are read (``MAX_REPLAYED_ADDRESSES``, ``REPLAYED_USER_CHARS``): an older one
    can be opened once it is written again (AST-05)."""
    shown = _newest_shown(messages)
    addresses = Addresses()
    for at, message in enumerate(messages):
        if message.role is MessageRole.USER:
            addresses.learn_written(shown.get((at, 0), ()))
            continue
        for index, part in enumerate(message.parts):
            if isinstance(part, Call):
                opens = opens_of(part.name)
                addresses.note_arguments({name: value for name, value in part.arguments.items() if name != opens})
            elif isinstance(part, Result):
                addresses.learn_again(shown.get((at, index), ()))
    return addresses


def _newest_shown(messages: Sequence[StoredMessage]) -> dict[tuple[int, int], Sequence[str]]:
    """The newest addresses that were shown, by the message and the part that showed them."""
    shown: dict[tuple[int, int], Sequence[str]] = {}
    left, user_chars = MAX_REPLAYED_ADDRESSES, REPLAYED_USER_CHARS
    for at in reversed(range(len(messages))):
        message = messages[at]
        if message.role is MessageRole.USER:
            if len(message.text) > user_chars:
                user_chars = 0  # whole messages only: a cut one would hold an address nobody wrote
                continue
            user_chars -= len(message.text)
            shown[at, 0] = found = list(islice(written_by_user(message.text), left))
            left -= len(found)
            continue
        for index in reversed(range(len(message.parts))):
            part = message.parts[index]
            if isinstance(part, Result):
                every = part.also + part.links  # what was shown is kept longest
                shown[at, index] = links = every[max(0, len(every) - left) :]
                left -= len(links)
    return shown


class _Ids:
    """Call IDs of the history's own, unique in it: a provider may repeat its IDs from one answer to the next."""

    def __init__(self) -> None:
        self._last = 0

    def next(self) -> str:
        self._last += 1
        return f"h{self._last:08d}"


def _replayed(parts: Sequence[Part], ids: _Ids) -> list[Message]:
    answered = {part.call_id for part in parts if isinstance(part, Result)}
    new_ids: dict[str, str] = {}
    out: list[Message] = []
    said: list[TextPart | ToolCall] = []
    results: list[HeldResult] = []

    def flush() -> None:
        if said:
            out.append(Message(Role.ASSISTANT, tuple(said)))
            said.clear()
        if results:
            out.append(Message(Role.USER, tuple(results)))
            results.clear()

    for part in parts:
        if isinstance(part, Result):
            if (call_id := new_ids.pop(part.call_id, None)) is not None:
                results.append(HeldResult(call_id, _safe(part.name), part.content, part.is_error, part.untrusted))
            continue
        if results:
            flush()
        if isinstance(part, Text) and part.text.strip():  # a provider may refuse a blank block
            said.append(TextPart(part.text))
        elif isinstance(part, Call) and part.call_id in answered:
            new_ids[part.call_id] = ids.next()
            said.append(ToolCall(new_ids[part.call_id], _safe(part.name), part.arguments))
    flush()
    if out and out[-1].role is Role.USER:
        out.append(Message(Role.ASSISTANT, (TextPart(_INTERRUPTED),)))
    return out


def _safe(name: str) -> str:
    return _NOT_IN_A_NAME.sub("_", name)[:64] or "tool"


def _size(message: Message) -> int:
    total = 0
    for part in message.parts:
        if isinstance(part, TextPart):
            total += len(part.text)
        elif isinstance(part, ToolCall):
            total += len(json.dumps(dict(part.arguments), default=str))
        else:
            total += len(part.content)
    return total


def _cut(part: TextPart | ToolCall | ToolResult) -> TextPart | ToolCall | ToolResult:
    if isinstance(part, ToolResult) and len(part.content) > STORED_RESULT_CHARS:
        return replace(part, content=part.content[:STORED_RESULT_CHARS] + "\n[cut]")
    return part


def _merged(messages: Sequence[Message]) -> list[Message]:
    """Messages of one role that follow each other, as one: providers expect the roles to take turns."""
    merged: list[Message] = []
    for message in messages:
        if merged and merged[-1].role is message.role:
            merged[-1] = Message(message.role, merged[-1].parts + message.parts)
        else:
            merged.append(message)
    return merged
