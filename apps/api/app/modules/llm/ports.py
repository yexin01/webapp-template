"""Ports of the language model providers. Adapters translate every provider to these shapes (LLM-01, LLM-02, LLM-11).

What an adapter raises is one of the kernel's errors, never the provider's: ``DependencyUnavailableError`` when the
provider did not answer in time, is overloaded or limits this key's rate; ``BudgetExceededError`` when the account has
no quota left; ``ProviderRejectedError`` when it refuses the key, the model or a request the server built;
``ContextTooLongError`` when the input is longer than the model reads.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import Protocol

from app.modules.llm.domain import ChatEvent, ChatRequest, ChatResult, EmbeddingPurpose, Embeddings, LLMCheckResult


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

    def stream(self, request: ChatRequest) -> Iterator[ChatEvent]:
        """The answer as it is written: any number of ``TextDelta``, then one ``Completed``. A stream that ends
        without its last event raises. Closing the iterator closes the connection."""
        ...


class EmbeddingModel(Protocol):
    """One configured model that turns texts into vectors of ``dimensions`` numbers."""

    @property
    def provider(self) -> str: ...
    @property
    def model(self) -> str: ...
    @property
    def dimensions(self) -> int: ...

    def embed(self, texts: Sequence[str], purpose: EmbeddingPurpose) -> Embeddings: ...
