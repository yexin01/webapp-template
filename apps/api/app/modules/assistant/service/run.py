"""One run: the model asks for tools, the tools answer, until it answers in words (AST-02, AST-06, AST-07).

The events of a run are a plain generator that knows nothing of HTTP. It ends in one of four ways, and each is
written to the message before the last event: an answer (``complete``), a failure with a code (``failed``), a caller
who stopped reading (``cancelled``), and, when the server dies, nothing, which a later read shows as interrupted.
"""

from __future__ import annotations

import logging
import secrets
import threading
from collections.abc import Callable, Generator, Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from app.kernel.application.rate_limit import RateLimiter
from app.kernel.application.tenant_writes import require_member
from app.kernel.authorization import Access, Permission, authorize
from app.kernel.errors import (
    DependencyUnavailableError,
    DomainError,
    ForbiddenError,
    InvalidRequestError,
    NotConfiguredError,
    NotFoundError,
)
from app.kernel.model_tools import ModelTool, ModelToolSource
from app.kernel.ports import Clock, Transactions, Tx
from app.kernel.tenancy import ContextKind, TenantContext
from app.kernel.text import shows_something, visible
from app.modules.assistant.domain import (
    ASSISTANT_USE,
    HISTORY_CHARS,
    HISTORY_MESSAGES,
    MAX_CALLS_PER_STEP,
    MAX_MESSAGE_CHARS,
    STORED_RESULT_CHARS,
    Call,
    ErrorCode,
    MessageAlreadySentError,
    MessageRole,
    MessageStatus,
    Part,
    Result,
    RunCompleted,
    RunEvent,
    RunFailed,
    RunInProgressError,
    RunStarted,
    RunText,
    RunToolFinished,
    RunToolStarted,
    StoredMessage,
    Text,
    TokenUsage,
    TooManyRunsError,
    VisibleStream,
    as_shown,
    short_arguments,
    storable,
    title_from,
    visible_value,
)
from app.modules.assistant.ports import ConversationRepository
from app.modules.assistant.service.calls import Outcome, RunGoneError, ToolGate, offered_to
from app.modules.assistant.service.history import addresses_from, build_history, shortened, without_blank_text
from app.modules.assistant.service.prompt import HeldResult, as_sent, system_prompt
from app.modules.llm.api import (
    Caller,
    ChatRequest,
    ChatResult,
    ContextTooLongError,
    LanguageModelService,
    Message,
    Role,
    StopReason,
    TextDelta,
    ToolCall,
    ToolChoice,
    ToolSpec,
)

logger = logging.getLogger(__name__)

FEATURE = "assistant"
NOT_AVAILABLE = "No language model is configured in this environment."
NO_TEXT = "The message has no text."
TOO_LONG = f"The message is too long: {MAX_MESSAGE_CHARS:,} characters at most."
TOO_MANY_CALLS = "Not run: too many calls were asked for at once. Ask for fewer."
_FAILURES = {
    ErrorCode.TIME_UP: "The answer took longer than the time allowed.",
    ErrorCode.REFUSED: "The model declined to answer.",
    ErrorCode.MAX_TOKENS: "The answer was cut before it began.",
    ErrorCode.EMPTY_ANSWER: "The model gave no answer. Try again.",
    ErrorCode.UNAVAILABLE: "This conversation is no longer available.",
    ErrorCode.INTERNAL: "Something went wrong while answering.",
}


@dataclass(frozen=True)
class PreparedRun:
    """A run that nothing refused: the two messages are stored and a place is taken. ``release`` gives the place
    back, once, however often it is called."""

    ctx: TenantContext
    conversation_id: UUID
    user_message_id: UUID
    message_id: UUID
    started_at: datetime
    release: Callable[[], None]


@dataclass(frozen=True)
class RunLimits:
    """``ASSISTANT_*``: the bounds of a run and of the runs at once (AST-02), and the operator's instructions."""

    max_steps: int
    run_seconds: int
    runs_per_minute: int
    max_concurrent: int
    instructions: str | None = None


class RunService:
    def __init__(
        self,
        tx: Transactions[ConversationRepository],
        language_model: LanguageModelService,
        tools: Callable[[], Sequence[ModelTool]],
        limiter: RateLimiter,
        clock: Clock,
        limits: RunLimits,
        sources: Callable[[], Sequence[ModelToolSource]] = tuple,
    ) -> None:
        self.tx = tx
        self.language_model = language_model
        self.tools = tools
        self.sources = sources
        self.limiter = limiter
        self.clock = clock
        self.limits = limits
        self._places = threading.BoundedSemaphore(limits.max_concurrent)

    @property
    def available(self) -> bool:
        """Whether a model is configured, so that a page can say what to set up before anything is asked."""
        return self.language_model.available

    def prepare(self, ctx: TenantContext, conversation_id: UUID, message_id: UUID, text: str) -> PreparedRun:
        """Everything that can refuse a send, in order: permission, the model, the conversation and the message, a
        place, the user's rate limit. Then the question and the answer to be written are stored."""
        authorize(ctx, ASSISTANT_USE)
        # Before it is stored or sent: a pasted text may carry instructions that nobody sees.
        text = visible(text)
        if not shows_something(text):
            raise InvalidRequestError(NO_TEXT)
        if len(text) > MAX_MESSAGE_CHARS:  # the route's limit, for a caller of the service (``api.py``)
            raise InvalidRequestError(TOO_LONG)
        if not self.available:
            raise NotConfiguredError(NOT_AVAILABLE)
        with self.tx.as_tenant(ctx) as t:
            self._refuse_unless_sendable(t, ctx, conversation_id, message_id)
        if not self._places.acquire(blocking=False):
            raise TooManyRunsError(retry_after_seconds=1)
        release = _once(self._places.release)
        try:
            self.limiter.hit(f"assistant:runs:user:{ctx.external_user_id}", self.limits.runs_per_minute, 60)
            answer_id, now = uuid4(), self.clock.now()
            with self.tx.as_tenant(ctx) as t:
                require_member(t, ctx, ASSISTANT_USE)  # since the context was resolved (TEN-05)
                if t.repo.lock(ctx, conversation_id) is None:
                    raise NotFoundError()
                died = self._refuse_unless_sendable(t, ctx, conversation_id, message_id)
                if died is not None:
                    t.repo.finish(
                        ctx,
                        conversation_id,
                        died.id,
                        parts=died.parts,
                        status=MessageStatus.FAILED,
                        error_code=ErrorCode.INTERRUPTED,
                        usage=died.usage,
                        now=now,
                    )
                for new_id, role, parts, status in (
                    (message_id, MessageRole.USER, (Text(text),), MessageStatus.COMPLETE),
                    (answer_id, MessageRole.ASSISTANT, (), MessageStatus.RUNNING),
                ):
                    t.repo.add_message(
                        ctx, conversation_id, message_id=new_id, role=role, parts=parts, status=status, now=now
                    )
                t.repo.touch(ctx, conversation_id, now, title_from(text))
        except BaseException:
            release()
            raise
        return PreparedRun(ctx, conversation_id, message_id, answer_id, now, release)

    def events(self, run: PreparedRun, stop: threading.Event) -> Iterator[RunEvent]:
        """The run. A refusal before the model's first answer is raised, and the two messages are removed, so that
        the same message can be sent again; afterwards a failure is an event. ``stop`` is set by a caller who has
        stopped reading; closing the generator does the same."""
        try:
            yield from _Run(self, run, stop).events()
        finally:
            run.release()

    def abandon(self, run: PreparedRun) -> None:
        """A run that never started: its two messages are removed, so that the same one can be sent again."""
        try:
            self.remove(run)
        finally:
            run.release()

    def remove(self, run: PreparedRun) -> None:
        with self.tx.as_tenant(run.ctx) as t:
            t.repo.lock(run.ctx, run.conversation_id)  # before its messages, as a delete and a send take them
            for message_id in (run.message_id, run.user_message_id):
                t.repo.remove_message(run.ctx, run.conversation_id, message_id)
            t.repo.untitle_if_empty(run.ctx, run.conversation_id)

    def _refuse_unless_sendable(
        self, t: Tx[ConversationRepository], ctx: TenantContext, conversation_id: UUID, message_id: UUID
    ) -> StoredMessage | None:
        """Raise what refuses a send; return the answer of a run whose server died, which blocks nothing."""
        if t.repo.get(ctx, conversation_id) is None:
            raise NotFoundError()
        if t.repo.has_message(ctx, conversation_id, message_id):
            raise MessageAlreadySentError()
        running = t.repo.running(ctx, conversation_id)
        if running is None:
            return None
        if as_shown(running, self.clock.now(), self.limits.run_seconds).status is MessageStatus.RUNNING:
            raise RunInProgressError()
        return running


@dataclass
class _Run:
    service: RunService
    run: PreparedRun
    stop: threading.Event
    parts: list[Part] = field(default_factory=list)
    pending_text: list[str] = field(default_factory=list)  # the text of the step being written
    usage: TokenUsage = field(default_factory=TokenUsage)
    started: bool = False
    ended: bool = False
    steps: int = 0
    calls: int = 0

    def events(self) -> Iterator[RunEvent]:
        try:
            yield from self._converse()
        except RunGoneError:
            yield from self._ending(MessageStatus.FAILED, ErrorCode.UNAVAILABLE)
        except DomainError as error:
            if not self.started:
                self._remove()
                raise
            yield from self._ending(MessageStatus.FAILED, error.code, error.public_message)
        except Exception as error:
            if not self.started:
                self._remove()
                raise
            # The kind of error only: its message may hold what was asked or answered (AST-09).
            logger.error(
                "assistant_run_failed",
                extra={"conversation_id": str(self.run.conversation_id), "error_type": type(error).__name__},
            )
            yield from self._ending(MessageStatus.FAILED, ErrorCode.INTERNAL)
        finally:
            if not self.ended:  # the caller stopped reading
                late = self._out_of_time()
                self._end(*((MessageStatus.FAILED, ErrorCode.TIME_UP) if late else (MessageStatus.CANCELLED, None)))

    def _converse(self) -> Iterator[RunEvent]:
        service, ctx = self.service, self.run.ctx
        limits = service.limits
        with service.tx.as_tenant(ctx) as t:
            self._require_run(t)  # deleted, or the caller removed, since the send was accepted
            newest = t.repo.messages(ctx, self.run.conversation_id, HISTORY_MESSAGES)
        history = [message for message in reversed(newest) if message.id != self.run.message_id]
        every = self._tools()
        offered = {name: tool for name, tool in every.items() if offered_to(tool, ctx)}
        addresses = addresses_from(history, lambda name: every[name].opens if name in every else None)
        gate = ToolGate(ctx, offered, addresses, limits.max_steps, self._check)
        boundary = secrets.token_hex(16)
        system = system_prompt(service.clock.now().date(), boundary, limits.instructions)
        specs = tuple(ToolSpec(tool.name, tool.description, tool.schema()) for tool in offered.values())
        budget, shortened_once = HISTORY_CHARS, False
        earlier = build_history(history, budget)
        turn: list[Message] = []  # what this run added: the model's answers and the tools' results
        used_ids: set[str] = set()
        step = 1
        while True:
            if step > 1:
                self._still_mine()
            # The time before the stop: past it, the response has ended and set the stop, and this is why.
            left = self._time_left()
            if left <= 0:
                yield from self._ending(MessageStatus.FAILED, ErrorCode.TIME_UP)
                return
            if self.stop.is_set():
                return
            last = step >= limits.max_steps or gate.exhausted
            request = ChatRequest(
                messages=as_sent([*earlier, *turn], boundary),
                system=system,
                tools=specs,
                tool_choice=ToolChoice.NONE if last and specs else ToolChoice.AUTO,
                timeout_seconds=left,
            )
            try:
                result = yield from self._ask(request)
            except ContextTooLongError:
                if shortened_once or self.pending_text:
                    raise
                shortened_once = True
                earlier = build_history(history, budget // 2)
                turn = shortened(turn)
                continue
            except DependencyUnavailableError:
                # What an adapter says when the time it was given is up, too.
                if not (self.started and self._out_of_time()):
                    raise
                yield from self._ending(MessageStatus.FAILED, ErrorCode.TIME_UP)
                return
            if result is None:  # out of time, or stopped
                if self._out_of_time():
                    yield from self._ending(MessageStatus.FAILED, ErrorCode.TIME_UP)
                return
            self.steps = step
            self.usage = self.usage.plus(
                result.usage.input_tokens, result.usage.output_tokens, result.usage.cached_input_tokens
            )
            answered = shows_something("".join(self.pending_text))
            self._keep_text()
            if result.stop_reason is StopReason.REFUSAL:
                yield from self._ending(MessageStatus.FAILED, ErrorCode.REFUSED)
                return
            if result.stop_reason is StopReason.MAX_TOKENS:  # a call cut off in the middle is not run
                yield from self._ending(
                    MessageStatus.COMPLETE if answered else MessageStatus.FAILED, ErrorCode.MAX_TOKENS
                )
                return
            if last or not result.tool_calls:  # calls on a step that offered no tools are dropped
                if answered:
                    yield from self._ending(MessageStatus.COMPLETE, None)
                else:
                    yield from self._ending(MessageStatus.FAILED, ErrorCode.EMPTY_ANSWER)
                return
            said, calls = _as_kept(result.message, used_ids)
            results = yield from self._run_calls(gate, calls)
            if results is None:
                return
            turn += [said, Message(Role.USER, tuple(results))]
            step += 1

    def _tools(self) -> dict[str, ModelTool]:
        """This run's tools by name: the application's, then what its sources give for this caller now. No
        transaction is open: a source may wait for another system."""
        every = {tool.name: tool for tool in self.service.tools()}
        for source in self.service.sources():
            for tool in source(self.run.ctx, self._time_left()):
                every.setdefault(tool.name, tool)  # never in the place of another
        return every

    def _ask(self, request: ChatRequest) -> Generator[RunEvent, None, ChatResult | None]:
        """Stream one answer of the model; return it, or None when the run stopped or ran out of time meanwhile."""
        stream = self.service.language_model.stream(Caller.of(self.run.ctx, FEATURE), request)
        try:
            if not self.started:
                self.started = True
                yield RunStarted(self.run.conversation_id, self.run.user_message_id, self.run.message_id)
            clean = VisibleStream()  # so that a cut between two pieces changes nothing
            for event in stream:
                if not isinstance(event, TextDelta):
                    return event.result  # the whole answer is there, whether or not anyone still reads
                if self.stop.is_set() or self._out_of_time():
                    return None
                if text := clean.add(event.text):
                    self.pending_text.append(text)
                    yield RunText(text)
            raise RuntimeError("the model's stream ended without its answer")
        finally:
            if close := getattr(stream, "close", None):
                close()

    def _run_calls(
        self, gate: ToolGate, calls: Sequence[ToolCall]
    ) -> Generator[RunEvent, None, list[HeldResult] | None]:
        """Run the calls one after the other; return what goes back to the model, or None when the run ended."""
        results: list[HeldResult] = []
        for index, call in enumerate(calls):
            if self._out_of_time():
                yield from self._ending(MessageStatus.FAILED, ErrorCode.TIME_UP)
                return None
            if self.stop.is_set():
                return None
            name = visible(call.name)[:64]
            # The tool gets what the user is shown: no argument holds anything that does not show.
            arguments: dict[str, Any] = visible_value(dict(call.arguments))
            call = replace(call, arguments=arguments)
            label = gate.label(call.name)
            yield RunToolStarted(call.id, name, label, short_arguments(arguments))
            outcome: Outcome = gate.run(call) if index < MAX_CALLS_PER_STEP else gate.refused(call, TOO_MANY_CALLS)
            result = outcome.result
            self.calls += 1
            self.parts += [Call(call.id, name, label, arguments), _stored(replace(result, name=name))]
            results.append(HeldResult(call.id, call.name, result.content, result.is_error, result.untrusted))
            yield RunToolFinished(call.id, not result.is_error, outcome.sources, result.documents)
        return results

    def _check(self, requirement: Permission | Access) -> TenantContext:
        """Before a tool runs: the run still has its message, the caller is still a member, and still has the tool's
        permission (a ``ForbiddenError`` refuses the call). Returns the context the tool gets, with the role the
        caller has now."""
        ctx = self.run.ctx
        with self.service.tx.as_tenant(ctx) as t:
            self._require_run(t)
            if isinstance(requirement, Permission):
                require_member(t, ctx, requirement)
            if ctx.kind is ContextKind.ORGANIZATION and ctx.org_id is not None:
                role = t.lock_my_role(ctx.org_id)  # the row that is already locked
                if role is None:
                    raise RunGoneError
                ctx = replace(ctx, role=role)
        return ctx

    def _still_mine(self) -> None:
        with self.service.tx.as_tenant(self.run.ctx) as t:
            self._require_run(t)

    def _require_run(self, t: Tx[ConversationRepository]) -> None:
        try:
            require_member(t, self.run.ctx, ASSISTANT_USE)
        except (ForbiddenError, NotFoundError) as error:
            raise RunGoneError from error
        if t.repo.own_account_deleted(self.run.ctx):  # in their own workspace no membership says that they are gone
            raise RunGoneError
        running = t.repo.running(self.run.ctx, self.run.conversation_id)
        if running is None or running.id != self.run.message_id:
            raise RunGoneError

    def _time_left(self) -> float:
        """Seconds of the run's time still to go (AST-02); none at zero or less."""
        spent = self.service.clock.now() - self.run.started_at
        return self.service.limits.run_seconds - spent.total_seconds()

    def _out_of_time(self) -> bool:
        return self._time_left() <= 0

    def _keep_text(self) -> None:
        if self.pending_text:
            self.parts.append(Text("".join(self.pending_text)))
            self.pending_text.clear()

    def _ending(self, status: MessageStatus, code: str | None, message: str | None = None) -> Iterator[RunEvent]:
        """Write how the run ended, give its place back, then report it."""
        stored = self._end(status, code)
        # Before the end is told: nothing more is asked or written, and who reads it may send again at once.
        self.run.release()
        if stored is None:
            yield RunFailed(ErrorCode.UNAVAILABLE, _FAILURES[ErrorCode.UNAVAILABLE])
        elif status is MessageStatus.COMPLETE:
            yield RunCompleted(stored)
        else:
            yield RunFailed(str(code), message or _FAILURES[ErrorCode(str(code))])

    def _end(self, status: MessageStatus, code: str | None) -> StoredMessage | None:
        """None when the message is not there to be written any more: deleted, or no longer the caller's."""
        self.ended = True
        self._keep_text()
        run = self.run
        now = self.service.clock.now()
        with self.service.tx.as_tenant(run.ctx) as t:
            # Before the message, as a delete and a send take them: otherwise a delete could deadlock with this.
            t.repo.lock(run.ctx, run.conversation_id)
            stored = t.repo.finish(
                run.ctx,
                run.conversation_id,
                run.message_id,
                parts=self.parts,
                status=status,
                error_code=code,
                usage=self.usage,
                now=now,
            )
            if stored is not None:
                t.repo.touch(run.ctx, run.conversation_id, now)
        logger.info(
            "assistant_run_ended",
            extra={
                "conversation_id": str(run.conversation_id),
                "status": status.value,
                "code": code,
                "steps": self.steps,
                "tool_calls": self.calls,
                "seconds": round((now - run.started_at).total_seconds(), 1),
            },
        )
        return stored

    def _remove(self) -> None:
        self.ended = True
        self.service.remove(self.run)


def _stored(result: Result) -> Result:
    if len(result.content) <= STORED_RESULT_CHARS:
        return result
    return replace(result, content=result.content[:STORED_RESULT_CHARS] + "\n[cut]")


def _as_kept(message: Message, used: set[str]) -> tuple[Message, list[ToolCall]]:
    """The model's message and its calls as they are stored and sent back. Each call's ID is unique in the run: a
    provider may repeat an ID or give none. Arguments that cannot be kept (``storable``) are dropped, and their call
    is marked as malformed, so that it is not run. A message that had to change, or that holds no content of its
    provider's own, is rebuilt from its parts: without that content, which holds what was changed."""
    calls: list[ToolCall] = []
    changed = False
    for call in message.tool_calls:
        call_id = call.id
        if not call_id or call_id in used:
            call_id, changed = f"c{len(used) + 1}", True
            while call_id in used:
                call_id += "x"
        used.add(call_id)
        if not storable(call.arguments):
            call, changed = replace(call, arguments={}, malformed=True), True
        calls.append(replace(call, id=call_id))
    if message.raw is not None and not changed:
        return message, calls  # its provider gets its own content back, as it came
    ids = iter(calls)
    parts = tuple(next(ids) if isinstance(part, ToolCall) else part for part in without_blank_text(message.parts))
    return Message(message.role, parts), calls


def _once(work: Callable[[], None]) -> Callable[[], None]:
    lock, done = threading.Lock(), [False]

    def run() -> None:
        with lock:
            if done[0]:
                return
            done[0] = True
        work()

    return run
