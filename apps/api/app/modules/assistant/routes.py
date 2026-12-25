"""The assistant's endpoints, in personal and organization contexts: conversations, their messages, and the answer
to a message as a stream of server-sent events (AST-06, AST-07).

A run works on a thread of its own, which feeds a queue that the response reads: a provider's stream blocks, and the
request threads are for the rest of the API. A caller who goes away sets the run's stop, which the run checks between
events and steps; so does a response that ends for any other reason.
"""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the
# dependency aliases defined inside the router factories at definition time.

import asyncio
import contextvars
import logging
import threading
from collections.abc import AsyncIterator, Callable, Iterator
from datetime import datetime
from typing import Annotated, Any, Literal, Self
from uuid import UUID

import anyio.to_thread
from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field, RootModel
from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from app.kernel.http.auth import AuthDeps, requires
from app.kernel.http.idempotency import IdempotentCreate, IdempotentCreates, idempotency_responses
from app.kernel.http.own_threads import off_the_request_threads
from app.kernel.http.schemas import StrictInput, errors
from app.kernel.pagination import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, decode_cursor, encode_cursor
from app.kernel.tenancy import TenantContext
from app.modules.assistant.domain import (
    ASSISTANT_USE,
    INTERRUPTED_AFTER_SECONDS,
    MAX_MESSAGE_CHARS,
    MAX_SOURCES,
    Call,
    ErrorCode,
    Result,
    RunCompleted,
    RunEvent,
    RunFailed,
    RunStarted,
    RunText,
    RunToolFinished,
    RunToolStarted,
    StoredMessage,
    Text,
    short_arguments,
)
from app.modules.assistant.domain import Conversation as ConversationRecord
from app.modules.assistant.service import ConversationService, RunService

logger = logging.getLogger(__name__)

# A comment this often keeps a proxy from closing a stream that is waiting for the model or a tool.
PING_SECONDS = 15.0
_PING = b": ping\n\n"
# How long a shutdown waits for the runs it stopped to write how they ended.
_SHUTDOWN_SECONDS = 5.0

Limit = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]
Cursor = Annotated[str | None, Query(max_length=200)]
PAGE_ERRORS = errors(400, 401, 403, 503)
CREATE_ERRORS = errors(401, 403, 429, 503)  # no 400: the route takes no body, so none is read
READ_ERRORS = errors(401, 403, 404, 503)
MESSAGES_ERRORS = errors(400, 401, 403, 404, 503)
DELETE_ERRORS = errors(401, 403, 404, 429, 503)
# What refuses a run is an ordinary error, before the stream begins (AST-06): 400 also when the conversation is too
# long for the model, 409 when the message was sent already or an answer is being written, 429 past the runs at once
# or per minute or a budget, 503 while no model is configured or the provider does not answer.
SEND_ERRORS = errors(400, 401, 403, 404, 409, 429, 503)
NOT_A_MEMBER = errors(404)


# ------------------------------------------------------------------------------------------------------- what is sent
_DOCUMENTS = "Titles of the documents the tool's result came from."


class Conversation(BaseModel):
    id: UUID
    title: str = Field(description="The first line of the first message; empty until there is one.")
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_record(cls, record: ConversationRecord) -> Self:
        return cls(id=record.id, title=record.title, created_at=record.created_at, updated_at=record.updated_at)


class ConversationCapabilities(BaseModel):
    use: bool


class ConversationPage(BaseModel):
    items: list[Conversation]
    next_cursor: str | None
    # What the caller may do in this context. The UI shows actions from it, not from a role (ARCH-03).
    can: ConversationCapabilities
    available: bool = Field(description="Whether a language model is configured, so an answer can be asked for.")


class TextPart(BaseModel):
    type: Literal["text"]
    text: str


class ToolPart(BaseModel):
    """A tool the answer used."""

    type: Literal["tool"]
    call_id: str
    name: str
    label: str
    arguments: str = Field(description="The arguments, in a short form.")
    ok: bool
    sources: list[str] = Field(description="Addresses the tool returned.")
    documents: list[str] = Field(description=_DOCUMENTS)


class Usage(BaseModel):
    input_tokens: int
    output_tokens: int
    cached_input_tokens: int


class Message(BaseModel):
    id: UUID
    role: Literal["user", "assistant"]
    parts: list[TextPart | ToolPart]
    status: Literal["complete", "running", "failed", "cancelled"]
    error_code: str | None = Field(description='Why an answer failed, or "max_tokens" when it was cut.')
    usage: Usage
    created_at: datetime
    completed_at: datetime | None

    @classmethod
    def from_record(cls, record: StoredMessage) -> Self:
        results = {part.call_id: part for part in record.parts if isinstance(part, Result)}
        parts: list[TextPart | ToolPart] = []
        for part in record.parts:
            if isinstance(part, Text):
                parts.append(TextPart(type="text", text=part.text))
            elif isinstance(part, Call):
                result = results.get(part.call_id)
                parts.append(
                    ToolPart(
                        type="tool",
                        call_id=part.call_id,
                        name=part.name,
                        label=part.label,
                        arguments=short_arguments(part.arguments),
                        ok=result is not None and not result.is_error,
                        sources=[] if result is None else list(result.links[:MAX_SOURCES]),
                        documents=[] if result is None else list(result.documents),
                    )
                )
        return cls(
            id=record.id,
            role=record.role.value,
            parts=parts,
            status=record.status.value,
            error_code=record.error_code,
            usage=Usage(
                input_tokens=record.usage.input_tokens,
                output_tokens=record.usage.output_tokens,
                cached_input_tokens=record.usage.cached_input_tokens,
            ),
            created_at=record.created_at,
            completed_at=record.completed_at,
        )


class MessageCapabilities(BaseModel):
    use: bool


class MessagePage(BaseModel):
    items: list[Message]
    next_cursor: str | None
    can: MessageCapabilities


class MessageSend(StrictInput):
    id: UUID = Field(description="An ID the client chooses for this message. Sending it again starts nothing twice.")
    text: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)


class StartedEvent(BaseModel):
    type: Literal["started"]
    conversation_id: UUID
    user_message_id: UUID
    message_id: UUID = Field(description="The message of the answer.")


class TextEvent(BaseModel):
    type: Literal["text"]
    text: str = Field(description="The next piece of the answer's text.")


class ToolStartedEvent(BaseModel):
    type: Literal["tool_started"]
    call_id: str
    name: str
    label: str
    arguments: str


class ToolFinishedEvent(BaseModel):
    type: Literal["tool_finished"]
    call_id: str
    ok: bool
    sources: list[str]
    documents: list[str] = Field(description=_DOCUMENTS)


class CompletedEvent(BaseModel):
    type: Literal["completed"]
    message: Message


class FailedEvent(BaseModel):
    type: Literal["failed"]
    code: str = Field(description="An API error code, or a code of the assistant's (interrupted, time_up, ...).")
    message: str


class AssistantEvent(
    RootModel[StartedEvent | TextEvent | ToolStartedEvent | ToolFinishedEvent | CompletedEvent | FailedEvent]
):
    """The JSON of one event of an answer's stream: the last is always ``completed`` or ``failed``."""


def event_of(event: RunEvent) -> BaseModel:
    match event:
        case RunStarted(conversation_id, user_message_id, message_id):
            return StartedEvent(
                type="started",
                conversation_id=conversation_id,
                user_message_id=user_message_id,
                message_id=message_id,
            )
        case RunText(text):
            return TextEvent(type="text", text=text)
        case RunToolStarted(call_id, name, label, arguments):
            return ToolStartedEvent(type="tool_started", call_id=call_id, name=name, label=label, arguments=arguments)
        case RunToolFinished(call_id, ok, sources, documents):
            return ToolFinishedEvent(
                type="tool_finished", call_id=call_id, ok=ok, sources=list(sources), documents=list(documents)
            )
        case RunCompleted(message):
            return CompletedEvent(type="completed", message=Message.from_record(message))
        case RunFailed(code, message):
            return FailedEvent(type="failed", code=code, message=message)


# ------------------------------------------------------------------------------------------------------- the stream


class EventStream(StreamingResponse):
    """For the OpenAPI document: the media type of an answer."""

    media_type = "text/event-stream"


class _AnswerStream(EventStream):
    def __init__(self, content: AsyncIterator[bytes], stop: threading.Event) -> None:
        # no-store, as every answer of the API: a conversation is kept by no cache (no-cache would let one keep it
        # and ask before using it). no-transform: a proxy that compresses would hold the events back.
        super().__init__(content, headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"})
        self._stop = stop

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)  # cancels the stream when the caller leaves
        finally:
            self._stop.set()


class Runs:
    """The runs under way in this process, so that a shutdown can stop them."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running: dict[threading.Thread, threading.Event] = {}

    def stop_all(self) -> None:
        with self._lock:
            running = dict(self._running)
        for stop in running.values():
            stop.set()
        for thread in running:
            thread.join(_SHUTDOWN_SECONDS / max(1, len(running)))

    def start(self, work: Callable[[], None], stop: threading.Event) -> None:
        def tracked() -> None:
            try:
                with off_the_request_threads():  # it may wait for a connection, as a thread that no request waits on
                    work()
            finally:
                with self._lock:
                    self._running.pop(threading.current_thread(), None)

        # With the request's context, so that log lines name the request; daemon, so that a shutdown is not held.
        context = contextvars.copy_context()
        thread = threading.Thread(target=context.run, args=(tracked,), name="assistant-run", daemon=True)
        with self._lock:  # ``tracked`` takes the thread out under this lock, so not before it is in
            thread.start()  # what never started is not registered: a shutdown would wait for it
            self._running[thread] = stop


async def answer_stream(
    runs: Runs,
    events: Callable[[threading.Event], Iterator[RunEvent]],
    release: Callable[[], None],
    abandon: Callable[[], None],
    longest_seconds: float,
) -> StreamingResponse:
    """The response that streams ``events(stop)``, once its first event is there: what refuses the run is raised
    here, as an ordinary error. ``release`` gives the run's place back, and ``abandon`` undoes a run that never
    started. From its first event on, the response ends ``longest_seconds`` after the run started, whatever the run
    does; until then it waits for the run, whose calls of the model are bounded by its time (AST-02)."""
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[RunEvent | BaseException | None] = asyncio.Queue()
    stop = threading.Event()

    def publish(item: RunEvent | BaseException | None) -> None:
        try:
            loop.call_soon_threadsafe(queue.put_nowait, item)
        except RuntimeError:  # the event loop is closed: the server is stopping
            stop.set()

    def work() -> None:
        try:
            stream = events(stop)
            try:
                for event in stream:
                    publish(event)
            finally:
                if close := getattr(stream, "close", None):
                    close()
            publish(None)
        except BaseException as error:  # noqa: BLE001 - whatever ends the thread ends the stream
            publish(error)
        finally:
            release()

    deadline = loop.time() + longest_seconds  # from the run's start, not from its first event
    try:
        runs.start(work, stop)
    except BaseException:
        # First: what stopped the run's thread can stop the one that removes its messages too, and a cancelled request
        # starts none. Messages left behind are taken for dead in time; a place that is not given back never is.
        release()
        await anyio.to_thread.run_sync(abandon)
        raise
    try:
        first = await queue.get()
    except BaseException:
        stop.set()
        raise
    if isinstance(first, BaseException):
        raise first
    return _AnswerStream(_frames(first, queue, deadline), stop)


def _frame(event: RunEvent) -> bytes:
    return b"data: " + event_of(event).model_dump_json().encode() + b"\n\n"


async def _frames(
    first: RunEvent | None, queue: "asyncio.Queue[RunEvent | BaseException | None]", deadline: float
) -> AsyncIterator[bytes]:
    """Each event as a ``data:`` line, a comment while nothing happens, and an end by ``deadline`` whatever the run
    does. The last event is always one that ends the answer."""
    loop = asyncio.get_running_loop()
    item: RunEvent | BaseException | None = first
    ended = False
    while item is not None:
        if isinstance(item, BaseException):
            # The kind of error only: its message may hold what was asked or answered (AST-09).
            logger.error("assistant_stream_failed", extra={"error_type": type(item).__name__})
            yield _frame(RunFailed(ErrorCode.INTERNAL, "Something went wrong while answering."))
            return
        yield _frame(item)
        ended = isinstance(item, RunCompleted | RunFailed)
        while True:
            left = deadline - loop.time()
            if left <= 0:
                yield _frame(RunFailed(ErrorCode.INTERRUPTED, "The answer took too long and was stopped."))
                return
            try:
                item = await asyncio.wait_for(queue.get(), min(PING_SECONDS, left))
                break
            except TimeoutError:
                if loop.time() < deadline:
                    yield _PING
    if not ended:  # stopped, by a shutdown, before it could say how it ended
        yield _frame(RunFailed(ErrorCode.UNAVAILABLE, "The answer was stopped."))


# ------------------------------------------------------------------------------------------------------- the routes

STREAM = {
    "model": AssistantEvent,
    "description": "The answer as server-sent events: each `data:` line holds one JSON object. Comments are sent "
    "while nothing happens.",
}


def build_router(
    conversations: ConversationService,
    runs: RunService,
    under_way: Runs,
    auth: AuthDeps,
    request_transaction: Any,
    write_limit: Any,
    idempotent_creates: IdempotentCreates,
) -> list[APIRouter]:
    # Database-only, each request one request-scoped transaction.
    router = APIRouter(
        tags=["assistant"],
        dependencies=[Depends(auth.authenticate), Depends(request_transaction, scope="function"), write_limit],
    )
    # An answer waits for a model, so it has no request transaction, and a rate limit of its own.
    streams = APIRouter(tags=["assistant"], dependencies=[Depends(auth.authenticate)])
    Personal = Annotated[TenantContext, Depends(auth.personal)]
    Organization = Annotated[TenantContext, Depends(auth.organization)]
    Idempotent = Annotated[IdempotentCreate, Depends(idempotent_creates.dependency)]

    def conversation_page(ctx: TenantContext, limit: int, cursor: str | None) -> ConversationPage:
        records = conversations.list(ctx, limit, decode_cursor(cursor))
        last = records[-1] if len(records) == limit else None
        return ConversationPage(
            items=[Conversation.from_record(record) for record in records],
            next_cursor=encode_cursor(last.created_at, last.id) if last else None,
            can=ConversationCapabilities(use=conversations.capabilities(ctx).use),
            available=runs.available,
        )

    def message_page(ctx: TenantContext, conversation_id: UUID, limit: int, cursor: str | None) -> MessagePage:
        before = decode_cursor(cursor)
        records = conversations.messages(ctx, conversation_id, limit, before.id if before else None)
        oldest = records[-1] if len(records) == limit else None
        return MessagePage(
            items=[Message.from_record(record) for record in records],
            next_cursor=encode_cursor(oldest.created_at, oldest.id) if oldest else None,
            can=MessageCapabilities(use=conversations.capabilities(ctx).use),
        )

    async def answer(ctx: TenantContext, conversation_id: UUID, body: MessageSend) -> Response:
        run = await anyio.to_thread.run_sync(runs.prepare, ctx, conversation_id, body.id, body.text)
        return await answer_stream(
            under_way,
            lambda stop: runs.events(run, stop),
            run.release,
            lambda: runs.abandon(run),
            runs.limits.run_seconds + INTERRUPTED_AFTER_SECONDS,
        )

    # Each handler's name is its operation ID in the OpenAPI document, and its docstring the operation's description.
    @router.get(
        "/assistant/conversations",
        response_model=ConversationPage,
        responses=PAGE_ERRORS,
        dependencies=[requires(ASSISTANT_USE)],
    )
    def list_conversations(ctx: Personal, limit: Limit = DEFAULT_PAGE_SIZE, cursor: Cursor = None) -> ConversationPage:
        """List the caller's personal conversations with the assistant, newest first, one page at a time."""
        return conversation_page(ctx, limit, cursor)

    @router.post(
        "/assistant/conversations",
        response_model=Conversation,
        status_code=201,
        responses={**CREATE_ERRORS, **idempotency_responses()},
        dependencies=[requires(ASSISTANT_USE)],
    )
    def create_conversation(ctx: Personal, idempotent: Idempotent) -> Conversation | Response:
        """Start a personal conversation."""
        return idempotent.run(ctx, lambda: Conversation.from_record(conversations.create(ctx)))

    @router.get(
        "/assistant/conversations/{conversation_id}",
        response_model=Conversation,
        responses=READ_ERRORS,
        dependencies=[requires(ASSISTANT_USE)],
    )
    def get_conversation(conversation_id: UUID, ctx: Personal) -> Conversation:
        """One of the caller's personal conversations."""
        return Conversation.from_record(conversations.get(ctx, conversation_id))

    @router.delete(
        "/assistant/conversations/{conversation_id}",
        status_code=204,
        responses=DELETE_ERRORS,
        dependencies=[requires(ASSISTANT_USE)],
    )
    def delete_conversation(conversation_id: UUID, ctx: Personal) -> Response:
        """Delete a personal conversation and its messages."""
        conversations.delete(ctx, conversation_id)
        return Response(status_code=204)

    @router.get(
        "/assistant/conversations/{conversation_id}/messages",
        response_model=MessagePage,
        responses=MESSAGES_ERRORS,
        dependencies=[requires(ASSISTANT_USE)],
    )
    def list_messages(
        conversation_id: UUID, ctx: Personal, limit: Limit = DEFAULT_PAGE_SIZE, cursor: Cursor = None
    ) -> MessagePage:
        """The messages of a personal conversation, newest first, one page at a time."""
        return message_page(ctx, conversation_id, limit, cursor)

    @streams.post(
        "/assistant/conversations/{conversation_id}/messages",
        response_class=EventStream,
        responses={200: STREAM, **SEND_ERRORS},
        dependencies=[requires(ASSISTANT_USE)],
    )
    async def create_message(conversation_id: UUID, body: MessageSend, ctx: Personal) -> Response:
        """Send a message in a personal conversation; the answer is streamed."""
        return await answer(ctx, conversation_id, body)

    @router.get(
        "/orgs/{org_id}/assistant/conversations",
        response_model=ConversationPage,
        responses={**PAGE_ERRORS, **NOT_A_MEMBER},
        dependencies=[requires(ASSISTANT_USE)],
    )
    def list_org_conversations(
        ctx: Organization, limit: Limit = DEFAULT_PAGE_SIZE, cursor: Cursor = None
    ) -> ConversationPage:
        """List the caller's own conversations in the organization, newest first, one page at a time."""
        return conversation_page(ctx, limit, cursor)

    @router.post(
        "/orgs/{org_id}/assistant/conversations",
        response_model=Conversation,
        status_code=201,
        responses={**CREATE_ERRORS, **idempotency_responses(), **NOT_A_MEMBER},
        dependencies=[requires(ASSISTANT_USE)],
    )
    def create_org_conversation(ctx: Organization, idempotent: Idempotent) -> Conversation | Response:
        """Start a conversation in the organization. Only its creator reads it."""
        return idempotent.run(ctx, lambda: Conversation.from_record(conversations.create(ctx)))

    @router.get(
        "/orgs/{org_id}/assistant/conversations/{conversation_id}",
        response_model=Conversation,
        responses=READ_ERRORS,
        dependencies=[requires(ASSISTANT_USE)],
    )
    def get_org_conversation(conversation_id: UUID, ctx: Organization) -> Conversation:
        """One of the caller's own conversations in the organization."""
        return Conversation.from_record(conversations.get(ctx, conversation_id))

    @router.delete(
        "/orgs/{org_id}/assistant/conversations/{conversation_id}",
        status_code=204,
        responses=DELETE_ERRORS,
        dependencies=[requires(ASSISTANT_USE)],
    )
    def delete_org_conversation(conversation_id: UUID, ctx: Organization) -> Response:
        """Delete one of the caller's conversations in the organization, and its messages."""
        conversations.delete(ctx, conversation_id)
        return Response(status_code=204)

    @router.get(
        "/orgs/{org_id}/assistant/conversations/{conversation_id}/messages",
        response_model=MessagePage,
        responses=MESSAGES_ERRORS,
        dependencies=[requires(ASSISTANT_USE)],
    )
    def list_org_messages(
        conversation_id: UUID, ctx: Organization, limit: Limit = DEFAULT_PAGE_SIZE, cursor: Cursor = None
    ) -> MessagePage:
        """The messages of one of the caller's conversations in the organization, newest first."""
        return message_page(ctx, conversation_id, limit, cursor)

    @streams.post(
        "/orgs/{org_id}/assistant/conversations/{conversation_id}/messages",
        response_class=EventStream,
        responses={200: STREAM, **SEND_ERRORS},
        dependencies=[requires(ASSISTANT_USE)],
    )
    async def create_org_message(conversation_id: UUID, body: MessageSend, ctx: Organization) -> Response:
        """Send a message in a conversation in the organization; the answer is streamed."""
        return await answer(ctx, conversation_id, body)

    return [router, streams]
