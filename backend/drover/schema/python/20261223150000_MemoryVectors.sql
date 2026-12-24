-- Search past conversations and notes by meaning (#161). memory_indexes has one row for each space
-- whose admin marked a model that makes embeddings. memory_vectors holds one row for each passage
-- of a message or a note: where the passage is, never its words, which are read from the message
-- or the note itself. A row without a model is waiting to be embedded.
-- The vector is real[] and not the vector type of the pgvector extension, so the table exists on a
-- server without the extension, where search is off. The one search query casts it.
-- Every statement can run again.

CREATE TABLE IF NOT EXISTS memory_indexes (
    space_id uuid NOT NULL,
    model_connection_id uuid NOT NULL,
    model character varying(200) NOT NULL,
    due_at timestamp with time zone NOT NULL DEFAULT now(),
    filled_at timestamp with time zone,
    failures integer NOT NULL DEFAULT 0,
    problem character varying(32),
    CONSTRAINT pk_memory_indexes PRIMARY KEY (space_id),
    CONSTRAINT ck_memory_indexes_failures CHECK (failures >= 0),
    CONSTRAINT fk_memory_indexes_model_connections_space_id_model_connection_id FOREIGN KEY (space_id, model_connection_id) REFERENCES model_connections (space_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_memory_indexes_due_at ON memory_indexes (due_at);

ALTER TABLE memory_indexes ENABLE ROW LEVEL SECURITY;

ALTER TABLE memory_indexes FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS space_isolation ON memory_indexes;

CREATE POLICY space_isolation ON memory_indexes FOR ALL
  USING (space_id = sys.current_space())
  WITH CHECK (space_id = sys.current_space());

GRANT SELECT, INSERT, UPDATE, DELETE ON memory_indexes TO drover_app;

-- A note's key with its audience, so its vectors can carry both.
CREATE UNIQUE INDEX IF NOT EXISTS ak_memories_space_id_id_audience_user_id ON memories (space_id, id, audience_user_id);

CREATE TABLE IF NOT EXISTS memory_vectors (
    space_id uuid NOT NULL,
    id uuid NOT NULL,
    audience_user_id uuid NOT NULL,
    bot_id uuid,
    message_id uuid,
    memory_id uuid,
    said_at timestamp with time zone NOT NULL,
    passage integer NOT NULL DEFAULT 0,
    text_start integer NOT NULL DEFAULT 0,
    text_length integer NOT NULL DEFAULT 0,
    model character varying(200),
    dimensions integer,
    embedding real[],
    CONSTRAINT pk_memory_vectors PRIMARY KEY (space_id, id),
    CONSTRAINT ck_memory_vectors_source CHECK (num_nonnulls(message_id, memory_id) = 1),
    CONSTRAINT ck_memory_vectors_bot CHECK (bot_id IS NOT NULL OR message_id IS NULL),
    CONSTRAINT ck_memory_vectors_passage CHECK (passage >= 0 AND text_start >= 0 AND text_length >= 0),
    CONSTRAINT ck_memory_vectors_embedding CHECK (
        CASE WHEN embedding IS NULL THEN dimensions IS NULL
             ELSE model IS NOT NULL AND dimensions = cardinality(embedding) END),
    CONSTRAINT fk_memory_vectors_memory_indexes_space_id FOREIGN KEY (space_id) REFERENCES memory_indexes (space_id) ON DELETE CASCADE,
    CONSTRAINT fk_memory_vectors_bots_space_id_bot_id FOREIGN KEY (space_id, bot_id) REFERENCES bots (space_id, id) ON DELETE CASCADE,
    CONSTRAINT fk_memory_vectors_messages_space_id_message_id_audience_user_id FOREIGN KEY (space_id, message_id, audience_user_id) REFERENCES messages (space_id, id, audience_user_id) ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT fk_memory_vectors_memories_space_id_memory_id_audience_user_id FOREIGN KEY (space_id, memory_id, audience_user_id) REFERENCES memories (space_id, id, audience_user_id) ON UPDATE CASCADE ON DELETE CASCADE
);

-- Numbers this close to random do not compress.
ALTER TABLE memory_vectors ALTER COLUMN embedding SET STORAGE EXTERNAL;

CREATE UNIQUE INDEX IF NOT EXISTS ix_memory_vectors_space_id_message_id_passage ON memory_vectors (space_id, message_id, passage) WHERE message_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS ix_memory_vectors_space_id_memory_id_passage ON memory_vectors (space_id, memory_id, passage) WHERE memory_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_memory_vectors_search ON memory_vectors (space_id, audience_user_id, bot_id) WHERE dimensions IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_memory_vectors_waiting ON memory_vectors (space_id, audience_user_id, said_at) WHERE model IS NULL;

CREATE INDEX IF NOT EXISTS ix_memory_vectors_newest ON memory_vectors (space_id, said_at, message_id) WHERE message_id IS NOT NULL AND passage = 0;

ALTER TABLE memory_vectors ENABLE ROW LEVEL SECURITY;

ALTER TABLE memory_vectors FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS space_isolation ON memory_vectors;

CREATE POLICY space_isolation ON memory_vectors FOR ALL
  USING (space_id = sys.current_space())
  WITH CHECK (space_id = sys.current_space());

DROP POLICY IF EXISTS audience ON memory_vectors;

CREATE POLICY audience ON memory_vectors AS RESTRICTIVE FOR ALL
  USING (audience_user_id IN (sys.everyone(), sys.current_user_id()))
  WITH CHECK (audience_user_id IN (sys.everyone(), sys.current_user_id()));

GRANT SELECT, INSERT, UPDATE, DELETE ON memory_vectors TO drover_app;

-- Runs as the writer, under its policies. In a space without an index it costs one key lookup. The
-- lock makes a writer wait for an index that is being removed, whose row it could not refer to.
-- New words get a new row, so a vector still being made for the old words finds nothing to fill.
CREATE OR REPLACE FUNCTION public.queue_message_vector()
RETURNS trigger
LANGUAGE plpgsql
SECURITY INVOKER
AS $function$
BEGIN
  PERFORM 1 FROM public.memory_indexes WHERE space_id = NEW.space_id FOR KEY SHARE;
  IF NOT FOUND THEN
    RETURN NULL;
  END IF;
  IF TG_OP = 'UPDATE' THEN
    DELETE FROM public.memory_vectors WHERE space_id = NEW.space_id AND message_id = NEW.id;
  END IF;
  IF NEW.deleted_at IS NULL AND NOT NEW.withheld
     AND public.message_search_text(NEW.parts) IS NOT NULL THEN
    INSERT INTO public.memory_vectors (space_id, id, audience_user_id, bot_id, message_id, said_at)
    SELECT NEW.space_id, gen_random_uuid(), NEW.audience_user_id, t.bot_id, NEW.id, NEW.created_at
      FROM public.threads t
     WHERE t.space_id = NEW.space_id AND t.id = NEW.thread_id AND t.origin IN ('chat', 'schedule');
  END IF;
  RETURN NULL;
END;
$function$;

CREATE OR REPLACE FUNCTION public.queue_note_vector()
RETURNS trigger
LANGUAGE plpgsql
SECURITY INVOKER
AS $function$
BEGIN
  PERFORM 1 FROM public.memory_indexes WHERE space_id = NEW.space_id FOR KEY SHARE;
  IF NOT FOUND THEN
    RETURN NULL;
  END IF;
  IF TG_OP = 'UPDATE' THEN
    DELETE FROM public.memory_vectors WHERE space_id = NEW.space_id AND memory_id = NEW.id;
  END IF;
  INSERT INTO public.memory_vectors (space_id, id, audience_user_id, bot_id, memory_id, said_at)
  VALUES (NEW.space_id, gen_random_uuid(), NEW.audience_user_id, NEW.bot_id, NEW.id, NEW.updated_at);
  RETURN NULL;
END;
$function$;

REVOKE ALL ON FUNCTION public.queue_message_vector() FROM PUBLIC;

REVOKE ALL ON FUNCTION public.queue_note_vector() FROM PUBLIC;

DROP TRIGGER IF EXISTS trg_messages_vector_insert ON public.messages;

CREATE TRIGGER trg_messages_vector_insert
  AFTER INSERT ON public.messages
  FOR EACH ROW
  WHEN (NEW.role IN ('user', 'assistant'))
  EXECUTE FUNCTION public.queue_message_vector();

DROP TRIGGER IF EXISTS trg_messages_vector_update ON public.messages;

CREATE TRIGGER trg_messages_vector_update
  AFTER UPDATE OF parts, deleted_at, withheld ON public.messages
  FOR EACH ROW
  WHEN (NEW.role IN ('user', 'assistant')
    AND (OLD.parts, OLD.deleted_at, OLD.withheld) IS DISTINCT FROM (NEW.parts, NEW.deleted_at, NEW.withheld))
  EXECUTE FUNCTION public.queue_message_vector();

DROP TRIGGER IF EXISTS trg_memories_vector_insert ON public.memories;

CREATE TRIGGER trg_memories_vector_insert
  AFTER INSERT ON public.memories
  FOR EACH ROW
  EXECUTE FUNCTION public.queue_note_vector();

DROP TRIGGER IF EXISTS trg_memories_vector_update ON public.memories;

CREATE TRIGGER trg_memories_vector_update
  AFTER UPDATE OF text, bot_id ON public.memories
  FOR EACH ROW
  WHEN ((OLD.text, OLD.bot_id) IS DISTINCT FROM (NEW.text, NEW.bot_id))
  EXECUTE FUNCTION public.queue_note_vector();

GRANT SELECT (space_id, due_at, filled_at) ON memory_indexes TO drover_system;

GRANT UPDATE (due_at) ON memory_indexes TO drover_system;

GRANT SELECT (space_id, audience_user_id, message_id, said_at, passage, model) ON memory_vectors TO drover_system;

GRANT DELETE ON memory_vectors TO drover_system;

GRANT CREATE ON SCHEMA sys TO drover_system;

-- The policies hide a private conversation from everyone but its person, so a space is indexed
-- one member at a time. What everyone sees is indexed as an owner. The rows of a person who left
-- the space wait until they are back.
CREATE OR REPLACE FUNCTION sys.claim_memory_indexing(max_spaces integer)
RETURNS TABLE (space_id uuid, user_id uuid)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $function$
#variable_conflict use_column
BEGIN
  RETURN QUERY
  WITH due AS (
    SELECT i.space_id
    FROM public.memory_indexes i
    WHERE i.due_at <= now()
      AND (i.filled_at IS NULL
        OR EXISTS (
          SELECT 1 FROM public.memory_vectors v
          WHERE v.space_id = i.space_id AND v.audience_user_id = sys.everyone() AND v.model IS NULL)
        OR EXISTS (
          SELECT 1
          FROM public.memberships m
          JOIN public.memory_vectors v ON v.space_id = m.space_id AND v.audience_user_id = m.user_id
          WHERE m.space_id = i.space_id AND v.model IS NULL))
    ORDER BY i.due_at, i.space_id
    LIMIT greatest(0, least(max_spaces, 50))
    FOR NO KEY UPDATE SKIP LOCKED),
  claimed AS (
    UPDATE public.memory_indexes i SET due_at = now() + interval '10 minutes'
    FROM due WHERE i.space_id = due.space_id
    RETURNING i.space_id, i.filled_at IS NULL AS filling),
  found AS (
    SELECT c.space_id AS found_space, m.user_id AS found_user
    FROM claimed c
    JOIN public.memberships m ON m.space_id = c.space_id
    WHERE c.filling
       OR EXISTS (
         SELECT 1 FROM public.memory_vectors v
         WHERE v.space_id = c.space_id AND v.model IS NULL
           AND (v.audience_user_id = m.user_id
             OR (m.role = 'owner' AND v.audience_user_id = sys.everyone())))),
  logged AS (
    INSERT INTO sys.audit (function_name, caller, row_count)
    SELECT 'claim_memory_indexing', session_user, count(*)::integer FROM found HAVING count(*) > 0)
  SELECT found_space, found_user FROM found ORDER BY found_space, found_user;
END;
$function$;

-- The newest messages of the whole space are kept, whoever they belong to.
CREATE OR REPLACE FUNCTION sys.trim_memory_vectors(keep_messages integer)
RETURNS integer
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE
  v_space_id uuid := sys.current_space();
  v_removed integer;
BEGIN
  IF v_space_id IS NULL THEN
    RETURN 0;
  END IF;
  WITH old AS (
    SELECT o.message_id
    FROM public.memory_vectors o
    WHERE o.space_id = v_space_id AND o.message_id IS NOT NULL AND o.passage = 0
    ORDER BY o.said_at DESC, o.message_id DESC
    OFFSET greatest(keep_messages, 0))
  DELETE FROM public.memory_vectors v USING old
  WHERE v.space_id = v_space_id AND v.message_id = old.message_id;
  GET DIAGNOSTICS v_removed = ROW_COUNT;
  IF v_removed > 0 THEN
    INSERT INTO sys.audit (function_name, caller, row_count)
    VALUES ('trim_memory_vectors', session_user, v_removed);
  END IF;
  RETURN v_removed;
END;
$function$;

CREATE OR REPLACE FUNCTION sys.memory_vectors_waiting()
RETURNS integer
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $function$
  SELECT count(*)::integer
  FROM public.memory_vectors v
  WHERE v.space_id = sys.current_space() AND v.model IS NULL
    AND (v.audience_user_id = sys.everyone() OR EXISTS (
      SELECT 1 FROM public.memberships m
      WHERE m.space_id = v.space_id AND m.user_id = v.audience_user_id));
$function$;

ALTER FUNCTION sys.claim_memory_indexing(integer) OWNER TO drover_system;

ALTER FUNCTION sys.trim_memory_vectors(integer) OWNER TO drover_system;

ALTER FUNCTION sys.memory_vectors_waiting() OWNER TO drover_system;

REVOKE CREATE ON SCHEMA sys FROM drover_system;

REVOKE ALL ON FUNCTION sys.claim_memory_indexing(integer) FROM PUBLIC;

REVOKE ALL ON FUNCTION sys.trim_memory_vectors(integer) FROM PUBLIC;

REVOKE ALL ON FUNCTION sys.memory_vectors_waiting() FROM PUBLIC;

GRANT EXECUTE ON FUNCTION sys.claim_memory_indexing(integer) TO drover_app;

GRANT EXECUTE ON FUNCTION sys.trim_memory_vectors(integer) TO drover_app;

GRANT EXECUTE ON FUNCTION sys.memory_vectors_waiting() TO drover_app;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261223150000_MemoryVectors')
    ON CONFLICT (migration_id) DO NOTHING;
