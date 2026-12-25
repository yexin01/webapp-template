"""The embedding adapters against a stub on the loopback address (LLM-14): what each provider is sent, how its
answer is read, what is retried and what an error becomes. The shapes follow the providers' documentation, read
2026-12-22; nothing was recorded from a provider, so what these prove is ``mocked``."""

from __future__ import annotations

import logging
import threading
from collections.abc import Sequence
from typing import Any

import pytest

from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    ProviderRejectedError,
)
from app.modules.llm.adapters import embeddings, http
from app.modules.llm.adapters.embeddings import (
    CompatibleEmbeddings,
    GeminiEmbeddings,
    HttpEmbeddings,
    MistralEmbeddings,
    OpenAIEmbeddings,
)
from app.modules.llm.adapters.http import MAX_ANSWER_BYTES
from app.modules.llm.domain import (
    EMBEDDING_DIMENSIONS,
    BusyError,
    ContextTooLongError,
    EmbeddingPurpose,
    UnansweredError,
    Usage,
)
from tests.deadlines import StandingClock
from tests.llm_stubs import AMPLE_SECONDS, KEY, Reply, provider_stub
from tests.stub_server import Recorded
from tests.waiting import wait_until

DOCUMENT, QUERY = EmbeddingPurpose.DOCUMENT, EmbeddingPurpose.QUERY


def openai_answer(*vectors: Sequence[float], usage: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "object": "list",
        "data": [{"object": "embedding", "index": i, "embedding": list(v)} for i, v in enumerate(vectors)],
        "model": "text-embedding-3-small",
        "usage": {"prompt_tokens": 7, "total_tokens": 7} if usage is None else usage,
    }


def gemini_answer(*vectors: Sequence[float], tokens: int = 7) -> dict[str, Any]:
    return {"embeddings": [{"values": list(v)} for v in vectors], "usageMetadata": {"promptTokenCount": tokens}}


def built(
    adapter: type[HttpEmbeddings],
    url: str,
    *,
    model: str = "model-x",
    sleeps: list[float] | None = None,
    **kwargs: Any,
) -> HttpEmbeddings:
    options: dict[str, Any] = {
        "model": model,
        "api_key": KEY,
        "base_url": url,
        "timeout_seconds": AMPLE_SECONDS,
        "answer_timeout_seconds": AMPLE_SECONDS,
        "sleep": (sleeps if sleeps is not None else []).append,
        "jitter": lambda delay: delay,
        **kwargs,
    }
    return adapter(**options)


# How long a reply that is to come too late is held back at most: longer than any stall of a machine, and under the 40
# seconds that a question's vector has.
LATE_SECONDS = 30.0


class Late:
    """A reply that does not come while the test runs, as of a provider that says nothing. In the end it answers well,
    so that a caller that waits for it gets vectors and fails the test. ``asked`` is set once a request is held."""

    def __init__(self) -> None:
        self.asked = threading.Event()
        self._over = threading.Event()

    def __call__(self, _: Recorded) -> Reply:
        self.asked.set()
        self._over.wait(LATE_SECONDS)
        return Reply(body=openai_answer((1.0,)))

    def __enter__(self) -> Late:
        return self

    def __exit__(self, *_: object) -> None:
        self._over.set()


@pytest.fixture
def standing_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """The adapters' clock stands: what is left of a deadline does not depend on how busy the machine is. A socket's
    timeout, which is what a silent provider runs into, stays real."""
    clock = StandingClock()
    for module in (embeddings, http):
        monkeypatch.setattr(module, "time", clock)


class TestWhatEachProviderIsSent:
    def test_openai(self) -> None:
        with provider_stub(Reply(body=openai_answer((1.0, 0.0), (0.0, 1.0)))) as stub:
            built(OpenAIEmbeddings, stub.url, model="text-embedding-3-small").embed(["one", "two"], DOCUMENT)
        [sent] = stub.requests
        assert (sent.method, sent.path) == ("POST", "/v1/embeddings")
        assert sent.headers["authorization"] == f"Bearer {KEY}"
        assert sent.json() == {
            "model": "text-embedding-3-small",
            "input": ["one", "two"],
            "dimensions": EMBEDDING_DIMENSIONS,
        }

    @pytest.mark.parametrize("purpose", [DOCUMENT, QUERY])
    def test_gemini_embedding_2_is_told_the_task_in_the_text(self, purpose: EmbeddingPurpose) -> None:
        with provider_stub(Reply(body=gemini_answer((1.0, 0.0)))) as stub:
            built(GeminiEmbeddings, stub.url, model="gemini-embedding-2").embed(["otters"], purpose)
        [sent] = stub.requests
        assert sent.path == "/v1beta/models/gemini-embedding-2:batchEmbedContents"
        assert sent.headers["x-goog-api-key"] == KEY
        said = "title: none | text: otters" if purpose is DOCUMENT else "task: search result | query: otters"
        assert sent.json() == {
            "requests": [
                {
                    "model": "models/gemini-embedding-2",
                    "content": {"parts": [{"text": said}]},
                    "embedContentConfig": {"outputDimensionality": EMBEDDING_DIMENSIONS, "autoTruncate": False},
                }
            ]
        }

    @pytest.mark.parametrize(("purpose", "task"), [(DOCUMENT, "RETRIEVAL_DOCUMENT"), (QUERY, "RETRIEVAL_QUERY")])
    def test_an_older_gemini_model_is_given_a_task_type(self, purpose: EmbeddingPurpose, task: str) -> None:
        with provider_stub(Reply(body=gemini_answer((1.0, 0.0)))) as stub:
            built(GeminiEmbeddings, stub.url, model="gemini-embedding-001").embed(["otters"], purpose)
        [request] = stub.requests[0].json()["requests"]
        assert request["content"] == {"parts": [{"text": "otters"}]}
        config = {"outputDimensionality": EMBEDDING_DIMENSIONS, "autoTruncate": False, "taskType": task}
        assert request["embedContentConfig"] == config

    def test_mistral_embed_is_not_asked_for_a_size_it_has_already(self) -> None:
        with provider_stub(Reply(body=openai_answer((1.0, 0.0)))) as stub:
            built(MistralEmbeddings, stub.url, model="mistral-embed").embed(["one"], QUERY)
        assert stub.requests[0].path == "/v1/embeddings"
        assert stub.bodies == [{"model": "mistral-embed", "input": ["one"]}]

    def test_another_mistral_model_is_asked_for_1024(self) -> None:
        with provider_stub(Reply(body=openai_answer((1.0, 0.0)))) as stub:
            built(MistralEmbeddings, stub.url, model="codestral-embed-2505").embed(["one"], QUERY)
        assert stub.bodies == [
            {"model": "codestral-embed-2505", "input": ["one"], "output_dimension": EMBEDDING_DIMENSIONS}
        ]

    def test_a_server_of_openais_format_is_asked_at_its_root(self) -> None:
        with provider_stub(Reply(body=openai_answer((1.0, 0.0)))) as stub:
            built(CompatibleEmbeddings, stub.url + "/v1", model="bge-m3", api_key=None).embed(["one"], DOCUMENT)
        [sent] = stub.requests
        assert sent.path == "/v1/embeddings"
        assert "authorization" not in sent.headers
        assert sent.json() == {"model": "bge-m3", "input": ["one"], "dimensions": EMBEDDING_DIMENSIONS}

    @pytest.mark.parametrize("adapter", [OpenAIEmbeddings, GeminiEmbeddings, MistralEmbeddings, CompatibleEmbeddings])
    def test_the_key_is_in_a_header_and_never_in_the_address(self, adapter: type[HttpEmbeddings]) -> None:
        answer = gemini_answer((1.0,)) if adapter is GeminiEmbeddings else openai_answer((1.0,))
        with provider_stub(Reply(body=answer)) as stub:
            built(adapter, stub.url).embed(["one"], DOCUMENT)
        assert KEY not in stub.requests[0].path


class TestWhatEachProviderAnswers:
    @pytest.mark.parametrize("adapter", [OpenAIEmbeddings, MistralEmbeddings, CompatibleEmbeddings])
    def test_vectors_in_another_order_are_put_back_by_their_index(self, adapter: type[HttpEmbeddings]) -> None:
        answer = openai_answer((1.0, 0.0), (0.0, 1.0), (0.5, 0.5))
        answer["data"].reverse()
        with provider_stub(Reply(body=answer)) as stub:
            result = built(adapter, stub.url).embed(["a", "b", "c"], DOCUMENT)
        assert result.vectors == ((1.0, 0.0), (0.0, 1.0), (0.5, 0.5))

    def test_gemini_answers_in_the_order_of_the_requests(self) -> None:
        with provider_stub(Reply(body=gemini_answer((1.0, 0.0), (0.0, 1.0), tokens=9))) as stub:
            result = built(GeminiEmbeddings, stub.url, model="gemini-embedding-2").embed(["a", "b"], DOCUMENT)
        assert result.vectors == ((1.0, 0.0), (0.0, 1.0))
        assert (result.usage, result.provider, result.model) == (Usage(9), "gemini", "gemini-embedding-2")

    def test_the_tokens_are_read_cached_ones_included(self) -> None:
        usage = {"prompt_tokens": 12, "total_tokens": 12, "prompt_tokens_details": {"cached_tokens": 4}}
        with provider_stub(Reply(body=openai_answer((1.0,), usage=usage))) as stub:
            result = built(OpenAIEmbeddings, stub.url).embed(["a"], DOCUMENT)
        assert result.usage == Usage(input_tokens=12, cached_input_tokens=4)

    def test_a_server_that_reports_no_usage_reports_nothing(self) -> None:
        answer = openai_answer((1.0,))
        del answer["usage"]
        with provider_stub(Reply(body=answer)) as stub:
            assert built(CompatibleEmbeddings, stub.url).embed(["a"], DOCUMENT).usage == Usage()

    @pytest.mark.parametrize(
        "data",
        [
            [],  # one vector too few
            [{"index": 0, "embedding": [1.0]}, {"index": 0, "embedding": [1.0]}],  # an index twice
            [{"index": 1, "embedding": [1.0]}],  # an index past the texts
            [{"index": 0, "embedding": "AAAA"}],  # base64 was not asked for
            [{"index": 0, "embedding": [True]}],
            [{"index": 0, "embedding": []}],
        ],
    )
    def test_an_answer_that_is_not_one_vector_per_text_is_refused(self, data: list[Any]) -> None:
        with provider_stub(Reply(body={"data": data})) as stub, pytest.raises(UnansweredError):
            built(OpenAIEmbeddings, stub.url).embed(["a"], DOCUMENT)

    def test_an_answer_that_numbers_nothing_is_taken_in_the_order_asked(self) -> None:
        answer = {"data": [{"embedding": [1.0, 0.0]}, {"index": None, "embedding": [0.0, 1.0]}]}
        with provider_stub(Reply(body=answer)) as stub:
            result = built(CompatibleEmbeddings, stub.url).embed(["a", "b"], DOCUMENT)
        assert result.vectors == ((1.0, 0.0), (0.0, 1.0))

    @pytest.mark.parametrize(
        "data",
        [
            [{"index": 0, "embedding": [1.0]}, {"embedding": [1.0]}],  # numbers on some only
            [{"index": 1, "embedding": [1.0]}, {"index": 1, "embedding": [1.0]}],  # one twice
            [{"index": 0, "embedding": [1.0]}, {"index": "1", "embedding": [1.0]}],  # no number
            [{"embedding": [1.0]}],  # unnumbered, and one too few
        ],
    )
    def test_an_answer_numbered_wrongly_is_refused(self, data: list[Any]) -> None:
        with provider_stub(Reply(body={"data": data})) as stub, pytest.raises(UnansweredError):
            built(CompatibleEmbeddings, stub.url).embed(["a", "b"], DOCUMENT)

    def test_gemini_with_a_vector_too_few_is_refused(self) -> None:
        with provider_stub(Reply(body=gemini_answer((1.0,)))) as stub, pytest.raises(UnansweredError):
            built(GeminiEmbeddings, stub.url).embed(["a", "b"], DOCUMENT)


class TestRetries:
    @pytest.mark.parametrize("status", [429, 503])
    def test_a_busy_provider_is_waited_for(self, status: int) -> None:
        sleeps: list[float] = []
        busy = Reply(status=status, body={"error": {"message": "slow down"}}, headers={"retry-after": "2"})
        with provider_stub(busy, Reply(body=openai_answer((1.0,)))) as stub:
            assert built(OpenAIEmbeddings, stub.url, sleeps=sleeps).embed(["a"], QUERY).vectors == ((1.0,),)
        assert (len(stub.requests), sleeps) == (2, [2.0])

    def test_an_overloaded_compatible_server_is_asked_again(self) -> None:
        sleeps: list[float] = []
        with provider_stub(Reply(status=529, body={}), Reply(body=openai_answer((1.0,)))) as stub:
            assert built(CompatibleEmbeddings, stub.url, sleeps=sleeps).embed(["a"], QUERY).vectors == ((1.0,),)
        assert (len(stub.requests), len(sleeps)) == (2, 1)

    @pytest.mark.usefixtures("standing_clock")
    def test_a_read_timeout_is_retried_for_an_embedding_changes_nothing(self) -> None:
        def between_attempts(_delay: float) -> None:
            assert late.asked.wait(LATE_SECONDS)  # the silent reply is the first request's, not the second's
            adapter._timeout = AMPLE_SECONDS  # only the first attempt is meant to run out of time

        with Late() as late, provider_stub(late, Reply(body=openai_answer((1.0,)))) as stub:
            adapter = built(OpenAIEmbeddings, stub.url, timeout_seconds=0.2, sleep=between_attempts)
            assert adapter.embed(["a"], QUERY).vectors == ((1.0,),)
        assert len(stub.requests) == 2

    def test_a_connection_lost_in_the_answer_is_retried(self) -> None:
        cut = Reply(body=openai_answer((1.0,)), truncated=True)
        with provider_stub(cut, Reply(body=openai_answer((0.5,)))) as stub:
            assert built(OpenAIEmbeddings, stub.url).embed(["a"], QUERY).vectors == ((0.5,),)
        assert len(stub.requests) == 2

    @pytest.mark.usefixtures("standing_clock")
    def test_after_two_retries_it_gives_up_as_an_unanswered_call(self) -> None:
        sleeps: list[float] = []
        with Late() as late, provider_stub(late) as stub:
            adapter = built(OpenAIEmbeddings, stub.url, sleeps=sleeps, timeout_seconds=0.1)
            with pytest.raises(UnansweredError):
                adapter.embed(["a"], QUERY)
            assert len(sleeps) == 2  # the two waits between three attempts
            # A stub notes a request on a thread of its own, which may come to it after the client has given up.
            wait_until(lambda: len(stub.requests) >= 3, "three attempts reach the provider", LATE_SECONDS)
        assert len(stub.requests) == 3

    def test_a_server_that_cannot_be_reached_is_no_unanswered_call(self) -> None:
        sleeps: list[float] = []
        adapter = built(OpenAIEmbeddings, "http://127.0.0.1:1", sleeps=sleeps)
        with pytest.raises(DependencyUnavailableError) as failure:
            adapter.embed(["a"], QUERY)
        assert not isinstance(failure.value, UnansweredError)
        assert len(sleeps) == 2

    def test_no_retry_waits_past_the_answer_timeout(self) -> None:
        busy = Reply(status=429, body={}, headers={"retry-after": "60"})
        with provider_stub(busy) as stub, pytest.raises(DependencyUnavailableError):
            built(OpenAIEmbeddings, stub.url, answer_timeout_seconds=10.0).embed(["a"], QUERY)
        assert len(stub.requests) == 1

    def test_a_questions_vector_has_less_time_than_a_documents(self) -> None:
        """A person waits for it: 40 seconds, its retries included, so a wait of 60 is not made."""
        sleeps: list[float] = []
        busy = Reply(status=429, body={}, headers={"retry-after": "60"})
        with provider_stub(busy, Reply(body=openai_answer((1.0,)))) as stub, pytest.raises(BusyError):
            built(OpenAIEmbeddings, stub.url, sleeps=sleeps, answer_timeout_seconds=120.0).embed(["a"], QUERY)
        assert (len(stub.requests), sleeps) == (1, [])
        with provider_stub(busy, Reply(body=openai_answer((1.0,)))) as stub:
            adapter = built(OpenAIEmbeddings, stub.url, sleeps=sleeps, answer_timeout_seconds=120.0)
            assert adapter.embed(["a"], DOCUMENT).vectors == ((1.0,),)
        assert (len(stub.requests), sleeps) == (2, [60.0])

    @pytest.mark.usefixtures("standing_clock")
    def test_a_silent_provider_cannot_hold_a_question_for_three_attempts(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(embeddings, "QUERY_SECONDS", 0.2)
        sleeps: list[float] = []
        with Late() as late, provider_stub(late) as stub:
            with pytest.raises(UnansweredError):
                built(OpenAIEmbeddings, stub.url, sleeps=sleeps).embed(["a"], QUERY)
            assert late.asked.wait(LATE_SECONDS)
        assert (len(stub.requests), sleeps) == (1, [])

    @pytest.mark.parametrize(
        ("headers", "asked"), [({"retry-after": "120"}, 120.0), ({}, None)], ids=["it says how long", "it does not"]
    )
    def test_a_provider_that_stays_busy_says_so_and_for_how_long(
        self, headers: dict[str, str], asked: float | None
    ) -> None:
        with provider_stub(Reply(status=429, body={}, headers=headers)) as stub, pytest.raises(BusyError) as failure:
            built(OpenAIEmbeddings, stub.url, answer_timeout_seconds=10.0).embed(["a"], DOCUMENT)
        assert failure.value.retry_after_seconds == asked
        assert not isinstance(failure.value, UnansweredError)  # nothing ran: nothing to count

    def test_a_wait_the_error_itself_names_is_passed_on_too(self) -> None:
        retry = {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "90s"}
        error = {"code": 429, "message": "Slow down.", "status": "RESOURCE_EXHAUSTED", "details": [retry]}
        with provider_stub(Reply(status=429, body={"error": error})) as stub, pytest.raises(BusyError) as failure:
            built(GeminiEmbeddings, stub.url, answer_timeout_seconds=10.0).embed(["a"], DOCUMENT)
        assert failure.value.retry_after_seconds == 90.0

    def test_a_busy_answer_after_a_lost_attempt_is_still_an_unanswered_call(self) -> None:
        cut = Reply(body=openai_answer((1.0,)), truncated=True)
        busy = Reply(status=429, body={}, headers={"retry-after": "60"})
        with provider_stub(cut, busy) as stub, pytest.raises(UnansweredError):
            built(OpenAIEmbeddings, stub.url, answer_timeout_seconds=10.0).embed(["a"], DOCUMENT)
        assert len(stub.requests) == 2

    def test_a_redirect_is_not_followed(self) -> None:
        moved = Reply(status=302, body={}, headers={"location": "http://127.0.0.1:1/"})
        with provider_stub(moved) as stub, pytest.raises(ProviderRejectedError):
            built(OpenAIEmbeddings, stub.url).embed(["a"], QUERY)
        assert len(stub.requests) == 1


class TestRefusals:
    @pytest.mark.parametrize(
        "message",
        [
            "This model's maximum context length is 8192 tokens, however you requested 9000 tokens.",
            "Invalid 'input[0]': maximum input length is 8192 tokens.",
            "Too many tokens overall, split into more batches.",
            "Input id 0 has 10000 tokens, exceeding max 8192 tokens.",
        ],
    )
    def test_a_text_longer_than_the_model_reads(self, message: str) -> None:
        refused = Reply(status=400, body={"error": {"message": message, "type": "invalid_request_error"}})
        with provider_stub(refused) as stub, pytest.raises(ContextTooLongError):
            built(OpenAIEmbeddings, stub.url).embed(["a"], DOCUMENT)
        assert len(stub.requests) == 1

    def test_a_key_the_provider_refuses(self, caplog: pytest.LogCaptureFixture) -> None:
        refused = Reply(status=401, body={"error": {"message": "bad key " + KEY, "type": "authentication_error"}})
        with provider_stub(refused) as stub, caplog.at_level(logging.WARNING), pytest.raises(ProviderRejectedError):
            built(OpenAIEmbeddings, stub.url).embed(["the secret text"], DOCUMENT)
        [record] = [r for r in caplog.records if r.message == "llm_call_failed"]
        assert (record.provider, record.action, record.http_status) == ("openai", "embed", 401)
        assert KEY not in caplog.text
        assert "secret text" not in caplog.text

    def test_a_used_up_quota_is_a_budget(self) -> None:
        refused = Reply(status=429, body={"error": {"code": "insufficient_quota", "message": "quota"}})
        with provider_stub(refused) as stub, pytest.raises(BudgetExceededError):
            built(OpenAIEmbeddings, stub.url).embed(["a"], DOCUMENT)
        assert len(stub.requests) == 1

    def test_a_filtered_text_is_refused(self) -> None:
        refused = Reply(status=400, body={"error": {"code": "content_filter", "message": "filtered"}})
        with provider_stub(refused) as stub, pytest.raises(ProviderRejectedError, match="refused to embed"):
            built(OpenAIEmbeddings, stub.url).embed(["a"], DOCUMENT)

    @pytest.mark.parametrize("adapter", [OpenAIEmbeddings, CompatibleEmbeddings])
    def test_a_dimensions_parameter_a_model_refuses_is_left_out_from_then_on(
        self, adapter: type[HttpEmbeddings]
    ) -> None:
        def respond(sent: Recorded) -> Reply:
            if "dimensions" in sent.json():
                return Reply(status=400, body={"error": {"message": "This model does not support dimensions."}})
            return Reply(body=openai_answer((1.0,)))

        with provider_stub(respond) as stub:
            model = built(adapter, stub.url, model="old-model")
            assert model.embed(["a"], DOCUMENT).vectors == ((1.0,),)
            model.embed(["b"], DOCUMENT)
        assert ["dimensions" in body for body in stub.bodies] == [True, False, False]

    def test_the_size_stays_asked_until_a_request_without_it_was_answered(self) -> None:
        """A message that speaks of dimensions may be about something else: what shows that the size was the
        trouble is that the request without it works."""
        replies = [
            Reply(status=400, body={"error": {"message": "Wrong dimensions of something."}}),
            Reply(status=500, body={"error": {"message": "boom"}}),
            Reply(body=openai_answer((1.0,))),
        ]
        with provider_stub(*replies) as stub:
            model = built(OpenAIEmbeddings, stub.url)
            with pytest.raises(DependencyUnavailableError):
                model.embed(["a"], DOCUMENT)
            model.embed(["b"], DOCUMENT)
        assert ["dimensions" in body for body in stub.bodies] == [True, False, True]


def unknown_auto_truncate() -> str:
    return "Invalid JSON payload received. Unknown name \"autoTruncate\" at 'requests[0].embed_content_config'."


@pytest.mark.parametrize(
    "said",
    [unknown_auto_truncate(), "auto_truncate parameter is not supported in Gemini API."],
    ids=["an unknown field", "as Google's SDK says it"],
)
def test_the_field_that_asks_gemini_not_to_cut_is_left_out_where_the_api_does_not_take_it(
    said: str, caplog: pytest.LogCaptureFixture
) -> None:
    """Every embedding would fail otherwise."""

    def respond(sent: Recorded) -> Reply:
        if "autoTruncate" in sent.json()["requests"][0].get("embedContentConfig", {}):
            return Reply(status=400, body={"error": {"code": 400, "status": "INVALID_ARGUMENT", "message": said}})
        return Reply(body=gemini_answer((1.0,)))

    with provider_stub(respond) as stub, caplog.at_level(logging.WARNING, logger="app.modules.llm"):
        model = built(GeminiEmbeddings, stub.url, model="gemini-embedding-2")
        assert model.embed(["a"], DOCUMENT).vectors == ((1.0,),)
        model.embed(["b"], DOCUMENT)
    asked = ["autoTruncate" in body["requests"][0]["embedContentConfig"] for body in stub.bodies]
    assert asked == [True, False, False]
    assert stub.bodies[1]["requests"][0]["embedContentConfig"] == {"outputDimensionality": EMBEDDING_DIMENSIONS}
    [record] = [r for r in caplog.records if r.getMessage() == "llm_parameter_dropped"]
    assert record.__dict__["parameter"] == "autoTruncate"


def test_a_refusal_that_only_speaks_of_cutting_leaves_the_field_in() -> None:
    """A text too long is what the field is for: asking again without it would cut the text, and from then on."""
    said = "The input is longer than the model reads, and autoTruncate is false."
    refused = Reply(status=400, body={"error": {"code": 400, "status": "INVALID_ARGUMENT", "message": said}})
    with provider_stub(refused, Reply(body=gemini_answer((1.0,)))) as stub:
        model = built(GeminiEmbeddings, stub.url)
        with pytest.raises(ProviderRejectedError):
            model.embed(["a"], DOCUMENT)
        model.embed(["b"], DOCUMENT)
    assert ["autoTruncate" in body["requests"][0]["embedContentConfig"] for body in stub.bodies] == [True, True]


# How many texts each provider takes in one request, and how many characters.
_PROVIDERS_LIMITS = {
    OpenAIEmbeddings: (256, 150_000),
    GeminiEmbeddings: (100, 1_000_000),
    MistralEmbeddings: (64, 16_000),
    CompatibleEmbeddings: (32, 500_000),
}


class TestBatchSizes:
    @pytest.mark.parametrize("adapter", _PROVIDERS_LIMITS)
    def test_a_batch_is_the_providers_limit_unless_its_answer_could_not_be_read(
        self, adapter: type[HttpEmbeddings]
    ) -> None:
        texts, characters = _PROVIDERS_LIMITS[adapter]
        model = built(adapter, "http://127.0.0.1:1")
        assert model.max_batch_characters == characters
        gemini = adapter is GeminiEmbeddings
        if len(written_wide(texts, gemini=gemini)) <= MAX_ANSWER_BYTES // 2:
            assert model.max_batch_texts == texts
        else:  # fewer, and not fewer than it has to be: a tenth more would no longer fit
            assert model.max_batch_texts < texts
            assert len(written_wide(model.max_batch_texts * 11 // 10, gemini=gemini)) > MAX_ANSWER_BYTES // 2

    @pytest.mark.parametrize("adapter", [OpenAIEmbeddings, GeminiEmbeddings, MistralEmbeddings, CompatibleEmbeddings])
    def test_the_answer_to_a_full_batch_can_be_read(self, adapter: type[HttpEmbeddings]) -> None:
        """An answer that is too large to read is billed all the same, and fails the same way every time."""
        count = adapter.max_batch_texts
        body = written_wide(count, gemini=adapter is GeminiEmbeddings)
        assert len(body) <= MAX_ANSWER_BYTES // 2
        with provider_stub(Reply(text=body)) as stub:
            answer = built(adapter, stub.url).embed(["title"] * count, DOCUMENT)
        assert len(answer.vectors) == count


def written_wide(count: int, *, gemini: bool) -> str:
    """An answer of ``count`` vectors with every number as long as JSON may write a double."""
    vector = "[" + ", ".join(["-1.2345678901234567e-05"] * EMBEDDING_DIMENSIONS) + "]"
    if gemini:
        return '{"embeddings": [' + ", ".join(f'{{"values": {vector}}}' for _ in range(count)) + "]}"
    items = (f'{{"object": "embedding", "index": {i}, "embedding": {vector}}}' for i in range(count))
    return '{"object": "list", "data": [' + ", ".join(items) + "]}"
