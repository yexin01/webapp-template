-- Knowledge base (design §10, RAG-01 to RAG-08): the documents a person adds, and the passages each is cut into,
-- with their vectors (pgvector) and their words (a tsvector).
--
-- A document belongs to exactly one user or one organization (RAG-01, DB-06), and every passage carries its owner,
-- copied by the trigger below, so that no policy joins. A document made of a file goes with the file, whatever
-- deletes it: the file's own request, or its owner's deletion (FILE-08, RAG-03).
--
-- Requests (app_api) add, read, retry and delete documents and read passages; system work (app_worker), the ingestion
-- handlers and the job reindex-knowledge, cuts and embeds them (tests/integration/test_rls.py lists what it holds).
--
-- MIG-02: additive. It creates an extension, two tables, a function and policies, and changes nothing existing.

-- The vector type lives where the database keeps its extensions: Supabase's schema "extensions" when there is one,
-- else "public". The runtime roles need to use that schema, and the statements below and the API's searches to name the
-- type without it. In any other schema neither would find it, so the migration stops there and says what to do.
SET LOCAL search_path = pg_catalog, public, extensions;
DO $$
DECLARE
  home name;
BEGIN
  SELECT n.nspname INTO home
  FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace WHERE e.extname = 'vector';
  IF home IS NULL THEN
    home := CASE WHEN EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'extensions')
                 THEN 'extensions' ELSE 'public' END;
    EXECUTE format('CREATE EXTENSION vector WITH SCHEMA %I', home);
  ELSIF home NOT IN ('public', 'extensions') THEN
    RAISE EXCEPTION 'The extension vector is installed in the schema "%", where the knowledge base cannot use it. Move it with ALTER EXTENSION vector SET SCHEMA public (or extensions), after checking that nothing else names it by its schema, then run the migrations again.', home;
  END IF;
  IF home <> 'public' THEN
    EXECUTE format('GRANT USAGE ON SCHEMA %I TO app_api, app_worker', home);
  END IF;
END
$$;

CREATE TABLE app.rag_documents (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id          uuid REFERENCES app.organizations (id) ON DELETE CASCADE,
  owner_user_id   uuid REFERENCES app.users (id) ON DELETE CASCADE,
  created_by      uuid REFERENCES app.users (id) ON DELETE SET NULL,
  -- Who last asked for it to be processed: what that costs is counted to them (LLM-15).
  requested_by    uuid REFERENCES app.users (id) ON DELETE SET NULL,
  source          text NOT NULL CHECK (source IN ('file', 'text', 'url')),
  file_id         uuid REFERENCES app.files (id) ON DELETE CASCADE,
  url             text CHECK (length(url) <= 2000),
  title           text NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
  -- A typed text or a page's, until it is cut into passages.
  source_text     text,
  status          text NOT NULL CHECK (status IN ('waiting', 'processing', 'ready', 'failed')),
  code            text CHECK (code ~ '^[a-z_]{1,40}$'),
  -- "The same content twice is one document" (RAG-02): of the text, once it is known.
  content_hash    bytea CHECK (octet_length(content_hash) = 32),
  embedding_model text CHECK (length(embedding_model) <= 200),
  chunk_count     bigint CHECK (chunk_count BETWEEN 1 AND 2000),
  embedded_count  bigint NOT NULL DEFAULT 0 CHECK (embedded_count >= 0),
  -- Which event of its ingestion is current: a handler of an older one leaves it alone.
  step            bigint NOT NULL DEFAULT 0,
  ready_at        timestamptz,
  created_at      timestamptz NOT NULL DEFAULT now(),
  updated_at      timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT rag_documents_single_tenant CHECK ((org_id IS NULL) <> (owner_user_id IS NULL)),
  -- A failed document says why; one being processed may, while it waits (for a budget of the day).
  CONSTRAINT rag_documents_reason CHECK (
    (status <> 'failed' OR code IS NOT NULL) AND (status IN ('processing', 'failed') OR code IS NULL)
  ),
  CONSTRAINT rag_documents_file CHECK ((source = 'file') = (file_id IS NOT NULL)),
  CONSTRAINT rag_documents_url CHECK ((source = 'url') = (url IS NOT NULL))
);
CREATE INDEX rag_documents_org_page_idx ON app.rag_documents (org_id, created_at DESC, id DESC)
  WHERE org_id IS NOT NULL;
CREATE INDEX rag_documents_owner_page_idx ON app.rag_documents (owner_user_id, created_at DESC, id DESC)
  WHERE owner_user_id IS NOT NULL;
CREATE UNIQUE INDEX rag_documents_org_content_idx ON app.rag_documents (org_id, content_hash)
  WHERE org_id IS NOT NULL AND content_hash IS NOT NULL;
CREATE UNIQUE INDEX rag_documents_owner_content_idx ON app.rag_documents (owner_user_id, content_hash)
  WHERE owner_user_id IS NOT NULL AND content_hash IS NOT NULL;
CREATE UNIQUE INDEX rag_documents_file_idx ON app.rag_documents (file_id) WHERE file_id IS NOT NULL;
CREATE INDEX rag_documents_created_by_idx ON app.rag_documents (created_by);
CREATE INDEX rag_documents_requested_by_idx ON app.rag_documents (requested_by);
-- What the job reindex-knowledge looks for, besides documents of another model.
CREATE INDEX rag_documents_unfinished_idx ON app.rag_documents (status, updated_at)
  WHERE status IN ('waiting', 'processing');

ALTER TABLE app.rag_documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.rag_documents FORCE ROW LEVEL SECURITY;

CREATE TABLE app.rag_chunks (
  document_id   uuid NOT NULL REFERENCES app.rag_documents (id) ON DELETE CASCADE,
  position      bigint NOT NULL CHECK (position >= 1),
  -- The document's owner, copied by the trigger below, so that a policy checks each statement once, not each row.
  org_id        uuid,
  owner_user_id uuid,
  label         text NOT NULL CHECK (length(label) <= 200),
  text          text NOT NULL CHECK (length(text) BETWEEN 1 AND 4000),
  overlap       bigint NOT NULL CHECK (overlap >= 0),  -- its first characters repeat the passage before it
  starts_run    boolean NOT NULL DEFAULT false,  -- nothing before goes on into it: joined, a blank line between
  embedding     vector(1024),  -- NULL until a step of the ingestion writes it (LLM-14)
  -- What a search by words looks in: the document's title, the passage's label and its text, filled by the trigger
  -- below. 'simple': the language of a text is not known, so words are matched as they are written.
  search        tsvector NOT NULL,
  PRIMARY KEY (document_id, position),
  CONSTRAINT rag_chunks_single_tenant CHECK ((org_id IS NULL) <> (owner_user_id IS NULL))
);
-- Vectors are of length 1 (LLM-14): the inner product is their cosine similarity.
CREATE INDEX rag_chunks_embedding_idx ON app.rag_chunks USING hnsw (embedding vector_ip_ops);
-- A request cannot use this index: under row-level security its full-text condition (@@, not leakproof) only filters
-- the rows the owner's index finds. It serves a search by a role that passes row-level security, such as an operator's.
CREATE INDEX rag_chunks_search_idx ON app.rag_chunks USING gin (search);
CREATE INDEX rag_chunks_org_idx ON app.rag_chunks (org_id) WHERE org_id IS NOT NULL;
CREATE INDEX rag_chunks_owner_idx ON app.rag_chunks (owner_user_id) WHERE owner_user_id IS NOT NULL;
CREATE INDEX rag_chunks_pending_idx ON app.rag_chunks (document_id, position) WHERE embedding IS NULL;

ALTER TABLE app.rag_chunks ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.rag_chunks FORCE ROW LEVEL SECURITY;

-- A passage gets from its document what it does not bring: the owner, and the title among the words it is found by.
-- A title stands on its document from the insert on, since neither runtime role may change it, so no other trigger is
-- needed to keep the words true.
CREATE FUNCTION app.own_rag_chunk() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
  title text;
  -- The title with what joins the words of a file's name replaced by spaces: PostgreSQL reads
  -- "Fabrikam-contract_2026.pdf" as one word. translate, not a character class such as [[:alnum:]], whose meaning
  -- depends on the database's locale.
  spaced text;
BEGIN
  SELECT d.org_id, d.owner_user_id, d.title INTO STRICT NEW.org_id, NEW.owner_user_id, title
  FROM app.rag_documents d WHERE d.id = NEW.document_id;
  spaced := translate(title, '-_./()[]{}<>', repeat(' ', 12));
  -- The text weighs 'A' and the rest the default 'D', which a search ranks far below it: a title makes a passage
  -- findable, it does not outrank a text. Each part is read by itself, so that an unclosed "<" in one does not swallow
  -- the next.
  NEW.search := to_tsvector('simple', title)
                || to_tsvector('simple', CASE WHEN spaced = title THEN '' ELSE spaced END)
                || to_tsvector('simple', NEW.label)
                || setweight(to_tsvector('simple', NEW.text), 'A');
  RETURN NEW;
END
$$;
REVOKE EXECUTE ON FUNCTION app.own_rag_chunk() FROM PUBLIC;
CREATE TRIGGER rag_chunks_owner BEFORE INSERT ON app.rag_chunks
  FOR EACH ROW EXECUTE FUNCTION app.own_rag_chunk();

-- ---------------------------------------------------------------------------
-- Requests (app_api): their own tenant, checked once per statement
-- ---------------------------------------------------------------------------

-- The only change a request makes is a retry: a failed document goes back to waiting or processing.
GRANT SELECT, INSERT, DELETE ON app.rag_documents TO app_api;
GRANT UPDATE (status, code, requested_by, step, updated_at) ON app.rag_documents TO app_api;
CREATE POLICY rag_documents_api_select ON app.rag_documents FOR SELECT TO app_api
  USING (
    CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND owner_user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );
CREATE POLICY rag_documents_api_insert ON app.rag_documents FOR INSERT TO app_api
  WITH CHECK (
    created_by = (SELECT app.ctx_user_id()) AND requested_by = (SELECT app.ctx_user_id())
    AND status IN ('waiting', 'processing') AND chunk_count IS NULL AND embedding_model IS NULL AND ready_at IS NULL
    -- A file of another tenant is not visible here (its own policy), so a document cannot be made of it.
    AND (file_id IS NULL OR EXISTS (SELECT 1 FROM app.files f WHERE f.id = file_id))
    AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND owner_user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );
CREATE POLICY rag_documents_api_update ON app.rag_documents FOR UPDATE TO app_api
  USING (
    status = 'failed' AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND owner_user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  )
  WITH CHECK (
    status IN ('waiting', 'processing') AND requested_by = (SELECT app.ctx_user_id())
    AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND owner_user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );
CREATE POLICY rag_documents_api_delete ON app.rag_documents FOR DELETE TO app_api
  USING (
    CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND owner_user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );

GRANT SELECT ON app.rag_chunks TO app_api;
CREATE POLICY rag_chunks_api_select ON app.rag_chunks FOR SELECT TO app_api
  USING (
    CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND owner_user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );

-- ---------------------------------------------------------------------------
-- System work (app_worker): ingestion and the job reindex-knowledge
-- ---------------------------------------------------------------------------

GRANT SELECT ON app.rag_documents TO app_worker;
GRANT UPDATE (status, code, content_hash, source_text, embedding_model, chunk_count, embedded_count, step, ready_at,
              updated_at) ON app.rag_documents TO app_worker;
CREATE POLICY rag_documents_worker_select ON app.rag_documents FOR SELECT TO app_worker USING (true);
CREATE POLICY rag_documents_worker_update ON app.rag_documents FOR UPDATE TO app_worker
  USING (true) WITH CHECK (true);

GRANT SELECT, INSERT, DELETE ON app.rag_chunks TO app_worker;
GRANT UPDATE (embedding) ON app.rag_chunks TO app_worker;
CREATE POLICY rag_chunks_worker_select ON app.rag_chunks FOR SELECT TO app_worker USING (true);
CREATE POLICY rag_chunks_worker_insert ON app.rag_chunks FOR INSERT TO app_worker WITH CHECK (true);
CREATE POLICY rag_chunks_worker_update ON app.rag_chunks FOR UPDATE TO app_worker USING (true) WITH CHECK (true);
CREATE POLICY rag_chunks_worker_delete ON app.rag_chunks FOR DELETE TO app_worker USING (true);

-- The event requests record (KnowledgeService: a document added or tried again).
CREATE POLICY rag_outbox_api_insert ON app.outbox FOR INSERT TO app_api
  WITH CHECK (
    (SELECT app.ctx_user_id()) IS NOT NULL AND status = 'pending' AND attempts = 0
    AND event_type IN ('rag.document_added')
  );
