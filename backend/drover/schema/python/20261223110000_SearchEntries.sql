-- The words of every message a person can search, one row a message, with a full-text index.
-- Row-level security keeps PostgreSQL from using such an index on messages itself, so
-- sys.search_entry_ids reads this table and the caller reads the messages back under the
-- policies. Whether a message is placed, shelved or in an archived conversation is not copied
-- here: it is read by a join, so it cannot go stale. Every statement can run again.

CREATE TABLE IF NOT EXISTS search_entries (
    space_id uuid NOT NULL,
    id uuid NOT NULL,
    audience_user_id uuid NOT NULL,
    thread_id uuid NOT NULL,
    kind character varying(16) NOT NULL,
    message_id uuid,
    file_id uuid,
    created_at timestamp with time zone NOT NULL,
    document tsvector NOT NULL,
    CONSTRAINT pk_search_entries PRIMARY KEY (space_id, id),
    CONSTRAINT ck_search_entries_kind CHECK (
        (kind = 'message' AND message_id IS NOT NULL AND message_id = id AND file_id IS NULL)
        OR (kind = 'file' AND file_id IS NOT NULL AND file_id = id AND message_id IS NULL)),
    CONSTRAINT fk_search_entries_threads_space_id_thread_id_audience_user_id FOREIGN KEY (space_id, thread_id, audience_user_id) REFERENCES threads (space_id, id, audience_user_id) ON UPDATE CASCADE ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_search_entries_document_gin ON search_entries USING gin (document) WITH (fastupdate = off);

CREATE INDEX IF NOT EXISTS ix_search_entries_space_id_created_at_id ON search_entries (space_id, created_at DESC, id DESC);

CREATE INDEX IF NOT EXISTS ix_search_entries_space_id_thread_id_audience_user_id ON search_entries (space_id, thread_id, audience_user_id);

ALTER TABLE search_entries ENABLE ROW LEVEL SECURITY;

ALTER TABLE search_entries FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS space_isolation ON search_entries;

CREATE POLICY space_isolation ON search_entries FOR ALL
  USING (space_id = sys.current_space())
  WITH CHECK (space_id = sys.current_space());

DROP POLICY IF EXISTS audience ON search_entries;

CREATE POLICY audience ON search_entries AS RESTRICTIVE FOR ALL
  USING (audience_user_id IN (sys.everyone(), sys.current_user_id()))
  WITH CHECK (audience_user_id IN (sys.everyone(), sys.current_user_id()));

GRANT SELECT, INSERT, UPDATE, DELETE ON search_entries TO drover_app;

-- What a search reads of a message: its text and the names it mentions, as a person sees them.
-- NULL when there is nothing to find. Nearly every message is one text part.
CREATE OR REPLACE FUNCTION public.message_search_text(parts jsonb)
RETURNS text
LANGUAGE plpgsql
IMMUTABLE PARALLEL SAFE
AS $function$
DECLARE
  said text;
BEGIN
  IF jsonb_typeof(parts) IS DISTINCT FROM 'array' THEN
    RETURN NULL;
  END IF;
  IF jsonb_array_length(parts) = 1 AND parts->0->>'type' = 'text' THEN
    said := parts->0->>'text';
  ELSE
    SELECT string_agg(
             CASE part->>'type'
               WHEN 'text' THEN part->>'text'
               WHEN 'bot_mention' THEN '@' || (part->>'bot_name')
               WHEN 'skill_reference' THEN '@' || (part->>'name')
             END, E'\n' ORDER BY place)
      INTO said
      FROM jsonb_array_elements(parts) WITH ORDINALITY AS item(part, place);
  END IF;
  RETURN nullif(btrim(said, E' \t\r\n'), '');
END;
$function$;

-- English finds other forms of a word; simple finds the words English leaves out, and prefixes.
-- PostgreSQL refuses a document over 1 MiB. Text this short cannot reach that; longer text that
-- does is cut in half until it fits, because a message must never fail to send over its index.
CREATE OR REPLACE FUNCTION public.message_search_document(said text)
RETURNS tsvector
LANGUAGE plpgsql
IMMUTABLE
AS $function$
DECLARE
  kept text := said;
BEGIN
  IF octet_length(said) <= 50000 THEN
    RETURN to_tsvector('pg_catalog.english', said) || to_tsvector('pg_catalog.simple', said);
  END IF;
  LOOP
    BEGIN
      RETURN to_tsvector('pg_catalog.english', kept) || to_tsvector('pg_catalog.simple', kept);
    EXCEPTION WHEN program_limit_exceeded THEN
      kept := left(kept, length(kept) / 2);
    END;
  END LOOP;
END;
$function$;

-- Runs as the writer, under its policies. Text that did not change costs one comparison.
CREATE OR REPLACE FUNCTION public.sync_message_search_entry()
RETURNS trigger
LANGUAGE plpgsql
SECURITY INVOKER
AS $function$
DECLARE
  said text;
BEGIN
  IF TG_OP <> 'DELETE' THEN
    said := public.message_search_text(NEW.parts);
    IF TG_OP = 'UPDATE' AND said IS NOT DISTINCT FROM public.message_search_text(OLD.parts) THEN
      RETURN NULL;
    END IF;
  END IF;
  IF said IS NOT NULL THEN
    INSERT INTO public.search_entries
      (space_id, id, audience_user_id, thread_id, kind, message_id, created_at, document)
    VALUES
      (NEW.space_id, NEW.id, NEW.audience_user_id, NEW.thread_id, 'message', NEW.id,
       NEW.created_at, public.message_search_document(said))
    ON CONFLICT (space_id, id) DO UPDATE SET document = excluded.document;
  ELSIF TG_OP <> 'INSERT' THEN
    DELETE FROM public.search_entries WHERE space_id = OLD.space_id AND id = OLD.id;
  END IF;
  RETURN NULL;
END;
$function$;

REVOKE ALL ON FUNCTION public.message_search_text(jsonb) FROM PUBLIC;

REVOKE ALL ON FUNCTION public.message_search_document(text) FROM PUBLIC;

REVOKE ALL ON FUNCTION public.sync_message_search_entry() FROM PUBLIC;

GRANT EXECUTE ON FUNCTION public.message_search_text(jsonb), public.message_search_document(text) TO drover_app;

DROP TRIGGER IF EXISTS trg_messages_search_entry_insert ON public.messages;

CREATE TRIGGER trg_messages_search_entry_insert
  AFTER INSERT ON public.messages
  FOR EACH ROW
  WHEN (NEW.role IN ('user', 'assistant'))
  EXECUTE FUNCTION public.sync_message_search_entry();

DROP TRIGGER IF EXISTS trg_messages_search_entry_update ON public.messages;

CREATE TRIGGER trg_messages_search_entry_update
  AFTER UPDATE OF parts ON public.messages
  FOR EACH ROW
  WHEN (NEW.role IN ('user', 'assistant') AND OLD.parts IS DISTINCT FROM NEW.parts)
  EXECUTE FUNCTION public.sync_message_search_entry();

DROP TRIGGER IF EXISTS trg_messages_search_entry_delete ON public.messages;

CREATE TRIGGER trg_messages_search_entry_delete
  AFTER DELETE ON public.messages
  FOR EACH ROW
  WHEN (OLD.role IN ('user', 'assistant'))
  EXECUTE FUNCTION public.sync_message_search_entry();

-- NULL until the messages written before the trigger are indexed. A new space has none, so it
-- starts complete, and the index holds only the spaces still waiting.
ALTER TABLE spaces ADD COLUMN IF NOT EXISTS search_backfilled_at timestamp with time zone;

ALTER TABLE spaces ALTER COLUMN search_backfilled_at SET DEFAULT now();

CREATE INDEX IF NOT EXISTS ix_spaces_search_backfill_due ON spaces (id) WHERE search_backfilled_at IS NULL;

GRANT SELECT (search_backfilled_at) ON spaces TO drover_system;

GRANT SELECT (audience_user_id) ON threads TO drover_system;

GRANT CREATE ON SCHEMA sys TO drover_system;

-- The policies hide a private conversation from everyone but its person, so indexing a space
-- needs one pass for each person who has one. A null person sees the shared conversations only.
CREATE OR REPLACE FUNCTION sys.search_backfill_due(after_space uuid, max_spaces integer)
RETURNS TABLE (space_id uuid, user_id uuid)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $function$
#variable_conflict use_column
BEGIN
  RETURN QUERY
  WITH due AS (
    SELECT s.id
    FROM public.spaces s
    WHERE s.search_backfilled_at IS NULL
      AND (after_space IS NULL OR s.id > after_space)
    ORDER BY s.id
    LIMIT greatest(0, least(max_spaces, 50))),
  found AS (
    SELECT due.id AS found_space, person.audience_user_id AS found_user
    FROM due
    LEFT JOIN LATERAL (
      SELECT DISTINCT t.audience_user_id
      FROM public.threads t
      WHERE t.space_id = due.id AND t.audience_user_id <> sys.everyone()) AS person ON true),
  logged AS (
    INSERT INTO sys.audit (function_name, caller, row_count)
    SELECT 'search_backfill_due', session_user, count(*)::integer FROM found HAVING count(*) > 0)
  SELECT found_space, found_user FROM found ORDER BY found_space, found_user;
END;
$function$;

ALTER FUNCTION sys.search_backfill_due(uuid, integer) OWNER TO drover_system;

REVOKE CREATE ON SCHEMA sys FROM drover_system;

REVOKE ALL ON FUNCTION sys.search_backfill_due(uuid, integer) FROM PUBLIC;

GRANT EXECUTE ON FUNCTION sys.search_backfill_due(uuid, integer) TO drover_app;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261223110000_SearchEntries')
    ON CONFLICT (migration_id) DO NOTHING;
