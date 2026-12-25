-- A kept output is a page: a document or a board a person can reopen, refresh, and ask about.
-- Both tables take the conversation's audience. Every statement can run again.

CREATE TABLE IF NOT EXISTS outputs (
    space_id uuid NOT NULL,
    id uuid NOT NULL,
    audience_user_id uuid NOT NULL,
    thread_id uuid NOT NULL,
    bot_id uuid NOT NULL,
    name character varying(80) NOT NULL,
    title character varying(200) NOT NULL,
    kind character varying(16) NOT NULL,
    kept boolean NOT NULL DEFAULT false,
    current_version integer NOT NULL DEFAULT 1,
    created_at timestamp with time zone NOT NULL DEFAULT now(),
    updated_at timestamp with time zone NOT NULL DEFAULT now(),
    CONSTRAINT pk_outputs PRIMARY KEY (space_id, id),
    CONSTRAINT ak_outputs_space_id_id_audience_user_id UNIQUE (space_id, id, audience_user_id),
    CONSTRAINT ck_outputs_kind CHECK (kind IN ('markdown', 'board')),
    CONSTRAINT ck_outputs_version CHECK (current_version >= 1),
    CONSTRAINT fk_outputs_threads_space_id_thread_id_audience_user_id
      FOREIGN KEY (space_id, thread_id, audience_user_id)
      REFERENCES threads (space_id, id, audience_user_id) ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT fk_outputs_bots_space_id_bot_id
      FOREIGN KEY (space_id, bot_id) REFERENCES bots (space_id, id) ON DELETE RESTRICT
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_outputs_space_thread_name
    ON outputs (space_id, thread_id, lower(name));

CREATE INDEX IF NOT EXISTS ix_outputs_space_kept_updated
    ON outputs (space_id, kept, updated_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS output_versions (
    space_id uuid NOT NULL,
    id uuid NOT NULL,
    audience_user_id uuid NOT NULL,
    output_id uuid NOT NULL,
    version integer NOT NULL,
    body jsonb NOT NULL,
    reads jsonb NOT NULL DEFAULT '[]'::jsonb,
    refresh_note character varying(500),
    created_at timestamp with time zone NOT NULL DEFAULT now(),
    CONSTRAINT pk_output_versions PRIMARY KEY (space_id, id),
    CONSTRAINT ux_output_versions_space_output_version UNIQUE (space_id, output_id, audience_user_id, version),
    CONSTRAINT ck_output_versions_version CHECK (version >= 1),
    CONSTRAINT fk_output_versions_outputs_space_id_output_id_audience_user_id
      FOREIGN KEY (space_id, output_id, audience_user_id)
      REFERENCES outputs (space_id, id, audience_user_id) ON UPDATE CASCADE ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_output_versions_space_output_version
    ON output_versions (space_id, output_id, version DESC);

ALTER TABLE outputs ENABLE ROW LEVEL SECURITY;
ALTER TABLE outputs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS space_isolation ON outputs;
CREATE POLICY space_isolation ON outputs FOR ALL
  USING (space_id = sys.current_space())
  WITH CHECK (space_id = sys.current_space());
DROP POLICY IF EXISTS audience ON outputs;
CREATE POLICY audience ON outputs AS RESTRICTIVE FOR ALL
  USING (audience_user_id IN (sys.everyone(), sys.current_user_id()))
  WITH CHECK (audience_user_id IN (sys.everyone(), sys.current_user_id()));
GRANT SELECT, INSERT, UPDATE, DELETE ON outputs TO drover_app;

ALTER TABLE output_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE output_versions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS space_isolation ON output_versions;
CREATE POLICY space_isolation ON output_versions FOR ALL
  USING (space_id = sys.current_space())
  WITH CHECK (space_id = sys.current_space());
DROP POLICY IF EXISTS audience ON output_versions;
CREATE POLICY audience ON output_versions AS RESTRICTIVE FOR ALL
  USING (audience_user_id IN (sys.everyone(), sys.current_user_id()))
  WITH CHECK (audience_user_id IN (sys.everyone(), sys.current_user_id()));
GRANT SELECT, INSERT, UPDATE, DELETE ON output_versions TO drover_app;

INSERT INTO sys.python_migrations (migration_id)
VALUES ('20261225140000_Pages')
ON CONFLICT (migration_id) DO NOTHING;
