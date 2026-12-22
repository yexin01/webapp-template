"""Ports of the language model providers. Adapters translate every provider to these shapes (LLM-01, LLM-02, LLM-11).

What an adapter raises is one of the kernel's errors, never the provider's: ``DependencyUnavailableError`` when the
provider did not answer in time, is overloaded or limits this key's rate; ``BudgetExceededError`` when the account has
no quota left; ``ProviderRejectedError`` when it refuses the key, the model or a request the server built;
``ContextTooLongError`` when the input is longer than the model reads.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from datetime import date
from typing import Protocol
from uuid import UUID

from app.modules.llm.domain import (
    Caller,
    ChatRequest,
    ChatResult,
    EmbeddingPurpose,
    Embeddings,
    FeatureUsage,
    LLMCheckResult,
    ModelEvent,
    Usage,
)


class LLMProvider(Protocol):
    @property
    def name(self) -> str: ...
    def check(self) -> LLMCheckResult: ...


class ChatModel(Protocol):
    """One configured model that writes text and asks for tools.

    A tool loop ends with the same tools and ``ToolChoice.NONE``, never by leaving the tools out: the answer to it
    has no tool call, and no text is an answer too."""

    @property
    def provider(self) -> str: ...
    @property
    def model(self) -> str: ...

    def complete(self, request: ChatRequest) -> ChatResult: ...

    def stream(self, request: ChatRequest) -> Iterator[ModelEvent]:
        """The answer as it is written: any number of ``TextDelta``, then one ``Completed``, and among them
        ``Counted`` whenever the provider says what it has used by then. A stream that ends without its last event
        raises. Closing the iterator closes the connection."""
        ...


class EmbeddingModel(Protocol):
    """One configured model that turns texts into vectors."""

    @property
    def provider(self) -> str: ...
    @property
    def model(self) -> str: ...
    @property
    def max_batch_texts(self) -> int: ...
    @property
    def max_batch_characters(self) -> int: ...

    def embed(self, texts: Sequence[str], purpose: EmbeddingPurpose) -> Embeddings:
        """One vector per text, in their order, of one batch: at most ``max_batch_texts`` texts, and at most
        ``max_batch_characters`` characters unless it is a single text. The numbers are the provider's own: the
        service checks, fills and normalizes them."""
        ...


class UsageStore(Protocol):
    """The tokens used, per day (UTC). ``add`` and ``prune`` run as the worker; the reads of one user's usage run
    as the request role too."""

    def add(self, day: date, caller: Caller, provider: str, model: str, usage: Usage) -> None:
        """One call, added to the user's row and to the day's total for everyone."""
        ...

    def tokens(self, day: date, user_id: UUID | None) -> tuple[int, int]:
        """The tokens of ``day``: the user's, and everyone's."""
        ...

    def by_feature(self, day: date, user_id: UUID) -> Sequence[FeatureUsage]: ...

    def prune(self, before: date, limit: int) -> int:
        """Delete up to ``limit`` rows of days before ``before``; returns how many were deleted."""
        ...
