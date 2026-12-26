"""PostgreSQL adapter for conversations.

Row-level security filters every statement by the transaction's role and context; the explicit filter on the user
and the organization is a second, independent guard, and what lets a page of conversations walk its index (DB-02).
All SQL uses bound parameters only.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.kernel.infrastructure.tenant_sql import KEYSET_ORDER, keyset_filter
from app.kernel.pagination import PageCursor
from app.kernel.search_sources import Found, title_match  # pack:app-search
from app.kernel.tenancy import ContextKind, TenantContext
from app.modules.assistant.domain import (
    Call,
    Conversation,
    MessageRole,
    MessageStatus,
    Part,
    Result,
    StoredMessage,
    Text,
    TokenUsage,
)

_CONVERSATION = "id, user_id, org_id, title, created_at, updated_at"
_MESSAGE = (
    "id, conversation_id, position, role, parts, status, error_code, "
    "input_tokens, output_tokens, cached_input_tokens, created_at, completed_at"
)


def _mine(ctx: TenantContext) -> tuple[str, tuple[object, ...]]:
    """The predicate that selects the caller's rows in their own context, and its parameters."""
    if ctx.kind is ContextKind.ORGANIZATION:
        return "org_id = %s AND user_id = %s", (ctx.org_id, ctx.user_id)
    return "user_id = %s AND org_id IS NULL", (ctx.user_id,)


def _encoded(part: Part) -> dict[str, Any]:
    match part:
        case Text(text):
            return {"type": "text", "text": text}
        case Call(call_id, name, label, arguments):
            return {"type": "call", "call_id": call_id, "name": name, "label": label, "arguments": dict(arguments)}
        case Result(call_id, name, content, is_error, untrusted, links, documents, also):
            return {
                "type": "result",
                "call_id": call_id,
                "name": name,
                "content": content,
                "is_error": is_error,
                "untrusted": untrusted,
                "links": list(links),
                "documents": list(documents),
                "also": list(also),
            }


def _decoded(part: dict[str, Any]) -> Part:
    match part["type"]:
        case "text":
            return Text(part["text"])
        case "call":
            return Call(part["call_id"], part["name"], part["label"], part["arguments"])
        case "result":
            return Result(
                part["call_id"],
                part["name"],
                part["content"],
                part["is_error"],
                part["untrusted"],
                tuple(part["links"]),
                tuple(part.get("documents", ())),  # stored by a version that kept none
                tuple(part.get("also", ())),  # likewise
            )
        case other:
            raise ValueError(f"unknown part of a stored message: {other!r}")


def _conversation(row: dict[str, Any]) -> Conversation:
    return Conversation(**row)


def _message(row: dict[str, Any]) -> StoredMessage:
    return StoredMessage(
        id=row["id"],
        conversation_id=row["conversation_id"],
        position=row["position"],
        role=MessageRole(row["role"]),
        parts=tuple(_decoded(part) for part in row["parts"]),
        status=MessageStatus(row["status"]),
        error_code=row["error_code"],
        usage=TokenUsage(row["input_tokens"], row["output_tokens"], row["cached_input_tokens"]),
        created_at=row["created_at"],
        completed_at=row["completed_at"],
    )


class PgConversationRepository:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def list(self, ctx: TenantContext, limit: int, after: PageCursor | None) -> list[Conversation]:
        mine, params = _mine(ctx)
        cursor_sql, cursor_params = keyset_filter(after)
        rows = self._all(
            f"SELECT {_CONVERSATION} FROM app.assistant_conversations "  # noqa: S608 - fragments are constants; values are bound parameters
            f"WHERE {mine} {cursor_sql} {KEYSET_ORDER} LIMIT %s",
            (*params, *cursor_params, limit),
        )
        return [_conversation(row) for row in rows]

    # pack:app-search:start
    def search_titles(self, ctx: TenantContext, query: str, limit: int) -> tuple[Found, ...]:
        """The caller's own conversations whose title holds every word of ``query``: the list's predicate, with
        the kernel's match and order (FIND-02, FIND-04)."""
        mine, params = _mine(ctx)
        match = title_match(query, "title", newest="updated_at")
        rows = self._all(
            "SELECT id, title, updated_at FROM app.assistant_conversations "  # noqa: S608 - fragments are constants; values are bound parameters
            f"WHERE {mine} AND {match.where} ORDER BY {match.order_by} LIMIT %s",
            (*params, *match.where_params, *match.order_params, limit),
        )
        return tuple(Found(id=row["id"], title=row["title"], updated_at=row["updated_at"]) for row in rows)

    # pack:app-search:end
    def get(self, ctx: TenantContext, conversation_id: UUID) -> Conversation | None:
        return self._conversation_row(ctx, conversation_id, "")

    def lock(self, ctx: TenantContext, conversation_id: UUID) -> Conversation | None:
        return self._conversation_row(ctx, conversation_id, "FOR UPDATE")

    def create(self, ctx: TenantContext, now: datetime) -> Conversation:
        row = self._one(
            "INSERT INTO app.assistant_conversations (user_id, org_id, created_at, updated_at) "  # noqa: S608 - fragments are constants; values are bound parameters
            f"VALUES (%s, %s, %s, %s) RETURNING {_CONVERSATION}",
            (ctx.user_id, ctx.org_id, now, now),
        )
        if row is None:  # pragma: no cover
            raise RuntimeError("insert returned no row")
        return _conversation(row)

    def delete(self, ctx: TenantContext, conversation_id: UUID) -> bool:
        mine, params = _mine(ctx)
        with self._conn.cursor() as cur:
            cur.execute(f"DELETE FROM app.assistant_conversations WHERE id = %s AND {mine}", (conversation_id, *params))  # noqa: S608 - fragments are constants; values are bound parameters
            return cur.rowcount == 1

    def touch(self, ctx: TenantContext, conversation_id: UUID, now: datetime, title: str = "") -> None:
        mine, params = _mine(ctx)
        self._conn.execute(
            "UPDATE app.assistant_conversations SET updated_at = %s, "  # noqa: S608 - fragments are constants; values are bound parameters
            f"title = CASE WHEN title = '' THEN %s ELSE title END WHERE id = %s AND {mine}",
            (now, title, conversation_id, *params),
        )

    def messages(
        self, ctx: TenantContext, conversation_id: UUID, limit: int, before: UUID | None = None
    ) -> Sequence[StoredMessage]:
        mine, params = _mine(ctx)
        older_sql, older_params = "", tuple[UUID, ...]()
        if before is not None:
            older_sql = (
                "AND position < (SELECT position FROM app.assistant_messages WHERE conversation_id = %s AND id = %s)"
            )
            older_params = (conversation_id, before)
        rows = self._all(
            f"SELECT {_MESSAGE} FROM app.assistant_messages "  # noqa: S608 - fragments are constants; values are bound parameters
            f"WHERE conversation_id = %s AND {mine} {older_sql} ORDER BY position DESC LIMIT %s",
            (conversation_id, *params, *older_params, limit),
        )
        return [_message(row) for row in rows]

    def has_message(self, ctx: TenantContext, conversation_id: UUID, message_id: UUID) -> bool:
        mine, params = _mine(ctx)
        row = self._one(
            f"SELECT 1 AS found FROM app.assistant_messages WHERE conversation_id = %s AND id = %s AND {mine}",  # noqa: S608 - fragments are constants; values are bound parameters
            (conversation_id, message_id, *params),
        )
        return row is not None

    def own_account_deleted(self, ctx: TenantContext) -> bool:
        deleted = "SELECT 1 AS gone FROM app.users WHERE id = %s AND deleted_at IS NOT NULL"
        return self._one(deleted, (ctx.user_id,)) is not None

    def running(self, ctx: TenantContext, conversation_id: UUID) -> StoredMessage | None:
        mine, params = _mine(ctx)
        row = self._one(
            f"SELECT {_MESSAGE} FROM app.assistant_messages "  # noqa: S608 - fragments are constants; values are bound parameters
            f"WHERE conversation_id = %s AND status = 'running' AND {mine}",
            (conversation_id, *params),
        )
        return None if row is None else _message(row)

    def add_message(
        self,
        ctx: TenantContext,
        conversation_id: UUID,
        *,
        message_id: UUID,
        role: MessageRole,
        parts: Sequence[Part],
        status: MessageStatus,
        now: datetime,
    ) -> StoredMessage:
        row = self._one(
            "INSERT INTO app.assistant_messages "  # noqa: S608 - fragments are constants; values are bound parameters
            "(conversation_id, id, user_id, org_id, position, role, parts, status, created_at, completed_at) "
            "VALUES (%s, %s, %s, %s, "
            "(SELECT coalesce(max(position), 0) + 1 FROM app.assistant_messages WHERE conversation_id = %s), "
            f"%s, %s, %s, %s, %s) RETURNING {_MESSAGE}",
            (
                conversation_id,
                message_id,
                ctx.user_id,
                ctx.org_id,
                conversation_id,
                role.value,
                Jsonb([_encoded(part) for part in parts]),
                status.value,
                now,
                now if status is MessageStatus.COMPLETE else None,
            ),
        )
        if row is None:  # pragma: no cover
            raise RuntimeError("insert returned no row")
        return _message(row)

    def remove_message(self, ctx: TenantContext, conversation_id: UUID, message_id: UUID) -> None:
        mine, params = _mine(ctx)
        self._conn.execute(
            f"DELETE FROM app.assistant_messages WHERE conversation_id = %s AND id = %s AND {mine}",  # noqa: S608 - fragments are constants; values are bound parameters
            (conversation_id, message_id, *params),
        )

    def untitle_if_empty(self, ctx: TenantContext, conversation_id: UUID) -> None:
        mine, params = _mine(ctx)
        self._conn.execute(
            f"UPDATE app.assistant_conversations SET title = '' WHERE id = %s AND {mine} AND NOT EXISTS "  # noqa: S608 - fragments are constants; values are bound parameters
            "(SELECT 1 FROM app.assistant_messages WHERE conversation_id = %s)",
            (conversation_id, *params, conversation_id),
        )

    def finish(
        self,
        ctx: TenantContext,
        conversation_id: UUID,
        message_id: UUID,
        *,
        parts: Sequence[Part],
        status: MessageStatus,
        error_code: str | None,
        usage: TokenUsage,
        now: datetime,
    ) -> StoredMessage | None:
        mine, params = _mine(ctx)
        row = self._one(
            "UPDATE app.assistant_messages SET parts = %s, status = %s, error_code = %s, input_tokens = %s, "  # noqa: S608 - fragments are constants; values are bound parameters
            "output_tokens = %s, cached_input_tokens = %s, completed_at = %s "
            f"WHERE conversation_id = %s AND id = %s AND status = 'running' AND {mine} RETURNING {_MESSAGE}",
            (
                Jsonb([_encoded(part) for part in parts]),
                status.value,
                error_code,
                usage.input_tokens,
                usage.output_tokens,
                usage.cached_input_tokens,
                now,
                conversation_id,
                message_id,
                *params,
            ),
        )
        return None if row is None else _message(row)

    def _conversation_row(self, ctx: TenantContext, conversation_id: UUID, lock: str) -> Conversation | None:
        mine, params = _mine(ctx)
        row = self._one(
            f"SELECT {_CONVERSATION} FROM app.assistant_conversations WHERE id = %s AND {mine} {lock}",  # noqa: S608 - fragments are constants; values are bound parameters
            (conversation_id, *params),
        )
        return None if row is None else _conversation(row)

    def _one(self, query: str, params: tuple[object, ...]) -> dict[str, Any] | None:
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(query, params)
            return cur.fetchone()

    def _all(self, query: str, params: tuple[object, ...]) -> Sequence[dict[str, Any]]:
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(query, params)
            return cur.fetchall()
