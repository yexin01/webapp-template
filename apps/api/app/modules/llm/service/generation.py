"""Text generation for the other modules: the only way to the configured chat model (LLM-11)."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace

from pydantic import BaseModel, ValidationError

from app.kernel.errors import DependencyUnavailableError, NotConfiguredError
from app.modules.llm.domain import Caller, ChatEvent, ChatRequest, ChatResult, Message
from app.modules.llm.ports import ChatModel

_REPAIR = (
    "Your answer does not fit the required JSON schema. The problems are:\n{problems}\n"
    "Answer again with only the corrected JSON object."
)


class LanguageModelService:
    """``generate``, ``stream`` and ``generate_object`` raise ``NotConfiguredError`` while no model is configured
    (``LLM_MODE=disabled``), and otherwise the errors of ``app.modules.llm.ports``."""

    def __init__(self, model: ChatModel | None) -> None:
        self._model = model

    @property
    def available(self) -> bool:
        """Whether a model is configured. A feature shows what to set up instead of failing at the first use."""
        return self._model is not None

    @property
    def provider(self) -> str | None:
        return self._model.provider if self._model else None

    @property
    def model(self) -> str | None:
        return self._model.model if self._model else None

    def generate(self, caller: Caller, request: ChatRequest) -> ChatResult:
        """The whole answer."""
        return self._configured().complete(request)

    def stream(self, caller: Caller, request: ChatRequest) -> Iterator[ChatEvent]:
        """The answer as it is written. What refuses the call is raised here, before the first event; what goes wrong
        later is raised by the iterator. Close the iterator to stop early."""
        return self._configured().stream(request)

    def generate_object[T: BaseModel](self, caller: Caller, request: ChatRequest, schema: type[T]) -> T:
        """An answer that is a ``schema``: validated here, and asked for once more, with what was wrong, when it does
        not fit. A second answer that does not fit is a ``DependencyUnavailableError``."""
        asked = replace(request, output_schema=schema.model_json_schema())
        result = self.generate(caller, asked)
        try:
            return schema.model_validate_json(_json_of(result.text))
        except ValidationError as error:
            problems = _problems(error)
        repaired = replace(
            asked, messages=(*asked.messages, result.message, Message.user(_REPAIR.format(problems=problems)))
        )
        try:
            return schema.model_validate_json(_json_of(self.generate(caller, repaired).text))
        except ValidationError as error:
            raise DependencyUnavailableError("The model did not give a usable answer. Try again.") from error

    def _configured(self) -> ChatModel:
        if self._model is None:
            raise NotConfiguredError("No language model is configured in this environment.")
        return self._model


def _json_of(text: str) -> str:
    """The JSON of an answer that a model wrapped in a Markdown code fence, as some do."""
    text = text.strip()
    if text.startswith("```") and text.endswith("```"):
        text = text[3:-3].removeprefix("json").strip()
    return text


def _problems(error: ValidationError) -> str:
    """At most ten problems, each its place and message, without the values, which the model wrote itself."""
    return "\n".join(f"- {'.'.join(map(str, e['loc'])) or 'the answer'}: {e['msg']}" for e in error.errors()[:10])
