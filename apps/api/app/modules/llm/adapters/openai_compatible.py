"""Any server that speaks OpenAI's chat completions: Ollama, vLLM, llama.cpp, LM Studio, a gateway (LLM-16).

``LLM_BASE_URL`` is its API root, the URL that ``/chat/completions`` is added to (``http://localhost:11434/v1``), and
a key is optional. The format follows OpenAI's reference (read 2026-12-22; no server was contacted here): the limit
is ``max_tokens``, which most servers take, and ``max_completion_tokens`` for one that refuses it; the stream is
asked for its usage with ``stream_options``.

The check asks ``GET /models/{model}``, and where a server has no such route (vLLM and llama.cpp list models only) it
looks for the model in ``GET /models``. An Ollama model named without its tag is listed with ``:latest``.
"""

from __future__ import annotations

import json
import time

import httpx

from app.modules.llm.adapters.chat_completions import ChatCompletionsModel
from app.modules.llm.adapters.http import BrokenAnswerError, raw_chunks
from app.modules.llm.adapters.translate import as_dict, as_list

_MAX_LIST_BYTES = 4 * 1024 * 1024


class OpenAICompatibleProvider(ChatCompletionsModel):
    name = "openai_compatible"
    request_id_header = "x-request-id"
    asks_for_stream_usage = True

    def _path(self) -> str:
        return f"/models/{self._model}"

    def _probe(self, deadline: float) -> tuple[str | None, str | None]:
        error, request_id = super()._probe(deadline)
        if error == "invalid_request" and self._listed(deadline):
            return None, None
        return error, request_id

    def _listed(self, deadline: float) -> bool:
        try:
            remaining = max(deadline - time.monotonic(), 0.001)
            with self._client.stream("GET", "/models", timeout=remaining) as response:
                if response.status_code != 200:
                    return False
                read = bytearray()
                for chunk in raw_chunks(response):
                    read += chunk
                    if len(read) > _MAX_LIST_BYTES:
                        return False
            listed = {as_dict(model).get("id") for model in as_list(as_dict(json.loads(bytes(read))).get("data"))}
        except (httpx.HTTPError, BrokenAnswerError, ValueError, RecursionError):
            return False
        return self._model in listed or f"{self._model}:latest" in listed
