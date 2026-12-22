"""Chat models for tests of what is built on ``LanguageModelService``: the answers are written by the test.

``ScriptedChatModel`` plays one step per call and keeps every request, so a test sees exactly what the model was
sent. A step is what the model answers (``says``, ``calls``), an error it raises, or a function of the request. Pass
it to the application with ``make_harness(chat_model=ScriptedChatModel(...))``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from typing import Any

from app.modules.llm.domain import (
    ChatEvent,
    ChatRequest,
    ChatResult,
    Completed,
    Message,
    Role,
    StopReason,
    TextDelta,
    TextPart,
    ToolCall,
    Usage,
)

Step = ChatResult | Exception | Callable[[ChatRequest], ChatResult]


def says(text: str, stop_reason: StopReason = StopReason.END, usage: Usage | None = None) -> ChatResult:
    """An answer in words."""
    message = Message(Role.ASSISTANT, (TextPart(text),) if text else ())
    return ChatResult(message, stop_reason, usage or Usage(10, 5), "scripted", "scripted-model")


def call(name: str, arguments: Mapping[str, Any] | None = None, call_id: str = "call-1", **kwargs: Any) -> ToolCall:
    return ToolCall(id=call_id, name=name, arguments=arguments or {}, **kwargs)


def calls(*tool_calls: ToolCall, text: str = "", usage: Usage | None = None) -> ChatResult:
    """An answer that asks for tools, after ``text`` if given."""
    parts = (*((TextPart(text),) if text else ()), *tool_calls)
    return ChatResult(
        Message(Role.ASSISTANT, parts), StopReason.TOOL_USE, usage or Usage(10, 5), "scripted", "scripted-model"
    )


class ScriptedChatModel:
    provider = "scripted"
    model = "scripted-model"

    def __init__(self, *steps: Step, break_after: int | None = None) -> None:
        """``break_after``: a stream raises ``ConnectionError`` after that many pieces of text."""
        self.steps = list(steps)
        self.requests: list[ChatRequest] = []
        self.closed_early = 0
        self._break_after = break_after

    def complete(self, request: ChatRequest) -> ChatResult:
        self.requests.append(request)
        assert self.steps, "the model was called more often than the test wrote answers for"
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return step if isinstance(step, ChatResult) else step(request)

    def stream(self, request: ChatRequest) -> Iterator[ChatEvent]:
        result = self.complete(request)
        return self._pieces(result)

    def _pieces(self, result: ChatResult) -> Iterator[ChatEvent]:
        finished = False
        try:
            for index, word in enumerate(result.text.split(" ") if result.text else []):
                if index == self._break_after:
                    raise ConnectionError("the scripted stream broke")
                yield TextDelta(word if index == 0 else f" {word}")
            yield Completed(result)
            finished = True
        finally:
            if not finished:
                self.closed_early += 1
