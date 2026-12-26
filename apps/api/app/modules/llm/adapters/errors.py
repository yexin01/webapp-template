"""What a provider's refusal says, and what it means for the caller (LLM-02).

A provider's words are read to tell the errors apart and go no further: the kernel's error that stands for each of
them carries only the application's words. Codes and types decide first. Words count only where they cannot be the
user's own, which a refusal may quote: at the start of the provider's message, or as a whole phrase of its
documentation. What a list of problems quotes as ``input`` is never read.

The wording comes from the providers' documentation and SDKs and from the compatible servers' known messages (read
2026-12-22); no provider was called.
"""

from __future__ import annotations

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
from app.modules.llm.adapters.translate import as_dict, as_list, as_str
from app.modules.llm.domain import BusyError, ContextTooLongError, Usage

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
_TOO_LONG_KINDS = frozenset({"exceed_context_size_error"})  # llama.cpp's
_TOO_LONG_STARTS = (
    "prompt is too long",  # Anthropic
    "input length and `max_tokens` exceed context limit",  # Anthropic
    "this model's maximum context length is",  # OpenAI, vLLM and others
    "this endpoint's maximum context length is",  # OpenRouter
    "your input exceeds the context window",  # OpenAI
    "the input token count",  # Gemini
    "input token count",
    "the request exceeds the available context size",  # llama.cpp
    "prompt too long",
)
# Openings that hold a number, matched at the start of the message like the ones above.
_TOO_LONG_PATTERN = re.compile(
    r"prompt contains \d+ tokens.{0,80}?too large for model"  # Mistral
    # vLLM, when the input and the output limit do not fit together (``serving_engine.py`` of v0.12.0, read 2026-12-22)
    r"|'max_tokens' or 'max_completion_tokens' is too large: \d+\. this model's maximum context length is",
    re.S,
)
# The sentences that name both the output limit that was asked for and the model's context length, as they start. Where
# the first is at least the second, no text would be short enough: the setup is wrong, not the user's text.
_ASKED_AND_CONTEXT = (
    re.compile(  # vLLM's, as above
        r"'max_tokens' or 'max_completion_tokens' is too large: (?P<asked>\d{1,12})\."
        r" this model's maximum context length is (?P<context>\d{1,12})(?!\d)"
    ),
    re.compile(  # the older one of OpenAI's format: "(A in the messages, B in the completion)"
        r"this model's maximum context length is (?P<context>\d{1,12}) tokens\b"
        r"[^()]{0,120}\([^()]{0,120}?\b(?P<asked>\d{1,12}) in the completion\)"
    ),
)
_FILTER_CODES = frozenset(
    {"content_filter", "content_policy_violation", "bio_policy", "misalignment_policy_violation"}
    | {"image_content_policy_violation"}
)
_FILTER_STARTS = (
    "output blocked by content filtering policy",  # Anthropic
    "invalid prompt: your prompt was flagged as potentially violating our usage policy",  # OpenAI
    "your request was rejected as a result of our safety system",  # OpenAI
    "the response was filtered due to the prompt triggering",  # Azure's OpenAI
)
_BUSY_KINDS = frozenset({"rate_limit_error", "rate_limit_exceeded", "rate_limited", "RESOURCE_EXHAUSTED"})
_OVERLOADED_KINDS = frozenset({"overloaded_error", "service_unavailable_error", "server_is_overloaded", "UNAVAILABLE"})

# The parts of a request that a model may refuse, as each provider names them. All but the schema, which belongs to one
# request, are left out from then on.
_NAMES = {
    "temperature": r"temperature",
    "tool_choice": r"tool[_ ]choice|tool_?config(?:\.function_?calling_?config)?(?:\.mode)?"
    r"|function_?calling_?config(?:\.mode)?",
    "max_tokens": r"max_tokens",  # the older name: a server that does not take it gets the newer one
    "stream_options": r"stream_options",
    # Before the schema, which Anthropic takes in the same field: a refusal of the whole field means the effort first,
    # without which the answer is still asked for in the same way.
    "effort": r"output_config\.effort|output_config(?!\.)|effort",
    "schema": r"response[_ ]?format|response_?schema|output_config|text\.format|json_schema",
}
OF_THE_REQUEST = frozenset({"schema"})
# Parts that any message about them refuses, however it is worded. A schema is then asked for in words. An effort is
# always one of the API's levels, so what is wrong with it is that this model or endpoint does not take it.
_IN_ANY_WAY = OF_THE_REQUEST | {"effort"}
# Whole phrases of a provider's documentation that refuse a part without starting with its name.
_PHRASES = {
    "tool_choice": ("tool_choice forces tool use",),  # Anthropic, with thinking
    "schema": ("invalid schema for response_format", "invalid schema for text.format"),  # OpenAI
}
_UNSUPPORTED_CODES = frozenset({"unsupported_parameter", "unsupported_value", "unknown_parameter"})
_NOT_TAKEN = (
    r"(?:not (?:yet )?supported|unsupported|not allowed|not permitted|not available|deprecated|no longer supported"
    r"|does not support|doesn't support|may only be set|unknown (?:name|field|parameter)|unrecognized"
    r"|cannot find field)"
)
# How a message starts that says so before it names the part.
_SAYS_FIRST = (
    r"(?:invalid json payload received\.\s*)?"
    r"(?:unsupported (?:parameter|value)|unknown (?:name|parameter|field)|extra inputs are not permitted"
    r"|unrecognized (?:request )?(?:argument|parameter|field)(?: supplied)?)"
)
_SAYS_OF_THE_MODEL = r"(?:this|the) (?:model|endpoint|server)\b[^.]{0,80}?(?:does not|doesn't) support"
# A value that is too large or too small says nothing against the parameter itself. A schema is another matter: one
# that is too large or too deep is refused, and is then asked for in words.
_OUT_OF_RANGE = re.compile(
    r"less than or equal|greater than or equal|must be between|out of range|too (?:large|high|small|low)"
    r"|at (?:most|least) \d|(?:above|below) the (?:maximum|minimum)"
    r"|(?:greater|less|higher|lower|more) than -?\d|must be (?:in|within) [\[(]\s*-?\d"  # a list of values is no range
)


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
    metadata: Any = None  # OpenRouter's ``error.metadata``; only codes are read from it
    unfinished: bool = False  # the model did not generate what was asked (Groq's ``failed_generation``)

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
    message, listed = _words(error.get("message") or error.get("detail"))
    named, described = _violation(error.get("details"))
    return ProviderError(
        status,
        kind=_text(error.get("type")) or _text(error.get("status")),
        code=_text(error.get("code")),
        param=_text(error.get("param")) or listed or named,
        message="\n".join(part for part in (message, described) if part),
        details=error.get("details"),
        metadata=error.get("metadata"),
        unfinished="failed_generation" in error,
    )


def _words(said: Any) -> tuple[str, str]:
    """The provider's words and the field they name: of a message, or of a list of problems as FastAPI's servers send
    one, whose quoted ``input`` is the user's own and is left out."""
    if isinstance(said, str):
        return said, ""
    problems = [as_dict(problem) for problem in as_list(said) or [said]]
    message = "; ".join(filter(None, (as_str(problem.get("msg")) for problem in problems)))
    return message, ".".join(_text(key) for key in as_list(problems[0].get("loc")))


def _violation(details: Any) -> tuple[str, str]:
    """The field Google's error names, and what it says of it."""
    for detail in map(as_dict, as_list(details)):
        for violation in map(as_dict, as_list(detail.get("fieldViolations"))):
            return as_str(violation.get("field")), as_str(violation.get("description"))
    return "", ""


class ReportedError(Exception):
    """An error that arrived inside a stream or a whole answer, with the tokens counted by then."""

    def __init__(self, error: ProviderError, usage: Usage | None = None) -> None:
        super().__init__(error.identifier)
        self.error = error
        self.usage = usage or Usage()


def verdict_of(error: ProviderError) -> Verdict:
    """What ``error`` means, by what the providers have in common. An adapter adds its provider's own signs."""
    status, said = error.status, _said(error.message)
    refusal = status in (400, 422, None)
    if error.unfinished:  # a fault of the generation, under a status that would blame the request
        return Verdict.UNAVAILABLE
    if status == 402 or error.code in _QUOTA_CODES or error.kind in _QUOTA_CODES:
        return Verdict.QUOTA
    if refusal and _leaves_no_room(said):  # before the codes, which say "too long" of this too
        return Verdict.REJECTED
    if (
        status == 413
        or error.code in _TOO_LONG_CODES
        or error.kind in _TOO_LONG_KINDS
        or (refusal and (said.startswith(_TOO_LONG_STARTS) or _TOO_LONG_PATTERN.match(said)))
    ):
        return Verdict.TOO_LONG
    if error.code in _FILTER_CODES or error.kind in _FILTER_CODES or (refusal and said.startswith(_FILTER_STARTS)):
        return Verdict.FILTERED
    if status == 429 or error.kind in _BUSY_KINDS or error.code in _BUSY_KINDS:
        return Verdict.BUSY
    if status == 503 or error.kind in _OVERLOADED_KINDS or error.code in _OVERLOADED_KINDS:
        return Verdict.OVERLOADED
    if status is not None and status != 408 and 300 <= status < 500:
        return Verdict.REJECTED  # a redirect too: it is never followed
    return Verdict.UNAVAILABLE


def _leaves_no_room(said: str) -> bool:
    """Whether a message says that the output limit alone takes the model's whole context."""
    named = (sentence.match(said) for sentence in _ASKED_AND_CONTEXT)
    return any(found is not None and int(found["asked"]) >= int(found["context"]) for found in named)


def refused_part(error: ProviderError, carried: frozenset[str]) -> str | None:
    """Which part of the request the provider does not take, if the request carried it. Where the provider names a
    ``param`` (or its like), that decides; else its words do, at the start of its message or as a documented phrase.
    Either way they must say that the part is not taken: a value out of range, or any other fault, leaves it in."""
    said, param = _said(error.message), _named(error.param)
    # Caching changes what an answer costs and not what it says: however the field is refused, the request goes without.
    if "cache_control" in carried and "cache_control" in f"{param} {said}":
        return "cache_control"
    code = error.code in _UNSUPPORTED_CODES
    ranged = not code and _OUT_OF_RANGE.search(said) is not None
    for part, names in _NAMES.items():
        if part not in carried or (ranged and part not in _IN_ANY_WAY):
            continue
        if param:
            if re.match(rf"(?:{names})(?![a-z0-9_])", param) and (
                part in _IN_ANY_WAY or code or re.search(_NOT_TAKEN, said)
            ):
                return part
        elif _starts_by_refusing(said, part, names):
            return part
    return None


def says_not_taken(said: str) -> bool:
    """Whether words, in lower case, say that something of a request is not taken."""
    return re.search(_NOT_TAKEN, said) is not None


def _said(message: str) -> str:
    """A message as it is matched: in lower case, without the path Google's messages start with."""
    return re.sub(r"^[\s*]*(?:generatecontentrequest\.)?(?:generation_?config\.)?", "", message.lower())


def _named(param: str) -> str:
    """A field's name as it is matched, without the body and request it is in. The configuration alone is no name:
    Google names it whichever of its fields is meant, and says which in its words."""
    name = re.sub(r"^(?:body\.|generate_?content_?request\.)*", "", param.lower())
    return re.sub(r"^generation_?config(?:\.|$)", "", name)


def _starts_by_refusing(said: str, part: str, names: str) -> bool:
    """Whether a message without a ``param`` refuses ``part``: it starts with the part's name and says it is not
    taken, starts by saying so and names the part, or holds a documented phrase."""
    name = rf"['\"`]?(?:{names})(?![a-z0-9_])"
    if part in _IN_ANY_WAY and re.match(name, said):
        return True
    return bool(
        re.match(rf"{name}[\w.\[\]]*['\"`]?[\s:,].{{0,120}}?{_NOT_TAKEN}", said, re.S)
        or re.match(rf"{_SAYS_FIRST}\s*(?::\s*)?{name}", said)
        or re.match(rf"{_SAYS_OF_THE_MODEL} (?:the )?(?:parameter )?{name}", said)
        or any(phrase in said for phrase in _PHRASES.get(part, ()))
    )


# Statuses by which something between here and the model says that it lost the answer of a request it had passed on: a
# gateway's 502 and 504, and Cloudflare's 520 to 524.
_ANSWER_LOST = frozenset({502, 504, 520, 521, 522, 523, 524})


def may_have_run(error: ProviderError) -> bool:
    """Whether a request that was refused with a status may have run all the same, and be billed (LLM-15): its answer
    was lost on the way, or the provider says that the model failed while writing it. A ``500``, ``503`` or ``529`` is
    the provider's own word that it failed or did not start."""
    return error.status in _ANSWER_LOST or error.unfinished


def exception_for(verdict: Verdict, retry_after: float | None = None) -> DomainError:
    """The kernel's error for ``verdict``; ``retry_after`` is the wait the provider asked for, which the error of a busy
    one passes on."""
    match verdict:
        case Verdict.QUOTA:
            return BudgetExceededError(_QUOTA_RETRY_SECONDS)
        case Verdict.TOO_LONG:
            return ContextTooLongError()
        case Verdict.BUSY:
            return BusyError(_BUSY, retry_after_seconds=retry_after)
        case Verdict.REJECTED:
            return ProviderRejectedError(_REJECTED)
        case _:
            return DependencyUnavailableError(UNAVAILABLE_WORDS)
