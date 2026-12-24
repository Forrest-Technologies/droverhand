-- What one person searched for lately in one space, so it can be offered again on any device.
-- The words are that person's alone, so the row is never shared, like message_send_keys.
-- normalized_query is the query in lower case: the same words in another case are one row. The
-- unique index holds its hash, because a long query does not fit in an index entry. Every
-- statement can run again.

CREATE TABLE IF NOT EXISTS recent_searches (
    id uuid NOT NULL,
    space_id uuid NOT NULL,
    audience_user_id uuid NOT NULL,
    query text NOT NULL,
    normalized_query text NOT NULL,
    searched_at timestamp with time zone NOT NULL DEFAULT (now()),
    CONSTRAINT pk_recent_searches PRIMARY KEY (id),
    CONSTRAINT ck_recent_searches_one_person CHECK (audience_user_id <> '00000000-0000-0000-0000-000000000000'::uuid),
    CONSTRAINT ck_recent_searches_query CHECK (char_length(btrim(query)) > 0)
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_recent_searches_space_id_audience_user_id_query ON recent_searches (space_id, audience_user_id, md5(normalized_query));

CREATE INDEX IF NOT EXISTS ix_recent_searches_space_id_audience_user_id_searched_at ON recent_searches (space_id, audience_user_id, searched_at DESC);

ALTER TABLE recent_searches ENABLE ROW LEVEL SECURITY;

ALTER TABLE recent_searches FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS space_isolation ON recent_searches;

CREATE POLICY space_isolation ON recent_searches FOR ALL
  USING (space_id = sys.current_space())
  WITH CHECK (space_id = sys.current_space());

DROP POLICY IF EXISTS audience ON recent_searches;

CREATE POLICY audience ON recent_searches AS RESTRICTIVE FOR ALL
  USING (audience_user_id IN (sys.everyone(), sys.current_user_id()))
  WITH CHECK (audience_user_id IN (sys.everyone(), sys.current_user_id()));

DROP POLICY IF EXISTS one_person ON recent_searches;

CREATE POLICY one_person ON recent_searches AS RESTRICTIVE FOR ALL
  USING (audience_user_id = sys.current_user_id())
  WITH CHECK (audience_user_id = sys.current_user_id());

GRANT SELECT, INSERT, UPDATE, DELETE ON recent_searches TO drover_app;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261223130000_RecentSearches')
    ON CONFLICT (migration_id) DO NOTHING;
