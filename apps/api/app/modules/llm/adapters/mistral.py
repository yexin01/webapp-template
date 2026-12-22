"""Mistral's chat completions (LLM-16). Its wire format and errors stay here (ARCH-04).

From Mistral's API reference (read 2026-12-22; not exercised against an account here): ``POST
/v1/chat/completions`` with a bearer key; the limit is ``max_tokens``; a forced call is ``tool_choice: any``; a tool
result names its tool; structured output is ``response_format.json_schema``; a reasoning model's ``content`` is a
list with ``thinking`` chunks; a ``finish_reason`` of ``model_length`` or ``error`` besides OpenAI's; usage comes in
the stream's last chunk without being asked for; errors are ``{"object": "error", "type", "code"}``, ``402`` for
a payment that failed, code ``3059`` for a prompt too long. A tool call's ID is nine letters and digits (the reference's
examples; a server refuses another form), so an ID made elsewhere is mapped to one.

A user message that holds text beside its tool results is sent as ``tool`` turns and then a ``user`` turn. Third
parties report that Mistral answers that order with a ``400`` ("Unexpected role 'user' after role 'tool'"); its own
reference says nothing about it, and nobody here tried it.
"""

from __future__ import annotations

import hashlib
import re
import string
import uuid

from app.modules.llm.adapters.chat_completions import ChatCompletionsModel

_ID = re.compile(r"[a-zA-Z0-9]{9}")
_ALPHABET = string.ascii_letters + string.digits


class MistralProvider(ChatCompletionsModel):
    name = "mistral"
    default_base_url = "https://api.mistral.ai"
    completions_path = "/v1/chat/completions"
    required_choice = "any"
    names_tool_results = True

    def _path(self) -> str:
        return f"/v1/models/{self._model}"

    def call_id(self, call_id: str) -> str:
        if _ID.fullmatch(call_id):
            return call_id
        digest = hashlib.sha256(call_id.encode("utf-8", "surrogatepass")).digest()
        return "".join(_ALPHABET[byte % len(_ALPHABET)] for byte in digest[:9])

    def new_call_id(self) -> str:
        return uuid.uuid4().hex[:9]
