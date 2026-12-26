"""LLM rules and results: the connectivity check, and one vocabulary for text generation and embeddings.

Every provider is translated to and from the types below by its adapter (LLM-02, LLM-11), so a feature built on them
works with any provider and changes provider by a setting.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from typing import Any, Self
from uuid import UUID

from app.kernel.errors import DependencyUnavailableError, InvalidRequestError
from app.kernel.tenancy import TenantContext

# What the audit log calls an operator's run of the check (ADM-01). No permission: the route is an operator's.
LLM_CHECK_ACTION = "llm:check"

# The check's error code while LLM_MODE=disabled: no provider is configured, so none was called.
NOT_CONFIGURED = "not_configured"

# Every vector the application keeps has this many numbers and length 1 (LLM-14), whatever model made it: the column
# that holds it has one size, and the model named beside it says which vectors may be compared.
EMBEDDING_DIMENSIONS = 1024


@dataclass(frozen=True, slots=True)
class LLMCheckResult:
    ok: bool
    provider: str
    model: str
    latency_ms: int
    error_code: str | None = None


class ContextTooLongError(InvalidRequestError):
    """The conversation, or the text to embed, is longer than the model reads at once. A caller that can shorten what
    it sends catches this and tries again; a user is told to send less."""

    code = "CONTEXT_TOO_LONG"
    default_message = "This is too long for the model to read at once. Shorten it, or start again."


class UnansweredError(DependencyUnavailableError):
    """The provider received the request and may have run it, and billed for it, but no usable answer came back: a
    read timed out, the connection was lost, on this side or behind a gateway, the answer was broken, or it says that
    it failed. What was sent is counted (LLM-15), and ``usage`` is what the provider said the call used, if it did."""

    def __init__(self, message: str | None = None, *, usage: Usage | None = None) -> None:
        super().__init__(message)
        self.usage = usage or Usage()


class BusyError(DependencyUnavailableError):
    """The provider gets too many requests (a ``429``), still after the adapter's own retries: the call did nothing
    and cost nothing, so a caller that can come back later may put its work off. ``retry_after_seconds`` is how long
    the provider asked to be left, None when it did not say."""

    def __init__(self, message: str | None = None, *, retry_after_seconds: float | None = None) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


def estimated_tokens(characters: int) -> int:
    """About how many tokens that many characters are, for what a provider did not count. Three characters a token
    is more than English takes (about four): a budget should err on that side."""
    return -(-characters // 3)


# --------------------------------------------------------------------------------------------------- what is sent


class Role(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


@dataclass(frozen=True, slots=True)
class TextPart:
    text: str


@dataclass(frozen=True, slots=True)
class ToolCall:
    """The model asks for a tool. ``malformed`` marks arguments that were not a JSON object; ``arguments`` is then
    empty, and the tool must not run."""

    id: str
    name: str
    arguments: Mapping[str, Any]
    malformed: bool = False


@dataclass(frozen=True, slots=True)
class ToolResult:
    """What a tool answered to the call ``call_id``; sent back in a user message."""

    call_id: str
    name: str
    content: str
    is_error: bool = False


@dataclass(frozen=True, slots=True)
class ProviderContent:
    """An answer as the provider sent it (JSON data): its reasoning, signatures and item IDs, which it needs back
    unchanged while a tool loop goes on. Only the adapter of the same provider and model reads it."""

    provider: str
    model: str
    content: Any


@dataclass(frozen=True, slots=True)
class Message:
    """One turn. A user message holds text and tool results; an assistant message holds text and tool calls.

    ``raw`` is bound to the system text, the tools and every earlier message as they were sent: a provider may refuse an
    answer's reasoning replayed after a different one (Anthropic does). Whoever changes an earlier message, or the
    system text or the tools, sends the model's messages after the change without ``raw``, and keeps it out from then
    on."""

    role: Role
    parts: tuple[TextPart | ToolCall | ToolResult, ...]
    raw: ProviderContent | None = field(default=None, repr=False)

    @classmethod
    def user(cls, text: str) -> Self:
        return cls(Role.USER, (TextPart(text),))

    @classmethod
    def assistant(cls, text: str) -> Self:
        return cls(Role.ASSISTANT, (TextPart(text),))

    @property
    def text(self) -> str:
        return "".join(part.text for part in self.parts if isinstance(part, TextPart))

    @property
    def tool_calls(self) -> tuple[ToolCall, ...]:
        return tuple(part for part in self.parts if isinstance(part, ToolCall))


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """A tool as the model sees it. ``input_schema`` is the JSON Schema of an object."""

    name: str
    description: str
    input_schema: Mapping[str, Any]


class ToolChoice(StrEnum):
    AUTO = "auto"
    NONE = "none"
    REQUIRED = "required"


class Effort(StrEnum):
    """How much a model spends on an answer, its thinking above all: more costs more and takes longer. A model may know
    fewer levels, or none."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    XHIGH = "xhigh"
    MAX = "max"


@dataclass(frozen=True, slots=True)
class ChatRequest:
    """A conversation to continue. ``messages`` starts and ends with a user message.

    ``output_schema`` asks for an answer that is one JSON object of that schema; a provider that cannot promise it is
    told to try, so a caller validates what comes back (``LanguageModelService.generate_object`` does).
    ``max_output_tokens`` left out means the configured limit, which also caps a higher one; it counts what a
    reasoning model thinks, too.

    ``effort`` left out means the configured one (``LLM_EFFORT``), and with none there the model's own. Anthropic's
    adapter sends it; the others leave it out. Keep one level through a conversation: with another the provider may
    not read back what it had cached.

    ``timeout_seconds`` is the caller's own limit for the whole call, retries included, and for ``generate_object`` the
    second question too. Left out means the configured one (``LLM_ANSWER_TIMEOUT_SECONDS``), which also caps a longer
    one. With none left, at zero or less, nothing is sent and the call raises ``DependencyUnavailableError``.
    """

    messages: tuple[Message, ...]
    system: str | None = None
    tools: tuple[ToolSpec, ...] = ()
    tool_choice: ToolChoice = ToolChoice.AUTO
    output_schema: Mapping[str, Any] | None = None
    max_output_tokens: int | None = None
    effort: Effort | None = None
    temperature: float | None = None
    timeout_seconds: float | None = None


@dataclass(frozen=True, slots=True)
class Caller:
    """Who a call is made for and counted against (LLM-15). ``feature`` is the name of the module that makes it.
    ``user_id`` is None for the application's own work, such as a job that makes vectors again: it counts to everyone's
    day alone, and nobody's own budget or calls a minute are asked."""

    user_id: UUID | None
    org_id: UUID | None
    feature: str

    def __post_init__(self) -> None:
        # Without a name the count could not be stored, and no budget would ever see the call's tokens.
        if not self.feature:
            raise ValueError("A caller names its feature.")

    @classmethod
    def of(cls, ctx: TenantContext, feature: str) -> Self:
        return cls(ctx.user_id, ctx.org_id, feature)


# --------------------------------------------------------------------------------------------- what comes back


class StopReason(StrEnum):
    END = "end"
    MAX_TOKENS = "max_tokens"  # the answer is cut
    TOOL_USE = "tool_use"
    REFUSAL = "refusal"  # the model or the provider declined
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class Usage:
    """Tokens of one call or of several. ``cached_input_tokens`` are among ``input_tokens``, and a reasoning model's
    thinking is among ``output_tokens``."""

    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.input_tokens + other.input_tokens,
            self.output_tokens + other.output_tokens,
            self.cached_input_tokens + other.cached_input_tokens,
        )


@dataclass(frozen=True, slots=True)
class ChatResult:
    message: Message
    stop_reason: StopReason
    usage: Usage
    provider: str
    model: str

    @property
    def text(self) -> str:
        return self.message.text

    @property
    def tool_calls(self) -> tuple[ToolCall, ...]:
        return self.message.tool_calls


@dataclass(frozen=True, slots=True)
class TextDelta:
    """The next piece of a streamed answer's text."""

    text: str


@dataclass(frozen=True, slots=True)
class Counted:
    """What a provider says a stream has used so far. Only a ``ChatModel`` yields it, and the service keeps it: it is
    what a stream that does not reach its end is counted by, and no other module sees it."""

    usage: Usage


@dataclass(frozen=True, slots=True)
class Completed:
    """The last event of a stream: the whole answer, as ``generate`` would have returned it."""

    result: ChatResult


ChatEvent = TextDelta | Completed
ModelEvent = ChatEvent | Counted  # what a ChatModel's stream yields


class EmbeddingPurpose(StrEnum):
    """What a text is embedded for: some models embed a question and the text that answers it differently."""

    DOCUMENT = "document"
    QUERY = "query"


@dataclass(frozen=True, slots=True)
class Embeddings:
    """One vector per text, in the order of the texts, each of length 1: their dot product is their similarity."""

    vectors: tuple[tuple[float, ...], ...]
    usage: Usage
    provider: str
    model: str


# ----------------------------------------------------------------------------------------------- what was used


@dataclass(frozen=True, slots=True)
class FeatureUsage:
    feature: str
    used: int


@dataclass(frozen=True, slots=True)
class DailyUsage:
    """One user's tokens of one day (UTC), their limit, and when the day ends."""

    day: date
    used: int
    limit: int
    resets_at: datetime
    features: tuple[FeatureUsage, ...]
