-- The calendars and mailboxes the checks look at item by item for a person (#2094), one row for each
-- kind. A row begins with the first read. stopped_at is the person's word that a kind is not looked
-- at, and stays when the connection or the lead changes. seen holds, for each tool, what the last
-- read left to compare with: ids, versions, times and short titles, never a text.
-- Every statement can run again.

CREATE TABLE IF NOT EXISTS watched_sources (
    space_id uuid NOT NULL,
    audience_user_id uuid NOT NULL,
    kind character varying(16) NOT NULL,
    seen jsonb NOT NULL DEFAULT ('{}'::jsonb),
    stopped_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL DEFAULT (now()),
    CONSTRAINT pk_watched_sources PRIMARY KEY (space_id, audience_user_id, kind),
    CONSTRAINT ck_watched_sources_kind CHECK (kind IN ('calendar', 'mail'))
);

ALTER TABLE watched_sources ENABLE ROW LEVEL SECURITY;

ALTER TABLE watched_sources FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS space_isolation ON watched_sources;

CREATE POLICY space_isolation ON watched_sources FOR ALL
    USING (space_id = sys.current_space())
    WITH CHECK (space_id = sys.current_space());

DROP POLICY IF EXISTS audience ON watched_sources;

CREATE POLICY audience ON watched_sources AS RESTRICTIVE FOR ALL
    USING (audience_user_id IN (sys.everyone(), sys.current_user_id()))
    WITH CHECK (audience_user_id IN (sys.everyone(), sys.current_user_id()));

DROP POLICY IF EXISTS one_person ON watched_sources;

CREATE POLICY one_person ON watched_sources AS RESTRICTIVE FOR ALL
    USING (audience_user_id = sys.current_user_id())
    WITH CHECK (audience_user_id = sys.current_user_id());

GRANT SELECT, INSERT, UPDATE, DELETE ON watched_sources TO drover_app;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261225190000_WatchedSources')
    ON CONFLICT (migration_id) DO NOTHING;
