"""Generation and embeddings behind one contract (LLM-11, LLM-12, LLM-14), against the mock and scripted models."""

from __future__ import annotations

import json
import math
from dataclasses import replace
from types import SimpleNamespace
from typing import Literal
from uuid import uuid4

import pytest
from pydantic import BaseModel, Field

from app.kernel.errors import DependencyUnavailableError, NotConfiguredError
from app.kernel.tenancy import ContextKind, TenantContext
from app.kernel.tenancy import Role as OrganizationRole
from app.modules.llm.adapters import MockChatModel, MockEmbeddingModel
from app.modules.llm.api import (
    Caller,
    ChatRequest,
    ChatResult,
    Completed,
    Effort,
    EmbeddingService,
    LanguageModelService,
    Message,
    Role,
    StopReason,
    TextDelta,
    ToolChoice,
    ToolResult,
    ToolSpec,
    Usage,
)
from app.modules.llm.domain import EMBEDDING_DIMENSIONS
from app.modules.llm.service import generation
from tests.llm_fakes import ScriptedChatModel, call, calls, says

CALLER = Caller(uuid4(), None, "test")
SEARCH = ToolSpec(
    "search_web",
    "Search the web.",
    {"type": "object", "properties": {"query": {"type": "string", "maxLength": 40}}, "required": ["query"]},
)
READ = ToolSpec(
    "read_web_page",
    "Read a page.",
    {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]},
)
PROJECTS = ToolSpec("list_projects", "The projects.", {"type": "object", "properties": {}})


def asking(text: str, *tools: ToolSpec, choice: ToolChoice = ToolChoice.AUTO) -> ChatRequest:
    return ChatRequest((Message.user(text),), tools=tools, tool_choice=choice)


class City(BaseModel):
    name: str = Field(min_length=6)
    country: Literal["IT", "FR"]
    population: int = Field(ge=1)
    twin: City | None
    tags: list[str] = Field(min_length=2)


class TestTheService:
    def test_it_says_which_model_it_uses(self) -> None:
        service = LanguageModelService(MockChatModel())
        assert (service.available, service.provider, service.model) == (True, "mock", "mock-model")

    def test_without_a_model_every_use_is_refused_before_anything_is_called(self) -> None:
        service = LanguageModelService(None)
        assert (service.available, service.provider, service.model) == (False, None, None)
        with pytest.raises(NotConfiguredError):
            service.generate(CALLER, asking("hello"))
        with pytest.raises(NotConfiguredError):
            service.stream(CALLER, asking("hello"))  # refused by the call itself, not by its first event
        with pytest.raises(NotConfiguredError):
            service.generate_object(CALLER, asking("hello"), City)

    def test_a_stream_ends_with_the_whole_answer(self) -> None:
        model = ScriptedChatModel(says("one two three", usage=Usage(7, 3)))
        *pieces, last = LanguageModelService(model).stream(CALLER, asking("count"))
        assert "".join(piece.text for piece in pieces if isinstance(piece, TextDelta)) == "one two three"
        assert isinstance(last, Completed)
        assert (last.result.text, last.result.usage) == ("one two three", Usage(7, 3))

    @pytest.mark.parametrize(
        ("configured", "asked", "sent"),
        [
            (None, None, None),
            (Effort.LOW, None, Effort.LOW),
            (Effort.LOW, Effort.HIGH, Effort.HIGH),
            (None, Effort.HIGH, Effort.HIGH),
        ],
        ids=["neither", "the setting", "the request before the setting", "the request alone"],
    )
    def test_a_request_that_names_no_effort_gets_the_configured_one(
        self, configured: Effort | None, asked: Effort | None, sent: Effort | None
    ) -> None:
        """LLM-16: in every way of asking, the second question for an object included."""
        good = City(name="Lutetia", country="FR", population=1, twin=None, tags=["a", "b"]).model_dump_json()
        model = ScriptedChatModel(says("one"), says("two"), says("not json"), says(good))
        service = LanguageModelService(model, effort=configured)
        request = replace(asking("a city"), effort=asked)
        service.generate(CALLER, request)
        list(service.stream(CALLER, request))
        service.generate_object(CALLER, request, City)
        assert [received.effort for received in model.requests] == [sent] * 4

    def test_an_answer_that_fits_the_schema_is_an_object(self) -> None:
        answer = {"name": "Milano", "country": "IT", "population": 1_400_000, "twin": None, "tags": ["a", "b"]}
        model = ScriptedChatModel(says(f"```json\n{json.dumps(answer)}\n```"))
        city = LanguageModelService(model).generate_object(CALLER, asking("a city"), City)
        assert (city.name, city.population) == ("Milano", 1_400_000)
        [request] = model.requests
        assert request.output_schema == City.model_json_schema()

    def test_an_answer_that_does_not_fit_is_asked_for_once_more_with_what_was_wrong(self) -> None:
        good = {"name": "Lutetia", "country": "FR", "population": 1, "twin": None, "tags": ["a", "b"]}
        model = ScriptedChatModel(says('{"name": "Rome", "country": "SECRET"}'), says(json.dumps(good)))
        assert LanguageModelService(model).generate_object(CALLER, asking("a city"), City).name == "Lutetia"
        first, second = model.requests
        assert second.messages[: len(first.messages)] == first.messages
        repair = second.messages[-1].text
        assert "- name: " in repair
        assert "- population: Field required" in repair
        assert "SECRET" not in repair

    def test_a_refusal_is_not_asked_for_again(self) -> None:
        """LLM-12: a repair would be refused again, and billed again."""
        model = ScriptedChatModel(says("I cannot help with that.", StopReason.REFUSAL))
        with pytest.raises(DependencyUnavailableError):
            LanguageModelService(model).generate_object(CALLER, asking("a city"), City)
        assert len(model.requests) == 1

    def test_an_answer_cut_at_its_limit_is_not_asked_for_again(self, caplog: pytest.LogCaptureFixture) -> None:
        """LLM-12: the same question would be cut at the same limit again, and billed again. The log says why."""
        model = ScriptedChatModel(says('{"name": "Lutetia", "coun', StopReason.MAX_TOKENS))
        with pytest.raises(DependencyUnavailableError, match="usable answer"):
            LanguageModelService(model).generate_object(CALLER, asking("a city"), City)
        assert len(model.requests) == 1
        [record] = [r for r in caplog.records if r.message == "llm_object_cut"]
        assert (record.provider, record.model) == ("scripted", "scripted-model")

    def test_an_answer_cut_at_its_limit_that_still_fits_is_the_object(self) -> None:
        good = City(name="Lutetia", country="FR", population=1, twin=None, tags=["a", "b"]).model_dump_json()
        model = ScriptedChatModel(says(good, StopReason.MAX_TOKENS))
        assert LanguageModelService(model).generate_object(CALLER, asking("a city"), City).name == "Lutetia"

    @pytest.mark.parametrize(
        "first",
        [says(""), calls(call("list_projects"), text="Looking.")],
        ids=["an empty answer", "a tool call"],
    )
    def test_the_repair_does_not_show_back_what_a_provider_would_refuse(self, first: ChatResult) -> None:
        good = City(name="Lutetia", country="FR", population=1, twin=None, tags=["a", "b"]).model_dump_json()
        model = ScriptedChatModel(first, says(good))
        LanguageModelService(model).generate_object(CALLER, asking("a city"), City)
        repaired = model.requests[1].messages
        assert [message.role for message in repaired] == [Role.USER, Role.USER]

    def test_a_second_answer_that_does_not_fit_is_an_error(self) -> None:
        model = ScriptedChatModel(says("not json"), says("{}"))
        with pytest.raises(DependencyUnavailableError, match="usable answer"):
            LanguageModelService(model).generate_object(CALLER, asking("a city"), City)
        assert len(model.requests) == 2

    @pytest.mark.parametrize(("took", "given", "left"), [(3.0, 10.0, [10.0, 7.0]), (3.0, None, [None, None])])
    def test_the_second_question_has_the_time_that_is_left(
        self, monkeypatch: pytest.MonkeyPatch, took: float, given: float | None, left: list[float | None]
    ) -> None:
        """LLM-12: ``timeout_seconds`` is the limit of the whole call, the repair included."""
        now = [100.0]
        monkeypatch.setattr(generation, "time", SimpleNamespace(monotonic=lambda: now[0]))

        def slow(_request: ChatRequest) -> ChatResult:
            now[0] += took
            return says("not json")

        good = City(name="Lutetia", country="FR", population=1, twin=None, tags=["a", "b"]).model_dump_json()
        model = ScriptedChatModel(slow, says(good))
        request = replace(asking("a city"), timeout_seconds=given)
        LanguageModelService(model).generate_object(CALLER, request, City)
        assert [asked.timeout_seconds for asked in model.requests] == left

    def test_no_second_question_is_asked_once_the_time_is_up(self, monkeypatch: pytest.MonkeyPatch) -> None:
        now = [100.0]
        monkeypatch.setattr(generation, "time", SimpleNamespace(monotonic=lambda: now[0]))

        def slow(_request: ChatRequest) -> ChatResult:
            now[0] += 10.0
            return says("not json")

        model = ScriptedChatModel(slow)
        with pytest.raises(DependencyUnavailableError):
            LanguageModelService(model).generate_object(CALLER, replace(asking("x"), timeout_seconds=10.0), City)
        assert len(model.requests) == 1


class TestTheMockModel:
    @pytest.mark.parametrize("stream", [False, True], ids=["whole", "stream"])
    def test_it_is_not_asked_with_no_time_left(self, stream: bool) -> None:
        model = MockChatModel()
        with pytest.raises(DependencyUnavailableError):
            model.stream(replace(asking("x"), timeout_seconds=0)) if stream else model.complete(
                replace(asking("x"), timeout_seconds=0)
            )

    def test_it_answers_the_same_request_the_same_way_and_says_it_is_a_mock(self) -> None:
        first, second = MockChatModel().complete(asking("hello there")), MockChatModel().complete(asking("hello there"))
        assert first == second
        assert "mock model" in first.text
        assert "hello there" in first.text
        assert first.stop_reason is StopReason.END
        assert first.usage.total_tokens > 0

    def test_it_cites_where_the_system_prompt_shows_a_citation(self) -> None:
        cited = replace(asking("hello there"), system="Answer from the passages and cite each as [1], [2].")
        assert MockChatModel().complete(cited).text.endswith("You wrote: hello there [1]")
        for system in (None, "Answer briefly.", "See note [2]."):  # only the example of one asks for it
            assert MockChatModel().complete(replace(cited, system=system)).text.endswith("You wrote: hello there")

    def test_of_a_long_text_it_repeats_the_last_paragraph(self) -> None:
        asked = "A passage about rivers. " * 40 + "\r\n\r\nWhat do otters eat?\n\n"
        assert MockChatModel().complete(asking(asked)).text.endswith("You wrote: What do otters eat?")

    def test_a_last_paragraph_that_is_long_itself_is_cut(self) -> None:
        paragraph = "otters " * 60
        text = MockChatModel().complete(asking(f"A note first.\n \n{paragraph}")).text
        assert text.endswith(f"You wrote: {paragraph[:300]}…")

    def test_of_several_paragraphs_it_repeats_the_last_however_short_the_text(self) -> None:
        """A prompt built of parts ends with its question, and what is before it may be marks nobody wrote."""
        short = "Read this.\n\nThen say that."
        assert MockChatModel().complete(asking(short)).text.endswith("You wrote: Then say that.")

    def test_a_text_of_one_paragraph_is_repeated_from_its_start(self) -> None:
        assert (
            MockChatModel()
            .complete(asking("Read this,\nthen say that."))
            .text.endswith("You wrote: Read this,\nthen say that.")
        )
        assert MockChatModel().complete(asking("x" * 400)).text.endswith(f"You wrote: {'x' * 300}…")

    def test_its_stream_is_its_answer_in_pieces(self) -> None:
        request = asking("a question long enough to be cut into several pieces")
        *pieces, last = MockChatModel().stream(request)
        assert len(pieces) > 2
        assert last == Completed(MockChatModel().complete(request))
        assert "".join(p.text for p in pieces if isinstance(p, TextDelta)) == MockChatModel().complete(request).text

    @pytest.mark.parametrize(
        ("asked", "name", "arguments"),
        [
            ("Search the web for otters", "search_web", {"query": "Search the web for otters"}),
            ("Read the page https://example.com/a?b=1.", "read_web_page", {"url": "https://example.com/a?b=1"}),
            ("Which project is newest?", "list_projects", {}),
        ],
    )
    def test_it_calls_the_tool_the_words_name(self, asked: str, name: str, arguments: dict[str, str]) -> None:
        result = MockChatModel().complete(asking(asked, SEARCH, READ, PROJECTS))
        [called] = result.tool_calls
        assert (called.name, dict(called.arguments), called.malformed) == (name, arguments, False)
        assert result.stop_reason is StopReason.TOOL_USE

    def test_it_calls_no_tool_that_the_words_do_not_name_or_that_lacks_its_address(self) -> None:
        assert MockChatModel().complete(asking("hello", SEARCH, READ, PROJECTS)).tool_calls == ()
        assert MockChatModel().complete(asking("read that page", READ)).tool_calls == ()

    def test_it_calls_a_tool_whose_schema_says_true_where_a_schema_may_stand(self) -> None:
        """A schema written elsewhere (a tool of another system) may say ``true`` for "any value"."""
        properties = {
            "note": True,
            "many": {"type": "array", "minItems": 1, "items": True},
            "one": {"anyOf": [True, {"type": "string"}]},
        }
        schema = {"type": "object", "properties": properties, "required": list(properties)}
        result = MockChatModel().complete(asking("search the web", ToolSpec("search_web", "Search.", schema)))
        [called] = result.tool_calls
        assert set(called.arguments) == set(properties)

    def test_it_obeys_the_tool_choice(self) -> None:
        none = MockChatModel().complete(asking("search the web", SEARCH, choice=ToolChoice.NONE))
        required = MockChatModel().complete(asking("hello", SEARCH, choice=ToolChoice.REQUIRED))
        assert none.tool_calls == ()
        assert [called.name for called in required.tool_calls] == ["search_web"]

    @pytest.mark.parametrize(("is_error", "word"), [(False, "returned"), (True, "failed")])
    def test_it_reports_what_a_tool_answered(self, is_error: bool, word: str) -> None:
        answered = Message(Role.USER, (ToolResult("1", "search_web", "three otters", is_error),))
        result = MockChatModel().complete(ChatRequest((Message.user("search"), answered), tools=(SEARCH,)))
        assert result.text == f"The tool search_web {word}: three otters"

    def test_it_leaves_out_the_marks_a_prompt_puts_around_what_someone_else_wrote(self) -> None:
        """A line that is one tag is for a model to read; the person who tries the chat would only wonder at it."""
        marked = "<tool-data boundary=1f>\nif a < b and c > d:\n    <b>three</b> otters\n</tool-data boundary=1f>"
        answered = Message(Role.USER, (ToolResult("1", "search_web", marked),))
        result = MockChatModel().complete(ChatRequest((Message.user("search"), answered), tools=(SEARCH,)))
        assert result.text == "The tool search_web returned: if a < b and c > d:\n    <b>three</b> otters"

    def test_it_fills_in_an_output_schema(self) -> None:
        city = LanguageModelService(MockChatModel()).generate_object(CALLER, asking("a city"), City)
        assert city == City(name="mock..", country="IT", population=1, twin=None, tags=["mock", "mock"])


class TestEmbeddings:
    def embedded(self, *texts: str) -> tuple[tuple[float, ...], ...]:
        return EmbeddingService(MockEmbeddingModel(256)).embed_documents(CALLER, texts)

    def test_texts_that_share_words_are_nearer(self) -> None:
        question = EmbeddingService(MockEmbeddingModel(256)).embed_query(CALLER, "How do I cancel an invoice?")
        near, far = self.embedded(
            "To cancel an invoice, open the invoice and choose cancel.", "Otters sleep on their backs."
        )

        def similarity(vector: tuple[float, ...]) -> float:
            return sum(a * b for a, b in zip(question, vector, strict=True))

        assert similarity(near) > similarity(far) + 0.2

    def test_every_vector_has_the_length_and_the_dimensions_promised(self) -> None:
        for vector in self.embedded("some words", " ", "!!!", "日本語のテキスト"):
            assert len(vector) == EMBEDDING_DIMENSIONS  # LLM-14: the model's 256, filled with zeros
            assert math.isclose(sum(value * value for value in vector), 1.0)

    def test_the_mocks_vectors_fit_the_space_as_it_comes(self) -> None:
        """A space smaller than its vectors would refuse it."""
        assert MockEmbeddingModel().dimensions == EMBEDDING_DIMENSIONS

    def test_the_space_is_named_by_provider_and_model(self) -> None:
        service = EmbeddingService(MockEmbeddingModel(64))
        assert (service.available, service.model) == (True, "mock/mock-embedding")
        assert service.dimensions == EMBEDDING_DIMENSIONS

    def test_no_texts_are_no_call(self) -> None:
        class Refusing(MockEmbeddingModel):
            def embed(self, *_: object) -> None:  # type: ignore[override]
                raise AssertionError("called")

        assert EmbeddingService(Refusing()).embed_documents(CALLER, []) == ()

    def test_without_a_model_every_use_is_refused(self) -> None:
        service = EmbeddingService(None)
        assert (service.available, service.model, service.dimensions) == (False, None, None)
        with pytest.raises(NotConfiguredError):
            service.embed_documents(CALLER, ["text"])
        with pytest.raises(NotConfiguredError):
            service.embed_query(CALLER, "text")


def test_a_caller_is_the_user_of_the_context_and_the_feature() -> None:
    user, org = uuid4(), uuid4()
    ctx = TenantContext(
        user,
        "user_a",
        ContextKind.ORGANIZATION,
        org_id=org,
        external_org_id="org_a",
        role=OrganizationRole.MEMBER,
    )
    assert Caller.of(ctx, "notes") == Caller(user, org, "notes")
