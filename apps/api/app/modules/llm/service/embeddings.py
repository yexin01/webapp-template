"""Embeddings for the other modules: the only way to the configured embedding model (LLM-14)."""

from __future__ import annotations

from collections.abc import Iterator, Sequence

from app.kernel.errors import NotConfiguredError
from app.modules.llm.domain import Caller, EmbeddingPurpose
from app.modules.llm.ports import EmbeddingModel


class EmbeddingService:
    """Raises ``NotConfiguredError`` while no model is configured, and otherwise the errors of
    ``app.modules.llm.ports``."""

    def __init__(self, model: EmbeddingModel | None) -> None:
        self._model = model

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
        return self._model.dimensions if self._model else None

    def embed_documents(self, caller: Caller, texts: Sequence[str]) -> tuple[tuple[float, ...], ...]:
        """One vector per text, in their order: of texts that will be searched."""
        return self._configured().embed(texts, EmbeddingPurpose.DOCUMENT).vectors if texts else ()

    def embed_in_batches(self, caller: Caller, texts: Sequence[str]) -> Iterator[tuple[tuple[float, ...], ...]]:
        """The vectors of ``texts`` in their order, one request to the provider at a time: whoever stores each part
        before asking for the next keeps what was paid for when a later request fails, and pays for nothing more once
        it stops asking."""
        if not texts:
            return
        model = self._configured()
        size = getattr(model, "max_batch_texts", None) or len(texts)
        for start in range(0, len(texts), size):
            yield model.embed(texts[start : start + size], EmbeddingPurpose.DOCUMENT).vectors

    def embed_query(self, caller: Caller, text: str) -> tuple[float, ...]:
        """The vector of a question, to compare with those of ``embed_documents``."""
        return self._configured().embed([text], EmbeddingPurpose.QUERY).vectors[0]

    def _configured(self) -> EmbeddingModel:
        if self._model is None:
            raise NotConfiguredError("No embedding model is configured in this environment.")
        return self._model
