"""What a provider's refusal says, and what it means for the caller (LLM-02).

A provider's words are read to tell the errors apart and go no further: the kernel's error that stands for each of
them carries only the application's words.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import Enum, auto
from typing import Any

from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    DomainError,
    ProviderRejectedError,
)
from app.modules.llm.adapters.translate import as_dict
from app.modules.llm.domain import ContextTooLongError

_QUOTA_RETRY_SECONDS = 3_600  # when to try again after a used-up quota: nothing says when it returns
_IDENTIFIER = re.compile(r"[A-Za-z0-9_.\-]{1,64}")

_BUSY = "The language model is busy. Try again shortly."
UNAVAILABLE_WORDS = "The language model is temporarily unavailable. Try again."
_REJECTED = "The language model refused the request. An operator has to check how it is set up."

_QUOTA_CODES = frozenset(
    {
        "insufficient_quota",
        "credit_balance_exhausted",
        "organization_spend_limit_exceeded",
        "project_spend_limit_exceeded",
        "api_key_spend_limit_exceeded",
        "organization_usage_limit_exceeded",
    }
)
_TOO_LONG_CODES = frozenset({"context_length_exceeded", "3059"})  # OpenAI's, and Mistral's
_TOO_LONG_WORDS = (
    "prompt is too long",
    "prompt too long",
    "maximum context length",
    "context window",
    "exceed context limit",
    "input token count",
    "exceeds the maximum number of tokens",
)
_FILTER_CODES = frozenset({"content_filter", "content_policy_violation"})
_FILTER_WORDS = ("content filtering policy", "content management policy", "safety system", "usage policy")
_BUSY_KINDS = frozenset({"rate_limit_error", "rate_limit_exceeded", "rate_limited", "RESOURCE_EXHAUSTED"})
_OVERLOADED_KINDS = frozenset({"overloaded_error", "service_unavailable_error", "server_is_overloaded", "UNAVAILABLE"})

# The words a refusal uses for a part of a request, in the order they are looked for. The first four belong to the
# model and stay left out; a schema belongs to one request.
_PARTS = {
    "temperature": ("temperature",),
    "tool_choice": ("tool_choice", "tool choice", "toolconfig", "tool_config", "function_calling_config"),
    "max_tokens": ("max_completion_tokens",),
    "stream_options": ("stream_options",),
    "schema": ("response_format", "responseformat", "response_schema", "output_config", "text.format", "json_schema"),
}
OF_THE_REQUEST = frozenset({"schema"})


class Verdict(Enum):
    """What a provider's error means for the caller."""

    QUOTA = auto()  # the account's quota or credit is used up
    TOO_LONG = auto()  # the model cannot read this much
    FILTERED = auto()  # a content filter refused it: an answer, not a failure
    BUSY = auto()  # this key's rate is limited: not run
    OVERLOADED = auto()  # not run
    REJECTED = auto()  # the key, the model or the request is refused
    UNAVAILABLE = auto()  # anything else: it may have run


@dataclass(frozen=True, slots=True)
class ProviderError:
    """What a provider said went wrong. ``message`` is read to tell the errors apart and goes no further."""

    status: int | None  # None for an error inside a stream or an answer
    kind: str = ""
    code: str = ""
    param: str = ""
    message: str = ""
    details: Any = None

    @property
    def identifier(self) -> str:
        """The error's name for a log line: bounded, so that a provider can put nothing else there."""
        return next((value for value in (self.kind, self.code) if _IDENTIFIER.fullmatch(value)), "unknown")


def _text(value: Any) -> str:
    return str(value) if isinstance(value, (str, int)) and not isinstance(value, bool) else ""


def provider_error(status: int | None, body: Any) -> ProviderError:
    """The error in ``body``, in any of the shapes the providers and the compatible servers use."""
    outer = as_dict(body)
    inner = outer.get("error")
    if isinstance(inner, str):
        return ProviderError(status, message=inner)
    error = inner if isinstance(inner, dict) else outer
    said = error.get("message") or error.get("detail") or ""
    return ProviderError(
        status,
        kind=_text(error.get("type")) or _text(error.get("status")),
        code=_text(error.get("code")),
        param=_text(error.get("param")),
        message=said if isinstance(said, str) else json.dumps(said),
        details=error.get("details"),
    )


class ReportedError(Exception):
    """An error that arrived inside a stream or a whole answer."""

    def __init__(self, error: ProviderError) -> None:
        super().__init__(error.identifier)
        self.error = error


def verdict_of(error: ProviderError) -> Verdict:
    """What ``error`` means, by what the providers have in common. An adapter adds its provider's own signs."""
    status, words = error.status, error.message.lower()
    refusal = status in (400, 422, None)
    if status == 402 or error.code in _QUOTA_CODES or error.kind in _QUOTA_CODES:
        return Verdict.QUOTA
    if status == 413 or error.code in _TOO_LONG_CODES or (refusal and any(w in words for w in _TOO_LONG_WORDS)):
        return Verdict.TOO_LONG
    if error.code in _FILTER_CODES or error.kind in _FILTER_CODES:
        return Verdict.FILTERED
    if refusal and any(sign in words for sign in _FILTER_WORDS):
        return Verdict.FILTERED
    if status == 429 or error.kind in _BUSY_KINDS or error.code in _BUSY_KINDS:
        return Verdict.BUSY
    if status == 503 or error.kind in _OVERLOADED_KINDS or error.code in _OVERLOADED_KINDS:
        return Verdict.OVERLOADED
    if status is not None and status != 408 and 300 <= status < 500:
        return Verdict.REJECTED  # a redirect too: it is never followed
    return Verdict.UNAVAILABLE


def refused_part(error: ProviderError, carried: frozenset[str]) -> str | None:
    """Which part of the request the refusal is about, if the request carried it."""
    said = f"{error.param} {error.message}".lower()
    return next((part for part, words in _PARTS.items() if part in carried and any(w in said for w in words)), None)


def exception_for(verdict: Verdict) -> DomainError:
    """The kernel's error for ``verdict``."""
    match verdict:
        case Verdict.QUOTA:
            return BudgetExceededError(_QUOTA_RETRY_SECONDS)
        case Verdict.TOO_LONG:
            return ContextTooLongError()
        case Verdict.BUSY:
            return DependencyUnavailableError(_BUSY)
        case Verdict.REJECTED:
            return ProviderRejectedError(_REJECTED)
        case _:
            return DependencyUnavailableError(UNAVAILABLE_WORDS)
