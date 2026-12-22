"""Adapters for language model providers (spec §10.1): one file for each, so that an app keeps or deletes a provider
by itself.

- ``anthropic``, ``openai``, ``gemini``: each in its provider's own format;
- ``mistral``, ``openai_compatible``: the chat-completions format of ``chat_completions``, configured twice;
- ``embeddings``: the providers that embed, each its chat adapter with one more method;
- ``http``: what they all share (deadline, retries, errors, streams); ``translate``: how content changes shape;
- ``check``: the token-free connectivity check;
- ``usage``: the tokens used, in PostgreSQL;
- ``mock``: the deterministic mock of every port.
"""

from app.modules.llm.adapters.anthropic import AnthropicProvider
from app.modules.llm.adapters.check import HttpModelCheck
from app.modules.llm.adapters.embeddings import (
    CompatibleEmbeddings,
    GeminiEmbeddings,
    HttpEmbeddings,
    MistralEmbeddings,
    OpenAIEmbeddings,
)
from app.modules.llm.adapters.gemini import GeminiProvider
from app.modules.llm.adapters.http import HttpChatModel
from app.modules.llm.adapters.mistral import MistralProvider
from app.modules.llm.adapters.mock import MockChatModel, MockEmbeddingModel, MockLLMProvider
from app.modules.llm.adapters.openai import OpenAIProvider
from app.modules.llm.adapters.openai_compatible import OpenAICompatibleProvider
from app.modules.llm.adapters.usage import PgUsageRepository

__all__ = [
    "AnthropicProvider",
    "CompatibleEmbeddings",
    "GeminiEmbeddings",
    "GeminiProvider",
    "HttpChatModel",
    "HttpEmbeddings",
    "HttpModelCheck",
    "MistralEmbeddings",
    "MistralProvider",
    "MockChatModel",
    "MockEmbeddingModel",
    "MockLLMProvider",
    "OpenAICompatibleProvider",
    "OpenAIEmbeddings",
    "OpenAIProvider",
    "PgUsageRepository",
]
