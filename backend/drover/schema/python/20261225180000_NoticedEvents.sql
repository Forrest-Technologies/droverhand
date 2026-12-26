-- The change check looks at what happened, one row for each thing, in place of one hash over all of it
-- (#2093). An event says which planning pass was given it. person_initiative keeps how far the checks
-- have looked and what each marked feed answered last. Every statement can run again.

ALTER TABLE awareness_events ADD COLUMN IF NOT EXISTS run_id uuid;

ALTER TABLE awareness_events DROP CONSTRAINT IF EXISTS fk_awareness_events_runs_space_id_run_id;
ALTER TABLE awareness_events ADD CONSTRAINT fk_awareness_events_runs_space_id_run_id
    FOREIGN KEY (space_id, run_id) REFERENCES runs (space_id, id) ON DELETE SET NULL (run_id);

CREATE INDEX IF NOT EXISTS ix_awareness_events_space_id_run_id ON awareness_events (space_id, run_id);

CREATE INDEX IF NOT EXISTS ix_awareness_events_unhandled ON awareness_events (space_id, audience_user_id)
    WHERE handled_at IS NULL;

ALTER TABLE person_initiative ADD COLUMN IF NOT EXISTS events_seen_at timestamp with time zone;
ALTER TABLE person_initiative ADD COLUMN IF NOT EXISTS feeds_seen jsonb NOT NULL DEFAULT ('{}'::jsonb);

DO $carry$
BEGIN
  -- Someone the checks already looked at is looked at from now on. A feed is read once to compare with.
  IF EXISTS (SELECT FROM pg_attribute WHERE attrelid = 'person_initiative'::regclass
             AND attname = 'fingerprint' AND NOT attisdropped) THEN
    ALTER TABLE person_initiative NO FORCE ROW LEVEL SECURITY;
    UPDATE person_initiative SET events_seen_at = now() WHERE fingerprint IS NOT NULL AND events_seen_at IS NULL;
    ALTER TABLE person_initiative FORCE ROW LEVEL SECURITY;
    ALTER TABLE person_initiative DROP COLUMN fingerprint;
  END IF;
END;
$carry$;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261225180000_NoticedEvents')
    ON CONFLICT (migration_id) DO NOTHING;
