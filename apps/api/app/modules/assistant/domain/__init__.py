"""The rules of the assistant: who may use it, what a conversation holds, what a run sends and reports, and how long
each may be (design §9, AST-01 to AST-10)."""

from __future__ import annotations

import json
import math
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any
from uuid import UUID

from app.kernel.authorization import ALL_ROLES, Permission
from app.kernel.errors import ConflictError, RateLimitedError
from app.kernel.text import one_line, shows_something, visible

ASSISTANT_USE = Permission("assistant:use", personal=True, org_roles=ALL_ROLES)

# What a message, a result and what is kept of them may hold.
MAX_MESSAGE_CHARS = 20_000
MAX_RESULT_CHARS = 20_000
STORED_RESULT_CHARS = 2_000
MAX_TITLE_CHARS = 100
MAX_SHOWN_ARGUMENTS = 200
MAX_SOURCES = 20
MAX_STORED_LINKS = 200
# The title of a document that a result came from, as the user is shown it; ``MAX_SOURCES`` of them at most (AST-10).
MAX_DOCUMENT_TITLE_CHARS = 200
# How far back the cut of a title goes so as not to part a character from the marks written after it.
_MARKS_AT_A_CUT = 32
# The history a model is sent: about 25,000 tokens of English. The latest messages only are read from the database.
HISTORY_CHARS = 100_000
HISTORY_MESSAGES = 200
# What a run reads of its conversation's past for addresses that may be opened, newest first, so that the work has a
# bound (AST-05): this many addresses of the user's messages and of results, among this many characters of the user's.
# An older one can be opened once it is written again. Every argument is read whatever these say, up to
# ``addresses.MAX_WRITTEN_WORDS``: it is what results may not teach.
MAX_REPLAYED_ADDRESSES = 1_000
REPLAYED_USER_CHARS = 200_000
# A run's bounds beyond its settings (AST-02): calls a model may ask for in one step, and the times the same call may
# fail before no more tools are offered.
MAX_CALLS_PER_STEP = 8
MAX_FAILURES_OF_A_CALL = 3
# Deeper than the input of any real tool: past it, a call's arguments are not read, stored or sent back.
MAX_ARGUMENT_DEPTH = 32
# The margin past a run's time: its stream ends this long after ASSISTANT_RUN_SECONDS, and a message still "running"
# after twice that time and this margin is one whose server died (AST-07, ``as_shown``).
INTERRUPTED_AFTER_SECONDS = 60

NOTE_RESULT_CUT = "\n[cut: the result was longer than {limit} characters]"


class MessageRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


class MessageStatus(StrEnum):
    COMPLETE = "complete"
    RUNNING = "running"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ErrorCode(StrEnum):
    """What a stored or a streamed failure says, beside the codes of the API's own errors (``Failed.code``)."""

    INTERRUPTED = "interrupted"  # the server died during the run
    TIME_UP = "time_up"
    REFUSED = "refused"  # the model or its provider declined
    MAX_TOKENS = "max_tokens"  # the answer is cut
    EMPTY_ANSWER = "empty_answer"
    UNAVAILABLE = "unavailable"  # the conversation is gone, or the caller may no longer use it
    INTERNAL = "internal_error"


@dataclass(frozen=True, slots=True)
class Text:
    text: str


@dataclass(frozen=True, slots=True)
class Call:
    """A tool the model asked for. ``label`` is what the user saw while it ran."""

    call_id: str
    name: str
    label: str
    arguments: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class Result:
    """What the call ``call_id`` returned, cut to ``STORED_RESULT_CHARS`` in storage. ``links`` are the addresses the
    whole result held, so that they stay openable after the cut, and ``also`` the other readings of the text around
    them, which may be opened too and are not shown; ``untrusted`` marks text someone else wrote. ``documents`` are the
    titles of the documents it came from (``document_titles``): for the user, not for the model."""

    call_id: str
    name: str
    content: str
    is_error: bool = False
    untrusted: bool = False
    links: tuple[str, ...] = ()
    documents: tuple[str, ...] = ()
    also: tuple[str, ...] = ()


Part = Text | Call | Result


@dataclass(frozen=True, slots=True)
class TokenUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0

    def plus(self, input_tokens: int, output_tokens: int, cached_input_tokens: int) -> TokenUsage:
        return TokenUsage(
            self.input_tokens + input_tokens,
            self.output_tokens + output_tokens,
            self.cached_input_tokens + cached_input_tokens,
        )


@dataclass(frozen=True, slots=True)
class Conversation:
    id: UUID
    user_id: UUID
    org_id: UUID | None
    title: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class StoredMessage:
    id: UUID
    conversation_id: UUID
    position: int
    role: MessageRole
    parts: tuple[Part, ...]
    status: MessageStatus
    error_code: str | None
    usage: TokenUsage
    created_at: datetime
    completed_at: datetime | None

    @property
    def text(self) -> str:
        return "".join(part.text for part in self.parts if isinstance(part, Text))


@dataclass(frozen=True, slots=True)
class Capabilities:
    """What the caller may do with the assistant in one context: its one permission, evaluated."""

    use: bool


def as_shown(message: StoredMessage, now: datetime, run_seconds: int) -> StoredMessage:
    """``message``, except that one still "running" for longer than any run can still write its end is one whose server
    died: it failed, and it blocks nothing (AST-07).

    A run looks at its time between the model's pieces, its steps and its calls. So what can be under way when the time
    is up is one call of the model or one tool; then the end is written. A call of the model is given only the time that
    is left, and a provider that falls silent can hold it for one more wait that long, so it is over within twice the
    run's time. A tool has timeouts of its own, which must not be longer than the run's time and a minute."""
    longest = timedelta(seconds=2 * run_seconds + INTERRUPTED_AFTER_SECONDS)
    if message.status is MessageStatus.RUNNING and now - message.created_at > longest:
        return replace(message, status=MessageStatus.FAILED, error_code=ErrorCode.INTERRUPTED)
    return message


# What a run reports, in order (AST-06). The routes turn each into an event of the stream.
@dataclass(frozen=True, slots=True)
class RunStarted:
    conversation_id: UUID
    user_message_id: UUID
    message_id: UUID


@dataclass(frozen=True, slots=True)
class RunText:
    text: str


@dataclass(frozen=True, slots=True)
class RunToolStarted:
    call_id: str
    name: str
    label: str
    arguments: str  # a short form, for the user


@dataclass(frozen=True, slots=True)
class RunToolFinished:
    call_id: str
    ok: bool
    sources: tuple[str, ...]
    documents: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RunCompleted:
    message: StoredMessage


@dataclass(frozen=True, slots=True)
class RunFailed:
    code: str
    message: str


RunEvent = RunStarted | RunText | RunToolStarted | RunToolFinished | RunCompleted | RunFailed


class TooManyRunsError(RateLimitedError):
    default_message = "Too many answers are being written. Try again in a moment."


class MessageAlreadySentError(ConflictError):
    default_message = "This message was already sent."


class RunInProgressError(ConflictError):
    default_message = "An answer is still being written in this conversation. Wait for it to finish."


def storable(value: Any) -> bool:
    """Whether a call's arguments can be stored and sent back: no number that JSON has none for (a model can write
    "1e999", which reads as infinity), and nothing nested past any real tool's input."""
    pending = [(value, 0)]
    while pending:
        item, depth = pending.pop()
        if isinstance(item, float) and not math.isfinite(item):
            return False
        if isinstance(item, Mapping | list | tuple):
            if depth >= MAX_ARGUMENT_DEPTH:
                return False
            pending += [(child, depth + 1) for child in (item.values() if isinstance(item, Mapping) else item)]
    return True


def visible_value(value: Any) -> Any:
    """``visible`` on every string of a JSON value, the keys of objects included: what a person reads of a call's
    arguments is what the tool got, with nothing hidden in it."""
    if isinstance(value, str):
        return visible(value)
    if isinstance(value, Mapping):
        return {visible(str(key)): visible_value(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [visible_value(item) for item in value]
    return value


_BLACK_FLAG = "\U0001f3f4"
# The tags of the three flags ``visible`` keeps, as they follow their black flag.
_FLAG_TAGS = tuple(
    "".join(chr(0xE0000 + ord(letter)) for letter in region) + "\U000e007f" for region in ("gbeng", "gbsct", "gbwls")
)
_STRAY_TAG = "\U000e0000"  # a tag that no flag holds
# Stands for a flag that was given out whole: what follows it is cleaned as what follows this letter, which begins none.
_AFTER_A_FLAG = "\u00e9"


def _is_tag(char: str) -> bool:
    return "\U000e0000" <= char <= "\U000e007f"


class VisibleStream:
    """``visible`` for a text that arrives in pieces: after each, what was given out is ``visible`` of all that came,
    however it was cut. So nothing that shows is held back: the tags of a flag go out with the last of them, and those
    of an unfinished one are taken out of any text."""

    def __init__(self) -> None:
        self._last = ""  # the last character given out, which stands for all before it
        self._tags = ""  # after a black flag: the tags that came and were not given out
        self._returned = False  # whether the last piece ended in "\r", whose "\n" may still follow

    def add(self, piece: str) -> str:
        """What of ``piece`` is to be given out."""
        if not piece:
            return ""
        if self._returned and piece.startswith("\n"):
            piece = piece[1:]
        self._returned = piece.endswith("\r")
        before = self._last + self._tags
        text = before + piece
        shown = visible(text)[len(visible(before)) :]
        if shown:
            self._last = _AFTER_A_FLAG if _is_tag(shown[-1]) else shown[-1]
        self._tags = ""
        if self._last == _BLACK_FLAG:
            tags = "".join(filter(_is_tag, text.rpartition(_BLACK_FLAG)[2]))
            # Never more than a flag's: what can no longer become one is kept as one stray tag, which says as much.
            self._tags = tags if any(flag.startswith(tags) for flag in _FLAG_TAGS) else _STRAY_TAG
        return shown


def short_arguments(arguments: Mapping[str, Any]) -> str:
    """A call's arguments in one line, short enough to show while it runs."""
    shown = json.dumps(dict(arguments), ensure_ascii=False, sort_keys=True, default=str)
    return shown if len(shown) <= MAX_SHOWN_ARGUMENTS else shown[: MAX_SHOWN_ARGUMENTS - 1] + "…"


def document_titles(titles: Iterable[str]) -> tuple[str, ...]:
    """The titles of the documents a result came from, as the user is shown them (AST-10): each on one line with nothing
    hidden in it, no blank one, the first of equal ones, ``MAX_SOURCES`` of them and ``MAX_DOCUMENT_TITLE_CHARS``
    characters each at most."""
    if isinstance(titles, str):  # a str is a Sequence[str]: each of its characters would be a title
        raise TypeError("the documents of a result are a sequence of titles, not one string")
    shown: dict[str, None] = {}
    for title in titles:
        if line := " ".join(visible(title).split()):
            shown.setdefault(_cut_title(line))
            if len(shown) == MAX_SOURCES:
                break
    return tuple(shown)


def _cut_title(line: str) -> str:
    """``line``, or its beginning and an ellipsis, cut before a character and what belongs to it: a mark, a joiner, or
    what a joiner joins."""
    if len(line) <= MAX_DOCUMENT_TITLE_CHARS:
        return line
    end = MAX_DOCUMENT_TITLE_CHARS - 1
    furthest = end - _MARKS_AT_A_CUT
    while end > furthest and (unicodedata.category(line[end]).startswith("M") or "\u200d" in line[end - 1 : end + 1]):
        end -= 1
    return line[:end].rstrip() + "…"


def title_from(text: str) -> str:
    """A conversation's title: the first line of its first message of which something can be seen."""
    first = next((line for line in visible(text).split("\n") if shows_something(line)), "")
    return one_line(first, MAX_TITLE_CHARS)
