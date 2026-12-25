-- What is open for a person is one row for each matter, shared by their own bots (#2092). The plan's
-- "upcoming" and "loops" entries become rows with their id, due time, source and taint; goals and
-- ideas stay in person_plans. awareness_events holds what happened, and awareness_log what was
-- decided about it. A person can keep one bot's conversations out of all of it.
-- The migration stops if an entry would be lost. Every statement can run again.

CREATE TABLE IF NOT EXISTS awareness_items (
    id uuid NOT NULL,
    space_id uuid NOT NULL,
    audience_user_id uuid NOT NULL,
    kind character varying(16) NOT NULL,
    title text NOT NULL,
    owed_by character varying(200),
    due_at timestamp with time zone,
    next_check_at timestamp with time zone,
    check_reason character varying(300),
    evidence jsonb NOT NULL DEFAULT ('[]'::jsonb),
    related_item_ids uuid[] NOT NULL DEFAULT '{}',
    state character varying(16) NOT NULL DEFAULT 'open',
    noticed_by_bot_id uuid,
    tainted boolean NOT NULL DEFAULT false,
    created_at timestamp with time zone NOT NULL DEFAULT (now()),
    updated_at timestamp with time zone NOT NULL DEFAULT (now()),
    CONSTRAINT pk_awareness_items PRIMARY KEY (space_id, id),
    CONSTRAINT ak_awareness_items_space_id_id_audience_user_id UNIQUE (space_id, id, audience_user_id),
    CONSTRAINT ck_awareness_items_kind CHECK (kind IN ('promise', 'expectation', 'observation', 'watch')),
    CONSTRAINT ck_awareness_items_state CHECK (state IN ('open', 'waiting', 'done', 'dismissed')),
    CONSTRAINT ck_awareness_items_evidence CHECK (jsonb_typeof(evidence) = 'array'),
    CONSTRAINT fk_awareness_items_bots_space_id_noticed_by_bot_id FOREIGN KEY (space_id, noticed_by_bot_id) REFERENCES bots (space_id, id) ON DELETE SET NULL (noticed_by_bot_id)
);

CREATE INDEX IF NOT EXISTS ix_awareness_items_open ON awareness_items (space_id, audience_user_id, updated_at) WHERE state IN ('open', 'waiting');

CREATE INDEX IF NOT EXISTS ix_awareness_items_space_id_noticed_by_bot_id ON awareness_items (space_id, noticed_by_bot_id);

CREATE TABLE IF NOT EXISTS awareness_events (
    id uuid NOT NULL,
    space_id uuid NOT NULL,
    audience_user_id uuid NOT NULL,
    source character varying(200) NOT NULL,
    kind character varying(64) NOT NULL,
    reference character varying(500),
    summary character varying(300) NOT NULL DEFAULT '',
    dedupe_key character varying(200) NOT NULL,
    bot_id uuid,
    occurred_at timestamp with time zone NOT NULL,
    tainted boolean NOT NULL DEFAULT true,
    handled_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL DEFAULT (now()),
    CONSTRAINT pk_awareness_events PRIMARY KEY (space_id, id),
    CONSTRAINT fk_awareness_events_bots_space_id_bot_id FOREIGN KEY (space_id, bot_id) REFERENCES bots (space_id, id) ON DELETE SET NULL (bot_id)
);

-- The second report of one thing, however close behind the first, is refused here.
CREATE UNIQUE INDEX IF NOT EXISTS ix_awareness_events_dedupe ON awareness_events (space_id, audience_user_id, source, dedupe_key);

CREATE INDEX IF NOT EXISTS ix_awareness_events_created_at ON awareness_events (space_id, audience_user_id, created_at);

CREATE INDEX IF NOT EXISTS ix_awareness_events_space_id_bot_id ON awareness_events (space_id, bot_id);

CREATE TABLE IF NOT EXISTS awareness_log (
    id uuid NOT NULL,
    space_id uuid NOT NULL,
    audience_user_id uuid NOT NULL,
    item_id uuid,
    bot_id uuid,
    run_id uuid,
    reason character varying(64) NOT NULL,
    created_at timestamp with time zone NOT NULL DEFAULT (now()),
    CONSTRAINT pk_awareness_log PRIMARY KEY (space_id, id),
    CONSTRAINT fk_awareness_log_awareness_items_space_id_item_id_audience FOREIGN KEY (space_id, item_id, audience_user_id) REFERENCES awareness_items (space_id, id, audience_user_id) ON DELETE SET NULL (item_id),
    CONSTRAINT fk_awareness_log_bots_space_id_bot_id FOREIGN KEY (space_id, bot_id) REFERENCES bots (space_id, id) ON DELETE SET NULL (bot_id),
    CONSTRAINT fk_awareness_log_runs_space_id_run_id FOREIGN KEY (space_id, run_id) REFERENCES runs (space_id, id) ON DELETE SET NULL (run_id)
);

CREATE INDEX IF NOT EXISTS ix_awareness_log_created_at ON awareness_log (space_id, audience_user_id, created_at);

CREATE INDEX IF NOT EXISTS ix_awareness_log_space_id_item_id ON awareness_log (space_id, item_id, audience_user_id);

CREATE INDEX IF NOT EXISTS ix_awareness_log_space_id_run_id ON awareness_log (space_id, run_id);

CREATE INDEX IF NOT EXISTS ix_awareness_log_space_id_bot_id ON awareness_log (space_id, bot_id);

DO $guard$
DECLARE
  name text;
BEGIN
  FOREACH name IN ARRAY ARRAY['awareness_items', 'awareness_events', 'awareness_log'] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', name);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', name);
    EXECUTE format('DROP POLICY IF EXISTS space_isolation ON %I', name);
    EXECUTE format('CREATE POLICY space_isolation ON %I FOR ALL USING (space_id = sys.current_space()) '
      'WITH CHECK (space_id = sys.current_space())', name);
    EXECUTE format('DROP POLICY IF EXISTS audience ON %I', name);
    EXECUTE format('CREATE POLICY audience ON %I AS RESTRICTIVE FOR ALL '
      'USING (audience_user_id IN (sys.everyone(), sys.current_user_id())) '
      'WITH CHECK (audience_user_id IN (sys.everyone(), sys.current_user_id()))', name);
    EXECUTE format('DROP POLICY IF EXISTS one_person ON %I', name);
    EXECUTE format('CREATE POLICY one_person ON %I AS RESTRICTIVE FOR ALL '
      'USING (audience_user_id = sys.current_user_id()) '
      'WITH CHECK (audience_user_id = sys.current_user_id())', name);
    EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO drover_app', name);
  END LOOP;
END;
$guard$;

-- The bots whose conversations this person keeps to themselves.
ALTER TABLE person_initiative ADD COLUMN IF NOT EXISTS private_bot_ids uuid[] NOT NULL DEFAULT '{}';

ALTER TABLE person_plans ALTER COLUMN content SET DEFAULT '{"goals":[],"ideas":[]}'::jsonb;

DO $carry$
DECLARE
  entries bigint;
  carried bigint;
BEGIN
  -- The owner reads and writes every space here, and only here.
  ALTER TABLE person_plans NO FORCE ROW LEVEL SECURITY;
  ALTER TABLE awareness_items NO FORCE ROW LEVEL SECURITY;
  ALTER TABLE bots NO FORCE ROW LEVEL SECURITY;

  SELECT count(*) INTO entries FROM person_plans p
    CROSS JOIN LATERAL jsonb_each(p.content) list
    CROSS JOIN LATERAL jsonb_array_elements(list.value)
   WHERE list.key IN ('upcoming', 'loops');

  -- An entry keeps its id unless that is missing or taken. A time that cannot be read is left out,
  -- and the text is kept whatever else is wrong.
  WITH found AS (
    SELECT p.space_id, p.audience_user_id, p.updated_at AS plan_at, list.key AS name, e.value AS entry,
           CASE WHEN pg_input_is_valid(e.value ->> 'id', 'uuid') THEN (e.value ->> 'id')::uuid END AS id,
           CASE WHEN pg_input_is_valid(e.value ->> 'due', 'timestamptz') THEN (e.value ->> 'due')::timestamptz END AS due,
           CASE WHEN pg_input_is_valid(e.value ->> 'updated_at', 'timestamptz') THEN (e.value ->> 'updated_at')::timestamptz END AS changed,
           CASE WHEN pg_input_is_valid(e.value ->> 'bot_id', 'uuid') THEN (e.value ->> 'bot_id')::uuid END AS bot_id
    FROM person_plans p
    CROSS JOIN LATERAL jsonb_each(p.content) list
    CROSS JOIN LATERAL jsonb_array_elements(list.value) WITH ORDINALITY e
    WHERE list.key IN ('upcoming', 'loops')),
  placed AS (
    SELECT f.*, row_number() OVER (PARTITION BY f.space_id, f.id ORDER BY f.changed) AS copy FROM found f),
  moved AS (
    INSERT INTO awareness_items (id, space_id, audience_user_id, kind, title, due_at, evidence,
        noticed_by_bot_id, tainted, created_at, updated_at)
    SELECT CASE WHEN f.copy = 1 AND f.id IS NOT NULL THEN f.id ELSE gen_random_uuid() END,
           f.space_id, f.audience_user_id,
           CASE f.name WHEN 'loops' THEN 'promise' ELSE 'observation' END,
           coalesce(f.entry ->> 'text', f.entry #>> '{}', ''), f.due,
           jsonb_build_array(jsonb_build_object('source', coalesce(f.entry ->> 'source', 'person'),
                                                'ref', f.entry ->> 'source_ref')),
           (SELECT b.id FROM bots b WHERE b.space_id = f.space_id AND b.id = f.bot_id),
           coalesce(f.entry -> 'tainted' = 'true'::jsonb, false),
           coalesce(f.changed, f.plan_at), coalesce(f.changed, f.plan_at)
    FROM placed f
    RETURNING 1)
  SELECT count(*) INTO carried FROM moved;
  IF entries <> carried THEN
    RAISE EXCEPTION 'The plan entries were not all carried over: % before, % after', entries, carried;
  END IF;

  UPDATE person_plans SET content = content - 'upcoming' - 'loops' WHERE content ?| ARRAY['upcoming', 'loops'];

  ALTER TABLE person_plans FORCE ROW LEVEL SECURITY;
  ALTER TABLE awareness_items FORCE ROW LEVEL SECURITY;
  ALTER TABLE bots FORCE ROW LEVEL SECURITY;
END;
$carry$;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261225170000_Awareness')
    ON CONFLICT (migration_id) DO NOTHING;
