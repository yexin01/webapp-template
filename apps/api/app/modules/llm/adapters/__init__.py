"""Adapters for language model providers (spec §10.1): one file for each, so that an app keeps or deletes a provider
by itself.

- ``anthropic``, ``openai``, ``gemini``: each in its provider's own format;
- ``mistral``, ``openai_compatible``: the chat-completions format of ``chat_completions``, configured twice;
- ``http``: what they all share (deadline, retries, errors, streams); ``translate``: how content changes shape;
- ``check``: the token-free connectivity check;
- ``mock``: the deterministic mock of every port.
"""

from app.modules.llm.adapters.anthropic import AnthropicProvider
from app.modules.llm.adapters.check import HttpModelCheck
from app.modules.llm.adapters.gemini import GeminiProvider
from app.modules.llm.adapters.http import HttpChatModel
from app.modules.llm.adapters.mistral import MistralProvider
from app.modules.llm.adapters.mock import MockChatModel, MockEmbeddingModel, MockLLMProvider
from app.modules.llm.adapters.openai import OpenAIProvider
from app.modules.llm.adapters.openai_compatible import OpenAICompatibleProvider

__all__ = [
    "AnthropicProvider",
    "GeminiProvider",
    "HttpChatModel",
    "HttpModelCheck",
    "MistralProvider",
    "MockChatModel",
    "MockEmbeddingModel",
    "MockLLMProvider",
    "OpenAICompatibleProvider",
    "OpenAIProvider",
]
