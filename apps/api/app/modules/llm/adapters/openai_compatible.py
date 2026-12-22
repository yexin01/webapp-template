"""Any server that speaks OpenAI's chat completions: Ollama, vLLM, llama.cpp, LM Studio, a gateway (LLM-16).

``LLM_BASE_URL`` is its API root, the URL that ``/chat/completions`` is added to (``http://localhost:11434/v1``), and
a key is optional. The format follows OpenAI's reference (read 2026-12-22; no server was contacted here): the limit
is ``max_tokens``, which most servers take, and ``max_completion_tokens`` for one that refuses it; the stream is
asked for its usage with ``stream_options``.

The check asks ``GET /models/{model}``. A ``200`` counts only when it is that model's object: LM Studio answers a
route it does not have with a ``200`` and an ``error`` (a user report on its tracker, read 2026-12-22). Else, as for a
server without the route (vLLM and llama.cpp list models only), the model is looked for in ``GET /models``. An Ollama
model named without its tag is listed with ``:latest``.
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any

import httpx

from app.modules.llm.adapters.chat_completions import ChatCompletionsModel
from app.modules.llm.adapters.errors import ProviderError, Verdict
from app.modules.llm.adapters.http import BrokenAnswerError, read_bounded
from app.modules.llm.adapters.translate import as_dict, as_list, as_str
from app.modules.llm.domain import Message

_MAX_LIST_BYTES = 4 * 1024 * 1024
# OpenRouter names what went wrong in ``error.metadata.error_type``, "the field to rely on" (its errors page, read
# 2026-12-22).
_TYPES = {
    "context_length_exceeded": Verdict.TOO_LONG,
    "content_policy_violation": Verdict.FILTERED,
    "refusal": Verdict.FILTERED,
    "rate_limit_exceeded": Verdict.BUSY,
}


class OpenAICompatibleProvider(ChatCompletionsModel):
    name = "openai_compatible"
    request_id_header = "x-request-id"
    asks_for_stream_usage = True
    # A server in this format, or a gateway in front of one, may say ``529`` for overloaded, as Anthropic does.
    retried_statuses = frozenset({429, 503, 529})

    def __init__(self, *, base_url: str | None = None, **options: Any) -> None:
        super().__init__(base_url=base_url, **options)
        # Any server can be behind the same name and model, so what one returned goes back to it alone (LLM-16). A
        # digest of its URL is kept with the answer, not the URL, which may name a host of one's own network.
        self._server = hashlib.sha256((base_url or "").rstrip("/").encode()).hexdigest()[:16]

    def _kept(self, content: Any) -> Any:
        return {"server": self._server, "content": content}

    def _own_content(self, message: Message) -> Any:
        kept = as_dict(super()._own_content(message))
        return kept.get("content") if kept.get("server") == self._server else None

    def _verdict(self, error: ProviderError) -> Verdict:
        said = as_dict(error.metadata)
        if typed := _TYPES.get(as_str(said.get("error_type"))):
            return typed
        limit = as_str(said.get("limit_source"))
        if limit.endswith("in_flight_budget"):  # what calls in flight hold of a budget: it comes back
            return Verdict.BUSY
        if limit.endswith(("_budget", "_limit")):  # a budget of the key, the workspace or a guardrail is spent
            return Verdict.QUOTA
        if error.status == 529:
            return Verdict.OVERLOADED
        return super()._verdict(error)

    def _path(self) -> str:
        return f"/models/{self._model}"

    def _doubt(self, response: httpx.Response, deadline: float) -> str | None:
        try:
            found = _read_json(response, deadline)
        except BrokenAnswerError as exc:
            return "timeout" if str(exc) == "timeout" else "invalid_request"
        return None if as_str(as_dict(found).get("id")) in self._names() else "invalid_request"

    def _names(self) -> set[str]:
        """How a server may name the configured model."""
        return {self._model, f"{self._model}:latest"}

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
                found = _read_json(response, deadline)
        except (httpx.HTTPError, BrokenAnswerError):
            return False
        return any(as_str(as_dict(model).get("id")) in self._names() for model in as_list(as_dict(found).get("data")))


def _read_json(response: httpx.Response, deadline: float) -> Any:
    """The body of an answer to the check, within the bounds of every body; None if it is not JSON."""
    read = b"".join(read_bounded(response, deadline, _MAX_LIST_BYTES))
    try:
        return json.loads(read)
    except (ValueError, RecursionError):
        return None
