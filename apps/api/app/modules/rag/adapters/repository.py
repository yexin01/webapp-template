"""PostgreSQL adapter for the knowledge base (RAG-01, RAG-05).

A request's statements run as app_api: row-level security filters them by the transaction's context, and the explicit
tenant filters (``app.kernel.infrastructure.tenant_sql``) are a second, independent guard (DB-02) that also lets the
owner's indexes serve them. System work runs as app_worker, whose statements name the document they work on. All SQL
uses bound parameters only; a vector is bound as text and cast.

The vector type and its operators live in the schema the extension was installed in (``public``, or Supabase's
``extensions``), so statements that name them first set a transaction-local search_path that holds both."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from app.kernel.infrastructure.tenant_sql import KEYSET_ORDER, keyset_filter, owner_columns, tenant_filter
from app.kernel.pagination import PageCursor
from app.kernel.search_sources import Found, title_match  # pack:app-search
from app.kernel.tenancy import TenantContext
from app.modules.rag.domain import Candidate, Chunk, Document, DocumentCode, DocumentSource, DocumentStatus
from app.modules.rag.ports import NewDocument, Stored

_COLUMNS = (
    "id, org_id, owner_user_id, created_by, requested_by, source, file_id, url, title, status, code, "
    "embedding_model, chunk_count, embedded_count, step, ready_at, created_at, updated_at"
)
# How far a filtered HNSW scan may look, and how many it keeps at once: pgvector's iterative scans, which read on until
# enough rows pass the filter, in exact order of distance.
_EF_SEARCH = 100
# Of the passages that hold the words of a query, at most this many are ranked, whichever the database meets first: a
# common word is in most of a large knowledge base, and ranking every match took seconds.
_RANKED_MATCHES = 5_000
_MAX_SCAN_TUPLES = 40_000
_VECTOR_SETTINGS = f"""
    SELECT set_config('search_path', 'pg_catalog, public, extensions', true),
           set_config('hnsw.iterative_scan', 'strict_order', true),
           set_config('hnsw.ef_search', '{_EF_SEARCH}', true),
           set_config('hnsw.max_scan_tuples', '{_MAX_SCAN_TUPLES}', true)
"""
# Whether whoever owns the document d is marked deleted (identity): the person of their own, or the organization.
_OWNER_DELETED = (
    "(EXISTS (SELECT 1 FROM app.users u WHERE u.id = d.owner_user_id AND u.deleted_at IS NOT NULL) "
    "OR EXISTS (SELECT 1 FROM app.organizations o WHERE o.id = d.org_id AND o.deleted_at IS NOT NULL))"
)
# The documents as a search reads them: without their owner columns, so that the tenant filter is the passages'.
_SEARCHED = "(SELECT id, title, status, embedding_model FROM app.rag_documents) d ON d.id = c.document_id"


def _vector(values: Sequence[float]) -> str:
    return "[" + ",".join(f"{value:.8g}" for value in values) + "]"


def _document(row: dict[str, Any]) -> Document:
    return Document(
        id=row["id"],
        org_id=row["org_id"],
        owner_user_id=row["owner_user_id"],
        created_by=row["created_by"],
        requested_by=row["requested_by"],
        source=DocumentSource(row["source"]),
        file_id=row["file_id"],
        url=row["url"],
        title=row["title"],
        status=DocumentStatus(row["status"]),
        code=DocumentCode(row["code"]) if row["code"] is not None else None,
        embedding_model=row["embedding_model"],
        chunk_count=row["chunk_count"],
        embedded_count=row["embedded_count"],
        step=row["step"],
        ready_at=row["ready_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _candidate(row: dict[str, Any]) -> Candidate:
    return Candidate(
        document_id=row["document_id"],
        position=row["position"],
        title=row["title"],
        label=row["label"],
        text=row["text"],
        overlap=row["overlap"],
        starts_run=row["starts_run"],
        similarity=float(row["similarity"]),
        lexical=False,
    )


class PgKnowledgeRepository:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    # -- A request -----------------------------------------------------------------------------------------------

    def lock_documents(self, ctx: TenantContext) -> None:
        org_id, owner_user_id = owner_columns(ctx)
        owner = f"rag:documents:{org_id or owner_user_id}"
        self._conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (owner,))

    def count(self, ctx: TenantContext) -> int:
        tenant_sql, params = tenant_filter(ctx)
        rows = self._rows(f"SELECT count(*) AS n FROM app.rag_documents WHERE {tenant_sql}", params)  # noqa: S608
        return int(rows[0]["n"])

    def insert(self, ctx: TenantContext, document: NewDocument) -> Document | None:
        org_id, owner_user_id = owner_columns(ctx)
        query = f"""
            INSERT INTO app.rag_documents (org_id, owner_user_id, created_by, requested_by, source, file_id, url,
                                           title, source_text, status, content_hash)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT DO NOTHING
            RETURNING {_COLUMNS}
            """  # noqa: S608 - column list is a constant
        values = (
            org_id,
            owner_user_id,
            ctx.user_id,
            ctx.user_id,
            document.source.value,
            document.file_id,
            document.url,
            document.title,
            document.source_text,
            document.status.value,
            document.content_hash,
        )
        try:
            with self._conn.transaction():  # a savepoint: a refused insert leaves the transaction usable
                rows = self._rows(query, values)
        except (psycopg.errors.ForeignKeyViolation, psycopg.errors.InsufficientPrivilege):
            # A file deleted since it was looked at: the policy or the foreign key no longer finds it.
            if document.file_id is None:
                raise
            return None
        return _document(rows[0]) if rows else None

    def by_content(self, ctx: TenantContext, content_hash: bytes) -> Document | None:
        return self._one(ctx, "content_hash = %s", content_hash)

    def by_file(self, ctx: TenantContext, file_id: UUID) -> Document | None:
        return self._one(ctx, "file_id = %s", file_id)

    def get(self, ctx: TenantContext, document_id: UUID) -> Document | None:
        return self._one(ctx, "id = %s", document_id)

    # pack:mcp:start
    def first_passages(self, ctx: TenantContext, document_id: UUID, limit: int) -> builtins.list[Chunk]:
        tenant_sql, params = tenant_filter(ctx)
        rows = self._rows(
            f"""
            SELECT label, text, overlap, starts_run FROM app.rag_chunks
            WHERE document_id = %s AND {tenant_sql}
            ORDER BY position LIMIT %s
            """,  # noqa: S608 - fragments are constants; values are bound parameters
            (document_id, *params, limit),
        )
        return [Chunk(row["label"], row["text"], row["overlap"], row["starts_run"]) for row in rows]

    # pack:mcp:end
    def _one(self, ctx: TenantContext, condition: str, value: object) -> Document | None:
        tenant_sql, params = tenant_filter(ctx)
        rows = self._rows(
            f"SELECT {_COLUMNS} FROM app.rag_documents WHERE {condition} AND {tenant_sql}",  # noqa: S608
            (value, *params),
        )
        return _document(rows[0]) if rows else None

    def list(self, ctx: TenantContext, limit: int, after: PageCursor | None) -> list[Document]:
        tenant_sql, params = tenant_filter(ctx)
        cursor_sql, cursor_params = keyset_filter(after)
        rows = self._rows(
            f"SELECT {_COLUMNS} FROM app.rag_documents WHERE {tenant_sql} {cursor_sql} {KEYSET_ORDER} LIMIT %s",  # noqa: S608
            [*params, *cursor_params, limit],
        )
        return [_document(row) for row in rows]

    # pack:app-search:start
    def search_titles(self, ctx: TenantContext, query: str, limit: int) -> tuple[Found, ...]:
        """The documents the list shows whose title holds every word of ``query``: the list's tenant predicate, with
        the kernel's match and order (FIND-02, FIND-04)."""
        tenant_sql, params = tenant_filter(ctx)
        match = title_match(query, "title", newest="updated_at")
        rows = self._rows(
            f"""
            SELECT id, title, updated_at FROM app.rag_documents
            WHERE {tenant_sql} AND {match.where}
            ORDER BY {match.order_by}
            LIMIT %s
            """,  # noqa: S608 - fragments are constants; values are bound parameters
            [*params, *match.where_params, *match.order_params, limit],
        )
        return tuple(Found(id=row["id"], title=row["title"], updated_at=row["updated_at"]) for row in rows)

    # pack:app-search:end
    def delete(self, ctx: TenantContext, document_id: UUID) -> bool:
        tenant_sql, params = tenant_filter(ctx)
        deleted = self._conn.execute(
            f"DELETE FROM app.rag_documents WHERE id = %s AND {tenant_sql}",  # noqa: S608
            (document_id, *params),
        )
        return deleted.rowcount == 1

    def retry(self, ctx: TenantContext, document_id: UUID, status: DocumentStatus) -> Document | None:
        tenant_sql, params = tenant_filter(ctx)
        rows = self._rows(
            f"""
            UPDATE app.rag_documents SET status = %s, code = NULL, requested_by = %s, step = step + 1,
                   updated_at = now()
            WHERE id = %s AND {tenant_sql} AND status = 'failed'
            RETURNING {_COLUMNS}
            """,  # noqa: S608
            (status.value, ctx.user_id, document_id, *params),
        )
        return _document(rows[0]) if rows else None

    def by_meaning(
        self, ctx: TenantContext, vector: Sequence[float], model: str, limit: int
    ) -> builtins.list[Candidate]:
        tenant_sql, params = tenant_filter(ctx)
        self._conn.execute(_VECTOR_SETTINGS)
        literal = _vector(vector)
        query = f"""
            SELECT c.document_id, c.position, d.title, c.label, c.text, c.overlap, c.starts_run,
                   -(c.embedding <#> %s::vector) AS similarity
            FROM app.rag_chunks c JOIN {_SEARCHED}
            WHERE {tenant_sql} AND d.status = 'ready' AND d.embedding_model = %s
            ORDER BY (c.embedding <#> %s::vector){{exact}}
            LIMIT %s
        """  # noqa: S608 - fragments are constants
        values = (literal, *params, model, literal, limit)
        rows = self._rows(query.format(exact=""), values)
        if len(rows) < limit:
            # The index may have stopped before enough rows passed the filter. "+ 0" keeps the planner off it, so
            # this finds every row the owner has: as dear as the owner's knowledge base is large, and no dearer.
            rows = self._rows(query.format(exact=" + 0"), values)
        return [_candidate(row) for row in rows]

    def by_words(
        self, ctx: TenantContext, words: str, vector: Sequence[float], model: str, limit: int
    ) -> builtins.list[Candidate]:
        tenant_sql, params = tenant_filter(ctx)
        self._conn.execute(_VECTOR_SETTINGS)
        # The text and the similarity are read for the passages kept only: a vector is read from storage for each, and
        # words may match most of a large knowledge base.
        rows = self._rows(
            f"""
            SELECT best.document_id, best.position, best.title, c.label, c.text, c.overlap, c.starts_run,
                   -(c.embedding <#> %s::vector) AS similarity
            FROM (
              SELECT matched.document_id, matched.position, matched.title,
                     ts_rank_cd('{{0.02, 0.2, 0.4, 1.0}}', matched.search, matched.words) AS rank  -- {{D, C, B, A}}
              FROM (
                SELECT c.document_id, c.position, d.title, c.search, words
                FROM websearch_to_tsquery('simple', %s) AS words,
                     app.rag_chunks c JOIN {_SEARCHED}
                WHERE {tenant_sql} AND d.status = 'ready' AND d.embedding_model = %s AND c.search @@ words
                  -- A query of nothing but exclusions ("-draft") asks for every passage without them: not a search.
                  AND querytree(words) NOT IN ('', 'T')
                LIMIT %s
              ) AS matched
              ORDER BY rank DESC, matched.document_id, matched.position
              LIMIT %s
            ) AS best
            JOIN app.rag_chunks c USING (document_id, position)
            ORDER BY best.rank DESC, best.document_id, best.position
            """,  # noqa: S608
            (_vector(vector), words, *params, model, _RANKED_MATCHES, limit),
        )
        return [_candidate(row) for row in rows]

    def waiting_for_reindex(self, ctx: TenantContext, model: str) -> int:
        tenant_sql, params = tenant_filter(ctx)
        rows = self._rows(
            f"""
            SELECT count(*) AS n FROM app.rag_documents
            WHERE {tenant_sql} AND ((status = 'ready' AND embedding_model IS DISTINCT FROM %s)
                                    OR (status = 'processing' AND ready_at IS NOT NULL))
            """,  # noqa: S608
            (*params, model),
        )
        return int(rows[0]["n"])

    # -- Ingestion and the job -------------------------------------------------------------------------------------

    def load(self, document_id: UUID) -> Stored | None:
        rows = self._rows(
            f"SELECT {_COLUMNS}, source_text, {_OWNER_DELETED} AS owner_deleted "  # noqa: S608
            "FROM app.rag_documents d WHERE id = %s FOR UPDATE",
            (document_id,),
        )
        return Stored(_document(rows[0]), rows[0]["source_text"], rows[0]["owner_deleted"]) if rows else None

    def waiting_for_file(self, file_id: UUID) -> builtins.list[Document]:
        rows = self._rows(
            f"SELECT {_COLUMNS} FROM app.rag_documents WHERE file_id = %s AND status = 'waiting' FOR UPDATE",  # noqa: S608
            (file_id,),
        )
        return [_document(row) for row in rows]

    def store_passages(self, document_id: UUID, chunks: Sequence[Chunk], *, content_hash: bytes, model: str) -> bool:
        try:
            with self._conn.transaction():  # a savepoint: a duplicate leaves the transaction usable
                self._conn.execute(
                    """
                    UPDATE app.rag_documents
                    SET content_hash = %s, chunk_count = %s, embedded_count = 0, embedding_model = %s,
                        status = 'processing', code = NULL, source_text = NULL, updated_at = now()
                    WHERE id = %s
                    """,
                    (content_hash, len(chunks), model, document_id),
                )
        except psycopg.errors.UniqueViolation:
            return False
        with self._conn.cursor() as cursor:
            cursor.executemany(
                """
                INSERT INTO app.rag_chunks (document_id, position, label, text, overlap, starts_run)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                [(document_id, n, c.label, c.text, c.overlap, c.starts_run) for n, c in enumerate(chunks, start=1)],
            )
        return True

    def pending(self, document_id: UUID, limit: int) -> builtins.list[tuple[int, str, str]]:
        rows = self._rows(
            """
            SELECT position, label, text FROM app.rag_chunks WHERE document_id = %s AND embedding IS NULL
            ORDER BY position LIMIT %s
            """,
            (document_id, limit),
        )
        return [(row["position"], row["label"], row["text"]) for row in rows]

    def write_vectors(self, document_id: UUID, vectors: Sequence[tuple[int, Sequence[float]]]) -> None:
        self._conn.execute(_VECTOR_SETTINGS)
        with self._conn.cursor() as cursor:
            cursor.executemany(
                """
                UPDATE app.rag_chunks SET embedding = %s::vector
                WHERE document_id = %s AND position = %s AND embedding IS NULL
                """,
                [(_vector(vector), document_id, position) for position, vector in vectors],
            )
        # Progress: the job gives up only a document that gets nowhere for days, and this one waits for nothing now.
        self._conn.execute("UPDATE app.rag_documents SET code = NULL, updated_at = now() WHERE id = %s", (document_id,))

    def note(self, document_id: UUID, code: DocumentCode) -> None:
        # No progress: ``updated_at`` stays, so that the job still gives up a document that only waits.
        self._conn.execute("UPDATE app.rag_documents SET code = %s WHERE id = %s", (code.value, document_id))

    def advance(self, document_id: UUID) -> int:
        rows = self._rows(
            """
            UPDATE app.rag_documents
            SET step = step + 1, code = NULL, updated_at = now(), embedded_count = (
              SELECT count(*) FROM app.rag_chunks WHERE document_id = %s AND embedding IS NOT NULL)
            WHERE id = %s
            RETURNING step
            """,
            (document_id, document_id),
        )
        return int(rows[0]["step"])

    def renew(self, document_id: UUID) -> int:
        rows = self._rows("UPDATE app.rag_documents SET step = step + 1 WHERE id = %s RETURNING step", (document_id,))
        return int(rows[0]["step"])

    def finish(self, document_id: UUID) -> None:
        self._conn.execute(
            """
            UPDATE app.rag_documents
            SET status = 'ready', code = NULL, embedded_count = chunk_count, ready_at = now(), step = step + 1,
                updated_at = now()
            WHERE id = %s
            """,
            (document_id,),
        )

    def fail(self, document_id: UUID, code: DocumentCode) -> None:
        self._conn.execute(
            """
            UPDATE app.rag_documents SET status = 'failed', code = %s, step = step + 1, updated_at = now(),
                   embedded_count = (SELECT count(*) FROM app.rag_chunks
                                     WHERE document_id = %s AND embedding IS NOT NULL)
            WHERE id = %s AND status IN ('waiting', 'processing')
            """,
            (code.value, document_id, document_id),
        )

    def restart_vectors(self, document_id: UUID, model: str) -> int:
        self._conn.execute("UPDATE app.rag_chunks SET embedding = NULL WHERE document_id = %s", (document_id,))
        rows = self._rows(
            """
            UPDATE app.rag_documents
            SET status = 'processing', code = NULL, embedding_model = %s, embedded_count = 0, step = step + 1,
                updated_at = now()
            WHERE id = %s
            RETURNING step
            """,
            (model, document_id),
        )
        return int(rows[0]["step"])

    def of_other_models(self, model: str, limit: int) -> builtins.list[UUID]:
        rows = self._rows(
            f"""
            SELECT id FROM app.rag_documents d WHERE status = 'ready' AND embedding_model IS DISTINCT FROM %s
              AND NOT {_OWNER_DELETED}
            ORDER BY updated_at, id LIMIT %s
            """,  # noqa: S608
            (model, limit),
        )
        return [row["id"] for row in rows]

    def embedding_again(self) -> int:
        rows = self._rows(
            f"""
            SELECT count(*) AS n FROM app.rag_documents d WHERE status = 'processing' AND ready_at IS NOT NULL
              AND NOT {_OWNER_DELETED}
            """,  # noqa: S608
            (),
        )
        return int(rows[0]["n"])

    def embedded_within(self, hours: int) -> bool:
        rows = self._rows(
            """
            SELECT EXISTS (
              SELECT 1 FROM app.rag_documents d
              WHERE d.ready_at > now() - make_interval(hours => %s)
                 OR (d.status = 'processing' AND d.updated_at > now() - make_interval(hours => %s)
                     AND EXISTS (SELECT 1 FROM app.rag_chunks c
                                 WHERE c.document_id = d.id AND c.embedding IS NOT NULL))
            ) AS found
            """,
            (hours, hours),
        )
        return bool(rows[0]["found"])

    def unchanged_for(self, hours: int, limit: int, after: Document | None = None) -> builtins.list[Document]:
        cursor_sql, params = ("AND (updated_at, id) > (%s, %s)", (after.updated_at, after.id)) if after else ("", ())
        rows = self._rows(
            f"""
            SELECT {_COLUMNS} FROM app.rag_documents
            WHERE status IN ('waiting', 'processing') AND updated_at < now() - make_interval(hours => %s) {cursor_sql}
            ORDER BY updated_at, id LIMIT %s
            """,  # noqa: S608
            (hours, *params, limit),
        )
        return [_document(row) for row in rows]

    def _rows(self, query: str, params: Sequence[object]) -> builtins.list[dict[str, Any]]:
        with self._conn.cursor(row_factory=dict_row) as cursor:
            return cursor.execute(query, params).fetchall()
