-- Files (design §8, FILE-01 to FILE-09): what is uploaded, the text read from it, and the objects to delete.
--
-- A file belongs to exactly one user or one organization, as a project does (DB-06). Its owner's deletion takes it
-- with them (ON DELETE CASCADE, where app.projects refuses), and the trigger below queues the deletion of its object
-- in the same transaction, whatever deletes the row (FILE-08). An organization's file stays when its uploader goes.
--
-- Unlike a project, a file is also read and written by system work: the outbox handler that extracts its text, the
-- sweep job, and other modules' handlers (FileService.read_text). app_worker holds those rows' columns that work
-- writes, and nothing else (tests/integration/test_rls.py pins the list).
--
-- MIG-02: additive. It creates a role, three tables, two functions and policies, and changes nothing existing.

CREATE TABLE app.files (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id            uuid REFERENCES app.organizations (id) ON DELETE CASCADE,
  owner_user_id     uuid REFERENCES app.users (id) ON DELETE CASCADE,
  created_by        uuid REFERENCES app.users (id) ON DELETE SET NULL,
  name              text NOT NULL CHECK (length(name) BETWEEN 1 AND 255),
  media_type        text NOT NULL CHECK (length(media_type) BETWEEN 1 AND 100),
  size_bytes        bigint NOT NULL CHECK (size_bytes > 0),
  status            text NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'processing', 'ready', 'unsupported', 'failed')),
  code              text CHECK (code ~ '^[a-z_]{1,40}$'),
  detected_type     text CHECK (length(detected_type) <= 100),
  characters        bigint CHECK (characters >= 0),
  sha256            bytea CHECK (octet_length(sha256) = 32),
  object_key        text NOT NULL,
  upload_expires_at timestamptz NOT NULL,
  completed_at      timestamptz,
  processing_at     timestamptz,
  processed_at      timestamptz,
  created_at        timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT files_single_tenant CHECK ((org_id IS NULL) <> (owner_user_id IS NULL)),
  CONSTRAINT files_reason CHECK ((status IN ('unsupported', 'failed')) = (code IS NOT NULL)),
  -- A key is made of identifiers and leads with its owner, so a row can name only its own owner's objects
  -- (FILE-04, app.modules.files.domain). The upload address writes under staging/, never where a file is read from.
  CONSTRAINT files_object_key CHECK (starts_with(
    object_key,
    CASE WHEN status = 'pending' THEN 'staging/' ELSE 'files/' END
    || CASE WHEN org_id IS NULL THEN 'user/' || owner_user_id::text ELSE 'org/' || org_id::text END
    || '/' || id::text
  ))
);
CREATE INDEX files_org_page_idx ON app.files (org_id, created_at DESC, id DESC) WHERE org_id IS NOT NULL;
CREATE INDEX files_owner_page_idx ON app.files (owner_user_id, created_at DESC, id DESC)
  WHERE owner_user_id IS NOT NULL;
CREATE INDEX files_created_by_idx ON app.files (created_by);
-- What the sweep job looks for.
CREATE INDEX files_unfinished_idx ON app.files (status, created_at) WHERE status IN ('pending', 'processing');

ALTER TABLE app.files ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.files FORCE ROW LEVEL SECURITY;

CREATE TABLE app.file_parts (
  file_id       uuid NOT NULL REFERENCES app.files (id) ON DELETE CASCADE,
  position      bigint NOT NULL CHECK (position >= 1),
  label         text NOT NULL CHECK (length(label) <= 200),
  text          text NOT NULL,
  -- The file's owner, copied by the trigger below, so that a policy checks each statement once, not each row.
  org_id        uuid,
  owner_user_id uuid,
  PRIMARY KEY (file_id, position),
  CONSTRAINT file_parts_single_tenant CHECK ((org_id IS NULL) <> (owner_user_id IS NULL))
);

ALTER TABLE app.file_parts ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.file_parts FORCE ROW LEVEL SECURITY;

CREATE FUNCTION app.own_file_part() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
  SELECT f.org_id, f.owner_user_id INTO STRICT NEW.org_id, NEW.owner_user_id
  FROM app.files f WHERE f.id = NEW.file_id;
  RETURN NEW;
END
$$;
REVOKE EXECUTE ON FUNCTION app.own_file_part() FROM PUBLIC;
CREATE TRIGGER file_parts_owner BEFORE INSERT ON app.file_parts
  FOR EACH ROW EXECUTE FUNCTION app.own_file_part();

-- Objects to delete. No foreign key: an entry outlives the file it names.
CREATE TABLE app.file_deletions (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  file_id    uuid NOT NULL,
  object_key text NOT NULL
             CHECK (object_key ~ '^(files|staging)/(user|org)/[0-9a-f-]{36}/[0-9a-f-]{36}(/[0-9a-f]{32})?$'),
  not_before timestamptz NOT NULL DEFAULT now(),
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX file_deletions_due_idx ON app.file_deletions (not_before, id);
CREATE INDEX file_deletions_file_idx ON app.file_deletions (file_id);

ALTER TABLE app.file_deletions ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.file_deletions FORCE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------------------
-- Every deleted row queues its object
-- ---------------------------------------------------------------------------

-- The trigger that queues runs with a role of its own, which may only append to the queue: a trigger fired by a
-- cascade runs as the role that deleted the user or organization, which may hold nothing here. Created like
-- app_membership_lock: without LOGIN or a password, and only when missing.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_file_queue') THEN
    BEGIN
      CREATE ROLE app_file_queue NOLOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB NOREPLICATION;
    EXCEPTION WHEN duplicate_object OR unique_violation THEN
      NULL; -- created by a migration run on another database of this server
    END;
  END IF;
END
$$;

-- The migration role hands the function to it below, which a role that is not a superuser may do only for a role
-- it can SET ROLE to. Named, never CURRENT_USER (see the first migration).
DO $$
BEGIN
  EXECUTE format('GRANT app_file_queue TO %I', current_user);
END
$$;

CREATE FUNCTION app.queue_file_deletion() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
  INSERT INTO app.file_deletions (file_id, object_key) VALUES (OLD.id, OLD.object_key);
  -- An upload address may still be valid, so bytes can arrive after the row is gone: its key is queued once more,
  -- for after the address has expired.
  IF OLD.status = 'pending' AND OLD.upload_expires_at > now() - interval '1 hour' THEN
    INSERT INTO app.file_deletions (file_id, object_key, not_before)
    VALUES (OLD.id, OLD.object_key, OLD.upload_expires_at + interval '1 hour');
  END IF;
  RETURN NULL;
END
$$;
REVOKE EXECUTE ON FUNCTION app.queue_file_deletion() FROM PUBLIC;
CREATE TRIGGER files_queue_deletion AFTER DELETE ON app.files
  FOR EACH ROW EXECUTE FUNCTION app.queue_file_deletion();

GRANT USAGE ON SCHEMA app TO app_file_queue;
GRANT INSERT ON app.file_deletions TO app_file_queue;
CREATE POLICY file_deletions_queue_insert ON app.file_deletions FOR INSERT TO app_file_queue WITH CHECK (true);

-- Without superuser rights, the new owner needs CREATE on the schema, as in the core schema's hand-over.
GRANT CREATE ON SCHEMA app TO app_file_queue;
ALTER FUNCTION app.queue_file_deletion() OWNER TO app_file_queue;
REVOKE CREATE ON SCHEMA app FROM app_file_queue;

-- ---------------------------------------------------------------------------
-- Requests (app_api): their own tenant, checked once per statement
-- ---------------------------------------------------------------------------

-- The only change a request makes is a completion: pending to processing, under the file's final key.
GRANT SELECT, INSERT, DELETE ON app.files TO app_api;
GRANT UPDATE (status, object_key, completed_at) ON app.files TO app_api;
CREATE POLICY files_api_select ON app.files FOR SELECT TO app_api
  USING (
    CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND owner_user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );
CREATE POLICY files_api_insert ON app.files FOR INSERT TO app_api
  WITH CHECK (
    created_by = (SELECT app.ctx_user_id()) AND status = 'pending' AND sha256 IS NULL
    AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND owner_user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );
CREATE POLICY files_api_update ON app.files FOR UPDATE TO app_api
  USING (
    status = 'pending' AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND owner_user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  )
  WITH CHECK (
    status = 'processing' AND CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND owner_user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );
CREATE POLICY files_api_delete ON app.files FOR DELETE TO app_api
  USING (
    CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND owner_user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );

GRANT SELECT ON app.file_parts TO app_api;
CREATE POLICY file_parts_api_select ON app.file_parts FOR SELECT TO app_api
  USING (
    CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN org_id IS NULL AND owner_user_id = (SELECT app.ctx_user_id())
      ELSE org_id = (SELECT app.ctx_org_id()) AND EXISTS (
        SELECT 1 FROM app.organization_memberships membership
        WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );

-- A completion writes down the key it is about to copy to before it copies, so that a crash leaves no object
-- behind, and queues the staging key: only keys of the caller's own tenant, which lead with the owner.
GRANT SELECT, INSERT, DELETE ON app.file_deletions TO app_api;
CREATE POLICY file_deletions_api_select ON app.file_deletions FOR SELECT TO app_api
  USING (
    CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN split_part(object_key, '/', 2) = 'user' AND split_part(object_key, '/', 3) = (SELECT app.ctx_user_id())::text
      ELSE split_part(object_key, '/', 2) = 'org' AND split_part(object_key, '/', 3) = (SELECT app.ctx_org_id())::text
        AND EXISTS (
          SELECT 1 FROM app.organization_memberships membership
          WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );
CREATE POLICY file_deletions_api_insert ON app.file_deletions FOR INSERT TO app_api
  WITH CHECK (
    CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN split_part(object_key, '/', 2) = 'user' AND split_part(object_key, '/', 3) = (SELECT app.ctx_user_id())::text
      ELSE split_part(object_key, '/', 2) = 'org' AND split_part(object_key, '/', 3) = (SELECT app.ctx_org_id())::text
        AND EXISTS (
          SELECT 1 FROM app.organization_memberships membership
          WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );
CREATE POLICY file_deletions_api_delete ON app.file_deletions FOR DELETE TO app_api
  USING (
    CASE WHEN (SELECT app.ctx_org_id()) IS NULL
      THEN split_part(object_key, '/', 2) = 'user' AND split_part(object_key, '/', 3) = (SELECT app.ctx_user_id())::text
      ELSE split_part(object_key, '/', 2) = 'org' AND split_part(object_key, '/', 3) = (SELECT app.ctx_org_id())::text
        AND EXISTS (
          SELECT 1 FROM app.organization_memberships membership
          WHERE membership.org_id = (SELECT app.ctx_org_id()) AND membership.user_id = (SELECT app.ctx_user_id()))
    END
  );

-- ---------------------------------------------------------------------------
-- System work (app_worker): extraction, the sweep, and reads for other modules
-- ---------------------------------------------------------------------------

GRANT SELECT, DELETE ON app.files TO app_worker;
GRANT UPDATE (status, code, detected_type, characters, sha256, processing_at, processed_at) ON app.files TO app_worker;
CREATE POLICY files_worker_select ON app.files FOR SELECT TO app_worker USING (true);
CREATE POLICY files_worker_update ON app.files FOR UPDATE TO app_worker USING (true) WITH CHECK (true);
CREATE POLICY files_worker_delete ON app.files FOR DELETE TO app_worker USING (true);

GRANT SELECT, INSERT, DELETE ON app.file_parts TO app_worker;
CREATE POLICY file_parts_worker_select ON app.file_parts FOR SELECT TO app_worker USING (true);
CREATE POLICY file_parts_worker_insert ON app.file_parts FOR INSERT TO app_worker WITH CHECK (true);
CREATE POLICY file_parts_worker_delete ON app.file_parts FOR DELETE TO app_worker USING (true);

GRANT SELECT, DELETE ON app.file_deletions TO app_worker;
GRANT UPDATE (not_before) ON app.file_deletions TO app_worker;
CREATE POLICY file_deletions_worker_select ON app.file_deletions FOR SELECT TO app_worker USING (true);
CREATE POLICY file_deletions_worker_update ON app.file_deletions FOR UPDATE TO app_worker
  USING (true) WITH CHECK (true);
CREATE POLICY file_deletions_worker_delete ON app.file_deletions FOR DELETE TO app_worker USING (true);

-- The events requests record (FileService.complete and .delete).
CREATE POLICY files_outbox_api_insert ON app.outbox FOR INSERT TO app_api
  WITH CHECK (
    (SELECT app.ctx_user_id()) IS NOT NULL AND status = 'pending' AND attempts = 0
    AND event_type IN ('files.file_deleted', 'files.uploaded')
  );
