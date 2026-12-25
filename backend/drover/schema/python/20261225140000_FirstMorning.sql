-- A new person gets a useful morning brief without opening settings (#2091). zone_known says that a
-- device or the person gave the time zone, so a saved zone is never replaced. introduced_at is when
-- the lead said, once, what it does. Settings a person saved before now count as both.
-- Every statement can run again.

DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM information_schema.columns WHERE table_schema = 'public'
                 AND table_name = 'person_initiative' AND column_name = 'zone_known') THEN
    ALTER TABLE person_initiative
      ADD COLUMN zone_known boolean NOT NULL DEFAULT false,
      ADD COLUMN introduced_at timestamp with time zone;
    ALTER TABLE person_initiative NO FORCE ROW LEVEL SECURITY;
    -- Only saved settings have a next brief or are off: a first message wrote neither until now.
    UPDATE person_initiative SET zone_known = true, introduced_at = now()
     WHERE next_brief_at IS NOT NULL OR level = 'off' OR last_brief_at IS NOT NULL;
    ALTER TABLE person_initiative FORCE ROW LEVEL SECURITY;
  END IF;
END;
$$;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261225140000_FirstMorning')
    ON CONFLICT (migration_id) DO NOTHING;
