"""Embeddings for the other modules: the only way to the configured embedding model (LLM-14)."""

from __future__ import annotations

import logging
import math
from collections.abc import Iterator, Sequence

from app.kernel.errors import DependencyUnavailableError, DomainError, NotConfiguredError, ProviderRejectedError
from app.modules.llm.domain import (
    EMBEDDING_DIMENSIONS,
    Caller,
    ContextTooLongError,
    EmbeddingPurpose,
    UnansweredError,
    Usage,
)
from app.modules.llm.ports import EmbeddingModel
from app.modules.llm.service.limits import Places
from app.modules.llm.service.usage import UsageMeter, charged

logger = logging.getLogger(__name__)

_UNUSABLE = "The embedding model did not give a usable answer. Try again."


class EmbeddingService:
    """Raises ``NotConfiguredError`` while no model is configured, and otherwise the errors of
    ``app.modules.llm.ports``.

    Every vector has ``EMBEDDING_DIMENSIONS`` numbers and length 1: a shorter one is filled with zeros, which changes
    no similarity, and a longer one is a ``ProviderRejectedError`` that names the model.

    Before any call: ``ValueError`` for an empty text (leave it out), ``ContextTooLongError`` for a text of more than
    ``max_input_characters``. ``ContextTooLongError`` too for one the provider refuses as too long; Ollama, and perhaps
    Gemini, cut such a text without a word, so keep a text under about 8,000 characters. The texts go to the provider
    in batches; before each, ``BudgetExceededError`` when the day's tokens are used up, and after it its tokens are
    counted (``usage``, LLM-15), so a list that fails halfway has its earlier batches counted, and
    ``embed_in_batches`` has handed their vectors over.

    Each batch takes a place of ``places``, which the generations share, for as long as its request runs:
    ``RateLimitedError`` when none is free, before the budget is asked and before the provider. There is no limit per
    user and minute: the feature that calls it brings its own (a permission, the user's rate). The day's budget is asked
    before each batch, so what can pass it is the batches under way."""

    def __init__(
        self,
        model: EmbeddingModel | None,
        *,
        usage: UsageMeter | None = None,
        max_input_characters: int | None = None,
        places: Places | None = None,
    ) -> None:
        self._model = model
        self._usage = usage
        self._max_input = max_input_characters
        self._places = places or Places()

    @property
    def available(self) -> bool:
        return self._model is not None

    @property
    def model(self) -> str | None:
        """Names the space the vectors lie in, ``<provider>/<model>``: vectors of two models are not comparable, so
        whoever stores one stores this beside it."""
        return f"{self._model.provider}/{self._model.model}" if self._model else None

    @property
    def dimensions(self) -> int | None:
        return EMBEDDING_DIMENSIONS if self._model else None

    def embed_documents(self, caller: Caller, texts: Sequence[str]) -> tuple[tuple[float, ...], ...]:
        """One vector per text, in their order: of texts that will be searched. All or nothing: a failure loses the
        vectors already paid for, so for a long list use ``embed_in_batches``."""
        return tuple(vector for part in self.embed_in_batches(caller, texts) for vector in part)

    def embed_in_batches(self, caller: Caller, texts: Sequence[str]) -> Iterator[tuple[tuple[float, ...], ...]]:
        """The vectors of ``texts`` in their order, one request to the provider at a time: whoever stores each part
        before asking for the next keeps what was paid for when a later request fails, and pays for nothing more once
        it stops asking."""
        if texts:
            yield from self._embed(caller, texts, EmbeddingPurpose.DOCUMENT)

    def embed_query(self, caller: Caller, text: str) -> tuple[float, ...]:
        """The vector of a question, to compare with those of ``embed_documents``."""
        return next(self._embed(caller, [text], EmbeddingPurpose.QUERY))[0]

    def _embed(
        self, caller: Caller, texts: Sequence[str], purpose: EmbeddingPurpose
    ) -> Iterator[tuple[tuple[float, ...], ...]]:
        model = self._configured()
        empty = next((i for i, text in enumerate(texts) if not text), None)
        if empty is not None:  # a mistake of the calling code, which a provider would answer by refusing the batch
            raise ValueError(f"texts[{empty}] is empty: there is nothing to make a vector of")
        if self._max_input is not None and any(len(text) > self._max_input for text in texts):
            raise ContextTooLongError()
        # Cut before the first request, so that what a caller does with its list between two parts changes nothing.
        for batch in list(_batches(texts, model.max_batch_texts, model.max_batch_characters)):
            # A place for this one request, given back before its vectors are handed over: a caller that stores them
            # holds nothing that another call waits for.
            release = self._places.take()
            try:
                vectors = self._request(caller, model, batch, purpose)
            finally:
                release()
            yield vectors

    def _request(
        self, caller: Caller, model: EmbeddingModel, batch: list[str], purpose: EmbeddingPurpose
    ) -> tuple[tuple[float, ...], ...]:
        if self._usage is not None:
            self._usage.check(caller)
        sent = sum(map(len, batch))
        try:
            answer = model.embed(batch, purpose)
        except DomainError as error:
            # Lost, or refused after an attempt that was lost: that one may have run and be billed.
            lost = error if isinstance(error, UnansweredError) else error.__cause__
            if isinstance(lost, UnansweredError):
                self._count(caller, model, lost.usage, sent)
            raise
        except Exception:  # anything else: the request may have run and been billed, as for an answer
            self._count(caller, model, Usage(), sent)
            raise
        self._count(caller, model, answer.usage, sent)  # before the vectors are read: it ran and is billed
        return tuple(_fitted(vector, f"{model.provider}/{model.model}") for vector in answer.vectors)

    def _count(self, caller: Caller, model: EmbeddingModel, used: Usage, sent: int) -> None:
        if self._usage is not None:
            self._usage.record(caller, model.provider, model.model, charged(used, sent=sent, written=0))

    def _configured(self) -> EmbeddingModel:
        if self._model is None:
            raise NotConfiguredError("No embedding model is configured in this environment.")
        return self._model


def _batches(texts: Sequence[str], most_texts: int, most_characters: int) -> Iterator[list[str]]:
    """``texts`` in their order, cut where a batch would hold too many; a text longer than a batch may be goes
    alone, and the provider says whether it can read it."""
    batch: list[str] = []
    size = 0
    for text in texts:
        if batch and (len(batch) == most_texts or size + len(text) > most_characters):
            yield batch
            batch, size = [], 0
        batch.append(text)
        size += len(text)
    if batch:
        yield batch


def _fitted(vector: tuple[float, ...], model: str) -> tuple[float, ...]:
    """``vector`` with ``EMBEDDING_DIMENSIONS`` numbers and length 1."""
    if len(vector) > EMBEDDING_DIMENSIONS:
        logger.warning("llm_embedding_unusable", extra={"model": model, "dimensions": len(vector)})
        raise ProviderRejectedError(
            f"The embedding model {model} returns {len(vector)} numbers and this application keeps "
            f"{EMBEDDING_DIMENSIONS}. Choose a model that returns at most {EMBEDDING_DIMENSIONS}."
        )
    length = math.hypot(*vector)
    if not (length > 0 and math.isfinite(length)):  # zeros, NaN or infinity: no direction to compare
        logger.warning("llm_embedding_unusable", extra={"model": model, "dimensions": len(vector)})
        raise DependencyUnavailableError(_UNUSABLE)
    return tuple(number / length for number in vector) + (0.0,) * (EMBEDDING_DIMENSIONS - len(vector))
