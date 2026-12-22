"""Embeddings over plain HTTP, as each provider words them (LLM-14, ADR-0009 F4). Each adapter is its provider's
chat adapter with one more method, so that the key's header, the address and what an error means are said once.

- **Batches:** ``embed`` sends one batch. The service cuts a list into batches of at most ``max_batch_texts`` texts
  and ``max_batch_characters`` characters; a text is never cut, and one longer than that goes alone. No batch holds
  more than 256 texts, whatever the provider takes, nor more than an answer can be read for: the larger the vectors
  (``EMBEDDING_DIMENSIONS``), the fewer the texts.
- **Retries** (LLM-03): at most two, within ``LLM_ANSWER_TIMEOUT_SECONDS`` (a question's vector, which a person
  waits for, within ``QUERY_SECONDS`` at most), each attempt waiting at most ``LLM_TIMEOUT_SECONDS``. Unlike a
  chat call, an embedding computed twice changes nothing, so a request that timed out or lost its connection after
  it left is sent again too. Never after a refusal.
- **A size the model refuses to be asked for** is left out from then on, as for the parts of a chat request, and so
  is Gemini's ``autoTruncate`` where the API says it does not take the field.

From the providers' documentation (read 2026-12-22; not exercised against any account or server here):

- OpenAI: ``POST /v1/embeddings``; ``input`` is 1 to 2,048 texts, each at most 8,192 tokens and 300,000 in all;
  ``dimensions`` for text-embedding-3 and later; each ``data`` item carries its ``index``; ``usage.prompt_tokens``.
- Gemini: ``POST /v1beta/models/{model}:batchEmbedContents`` with one ``requests`` entry per text and an
  ``embedContentConfig`` (``outputDimensionality``, ``autoTruncate``, ``taskType``); ``embeddings`` come in the order
  of the requests; ``usageMetadata.promptTokenCount``. gemini-embedding-2 (8,192 tokens a text) takes no
  ``taskType``: the task is written into the text. gemini-embedding-001 (2,048 tokens) takes one, and is shut down
  on 2028-05-14. No number of requests per call is documented for this method: 100 is what the older
  ``batchEmbedText`` documents.
- Mistral: ``POST /v1/embeddings``; ``output_dimension`` "when the feature is available"; ``mistral-embed`` returns
  1,024 numbers and reads 8K tokens a text. No limit per request is documented; 16,000 characters stay under the
  16,000 tokens that LangChain's client keeps a request to.
- A server of OpenAI's format: Ollama and vLLM take the same request, with ``dimensions``; Hugging Face's TEI takes
  32 texts in one request unless it is set up otherwise.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Mapping, Sequence
from typing import Any

import httpx

from app.kernel.errors import DependencyUnavailableError, DomainError, ProviderRejectedError
from app.modules.llm.adapters.check import MAX_RETRIES
from app.modules.llm.adapters.errors import ProviderError, Verdict, exception_for, may_have_run, says_not_taken
from app.modules.llm.adapters.gemini import GeminiProvider
from app.modules.llm.adapters.http import (
    MAX_ANSWER_BYTES,
    BrokenAnswerError,
    Call,
    HttpChatModel,
    _NotSentError,
    error_of_response,
    read_bounded,
)
from app.modules.llm.adapters.mistral import MistralProvider
from app.modules.llm.adapters.openai import OpenAIProvider
from app.modules.llm.adapters.openai_compatible import OpenAICompatibleProvider
from app.modules.llm.adapters.translate import as_dict, as_list, tokens
from app.modules.llm.domain import (
    EMBEDDING_DIMENSIONS,
    ContextTooLongError,
    EmbeddingPurpose,
    Embeddings,
    UnansweredError,
    Usage,
)

logger = logging.getLogger(__name__)

_UNAVAILABLE = "The embedding model is temporarily unavailable. Try again."
_FILTERED = "The provider refused to embed this text."
# Ways of saying that a text, or a request, is too long, besides those the chat calls know.
_TOO_LONG = ("maximum input length", "too many tokens", "exceeding max")
# An answer is read up to MAX_ANSWER_BYTES. A batch is kept to half of that with every number as long as JSON writes
# one, about 25 bytes: an answer that cannot be read is billed each time it is tried.
_READABLE_VECTORS = MAX_ANSWER_BYTES // 2 // (25 * EMBEDDING_DIMENSIONS + 100)  # the 100: what stands around one
# A person waits while their question is embedded, and the rest of their request still has to run within what the
# browser waits (90 seconds): a silent provider is given up on sooner than for a batch of a document.
QUERY_SECONDS = 40.0


def _texts_a_batch(providers_limit: int) -> int:
    return min(providers_limit, _READABLE_VECTORS)


class HttpEmbeddings(HttpChatModel):
    """The call, its retries and the format of OpenAI's ``/embeddings``, which most servers share. A subclass comes
    first in the bases of its provider's chat adapter, and says where its format differs."""

    path = "/v1/embeddings"
    max_batch_texts = _texts_a_batch(256)  # fewer than OpenAI takes
    max_batch_characters = 150_000  # OpenAI takes 300,000 tokens a request; this stays under it at two a character

    def embed(self, texts: Sequence[str], purpose: EmbeddingPurpose) -> Embeddings:
        within = self._answer_timeout
        if purpose is EmbeddingPurpose.QUERY:
            within = min(within, QUERY_SECONDS)
        deadline = time.monotonic() + within
        attempt = 0
        lost = False  # whether an attempt was sent and its answer lost: it may have run, whatever a later one says
        without = self._refused  # what this model is known to refuse, and then what it refuses now
        while True:
            call = self._embed_call(texts, purpose, without=without)
            response: httpx.Response | None = None
            status: int | None = None
            delay: float | None = None
            failure: DomainError
            try:
                response = self._send(call, min(deadline, time.monotonic() + self._timeout))
                status = response.status_code
                if status == 200:
                    self._refused |= without  # the request without them was answered
                    data = _json_of(b"".join(read_bounded(response, deadline, MAX_ANSWER_BYTES)))
                    usage = self._usage(data)
                    try:
                        vectors = self._vectors(data, len(texts))
                    except BrokenAnswerError as exc:  # it ran, and says what it used
                        self._log_failure("embed", status, str(exc), response)
                        raise UnansweredError(_UNAVAILABLE, usage=usage) from None
                    return Embeddings(vectors, usage, self.provider, self.model)
                error = error_of_response(response, deadline)
                verdict = self._verdict(error)
                if (field := _refused_field(status, error, verdict, call.carries)) is not None:
                    without |= {field}
                    extra = {"provider": self.name, "model": self.model, "parameter": field}
                    logger.warning("llm_parameter_dropped", extra=extra)
                    continue
                if verdict in (Verdict.BUSY, Verdict.OVERLOADED):
                    delay = self._retry_delay(response, error, attempt)
                if verdict is Verdict.FILTERED:
                    failure = ProviderRejectedError(_FILTERED)
                else:
                    failure = exception_for(verdict, self._named_wait(response, error))
                error_type = error.identifier
                if may_have_run(error):
                    lost, failure = True, UnansweredError(_UNAVAILABLE)
            except _NotSentError as exc:
                delay, failure, error_type = self._backoff(attempt), DependencyUnavailableError(_UNAVAILABLE), str(exc)
            except httpx.HTTPError as exc:  # sent, perhaps run: computing it again changes nothing
                delay, failure, error_type = self._backoff(attempt), UnansweredError(_UNAVAILABLE), type(exc).__name__
                lost = True
            except BrokenAnswerError as exc:
                failure, error_type = UnansweredError(_UNAVAILABLE), str(exc)
            finally:
                if response is not None:
                    response.close()
            if delay is None or attempt == MAX_RETRIES or time.monotonic() + delay >= deadline:
                self._log_failure("embed", status, error_type, response)
                raise _ending(failure) if lost else failure
            self._sleep(delay)
            attempt += 1

    def _verdict(self, error: ProviderError) -> Verdict:
        if error.status in (400, 422) and any(words in error.message.lower() for words in _TOO_LONG):
            return Verdict.TOO_LONG
        return super()._verdict(error)

    # --------------------------------------------------------------------------------------- what a subclass words

    def _embed_call(self, texts: Sequence[str], purpose: EmbeddingPurpose, *, without: frozenset[str]) -> Call:
        body: dict[str, Any] = {"model": self.model, "input": list(texts)}
        size = self._size_parameter()
        if size and "dimensions" not in without:
            body[size] = EMBEDDING_DIMENSIONS
            return Call(self.path, body, frozenset({"dimensions"}))
        return Call(self.path, body)

    def _size_parameter(self) -> str:
        """The name of the parameter that asks for a number of dimensions; empty to send none."""
        return "dimensions"

    def _vectors(self, data: Mapping[str, Any], count: int) -> tuple[tuple[float, ...], ...]:
        """One vector for each of the ``count`` texts. Each item says by ``index`` which text it answers, and is put
        back there; a server that numbers none of them is taken to answer in the order asked."""
        items = [as_dict(item) for item in as_list(data.get("data"))]
        if len(items) != count:
            raise BrokenAnswerError("malformed")
        numbers = [item.get("index") for item in items]
        if all(number is None for number in numbers):
            order = list(range(count))
        else:
            order = [number for number in numbers if isinstance(number, int) and not isinstance(number, bool)]
            if sorted(order) != list(range(count)):  # one has none, one twice, or one that is no number
                raise BrokenAnswerError("malformed")
        placed = dict(zip(order, items, strict=True))
        return tuple(_numbers(placed[number].get("embedding")) for number in range(count))

    def _usage(self, data: Mapping[str, Any]) -> Usage:
        usage = as_dict(data.get("usage"))
        cached = tokens(as_dict(usage.get("prompt_tokens_details")).get("cached_tokens"))
        sent = tokens(usage.get("prompt_tokens")) or tokens(usage.get("total_tokens"))
        return Usage(input_tokens=sent, cached_input_tokens=cached)


class OpenAIEmbeddings(HttpEmbeddings, OpenAIProvider):
    pass


class MistralEmbeddings(HttpEmbeddings, MistralProvider):
    max_batch_texts = _texts_a_batch(64)
    max_batch_characters = 16_000

    def _size_parameter(self) -> str:
        return "" if self.model.startswith("mistral-embed") else "output_dimension"


class CompatibleEmbeddings(HttpEmbeddings, OpenAICompatibleProvider):
    path = "/embeddings"  # the base URL is the API's root, as for its chat calls
    max_batch_texts = _texts_a_batch(32)
    max_batch_characters = 500_000


class GeminiEmbeddings(HttpEmbeddings, GeminiProvider):
    max_batch_texts = _texts_a_batch(100)
    max_batch_characters = 1_000_000

    def _embed_call(self, texts: Sequence[str], purpose: EmbeddingPurpose, *, without: frozenset[str]) -> Call:
        document = purpose is EmbeddingPurpose.DOCUMENT
        config: dict[str, Any] = {}
        if "dimensions" not in without:
            config["outputDimensionality"] = EMBEDDING_DIMENSIONS
        # Asks for a text that is too long to be refused and not cut. The reference lists the field, Google's SDK says
        # this API does not take it, and no call was made to settle it: refused, it is left out from then on.
        if "autoTruncate" not in without:
            config["autoTruncate"] = False
        if "gemini-embedding-2" in self.model:  # no task type: the task is part of the text
            word = "title: none | text: " if document else "task: search result | query: "
            texts = [word + text for text in texts]
        else:
            config["taskType"] = "RETRIEVAL_DOCUMENT" if document else "RETRIEVAL_QUERY"
        configured = {"embedContentConfig": config} if config else {}
        requests = [
            {"model": f"models/{self.model}", "content": {"parts": [{"text": text}]}, **configured} for text in texts
        ]
        carries = frozenset({"dimensions", "autoTruncate"}) - without
        return Call(f"/v1beta/models/{self.model}:batchEmbedContents", {"requests": requests}, carries)

    def _vectors(self, data: Mapping[str, Any], count: int) -> tuple[tuple[float, ...], ...]:
        embeddings = as_list(data.get("embeddings"))
        if len(embeddings) != count:
            raise BrokenAnswerError("malformed")
        return tuple(_numbers(as_dict(item).get("values")) for item in embeddings)

    def _usage(self, data: Mapping[str, Any]) -> Usage:
        return Usage(input_tokens=tokens(as_dict(data.get("usageMetadata")).get("promptTokenCount")))


def _ending(failure: DomainError) -> DomainError:
    """What the last attempt's failure is raised as once an earlier one was lost, so that the call is counted."""
    if isinstance(failure, (ProviderRejectedError, ContextTooLongError)):
        # A refusal of the request itself stays what it is; its cause says that there is a lost attempt to count.
        failure.__cause__ = UnansweredError(_UNAVAILABLE)
        return failure
    return failure if isinstance(failure, UnansweredError) else UnansweredError(_UNAVAILABLE)


def _refused_field(status: int, error: ProviderError, verdict: Verdict, carried: frozenset[str]) -> str | None:
    """Which field of an embedding request the provider does not take, if the request carried it."""
    if status not in (400, 422) or verdict is not Verdict.REJECTED:
        return None
    said = f"{error.param} {error.message}".lower()
    if "dimensions" in carried and "dimension" in said:
        return "dimensions"
    # Only in words that say it is not taken: a refusal of a text that is too long may speak of it, and it stays then.
    if "autoTruncate" in carried and ("autotruncate" in said or "auto_truncate" in said) and says_not_taken(said):
        return "autoTruncate"
    return None


def _json_of(body: bytes) -> dict[str, Any]:
    try:
        data = json.loads(body)
    except (ValueError, RecursionError) as exc:
        raise BrokenAnswerError("malformed") from exc
    return as_dict(data)


def _numbers(value: Any) -> tuple[float, ...]:
    """A vector as numbers. NaN and infinity pass: the service refuses what has no length."""
    if not isinstance(value, list) or not value or not all(type(number) in (int, float) for number in value):
        raise BrokenAnswerError("malformed")
    try:
        return tuple(map(float, value))
    except OverflowError as exc:
        raise BrokenAnswerError("malformed") from exc
