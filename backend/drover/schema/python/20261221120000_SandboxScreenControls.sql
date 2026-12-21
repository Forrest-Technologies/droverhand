-- Exclusive live-screen control: one holder per sandbox, leased so a disconnect or a
-- crashed API process frees the screen without waiting for a person. The worker reads
-- this row before a bot uses the sandbox. Watching writes nothing here.

CREATE TABLE IF NOT EXISTS sandbox_screen_controls (
    space_id uuid NOT NULL,
    sandbox_id uuid NOT NULL,
    user_id uuid NOT NULL,
    session_id uuid NOT NULL,
    taken_at timestamp with time zone NOT NULL DEFAULT (now()),
    expires_at timestamp with time zone NOT NULL,
    CONSTRAINT pk_sandbox_screen_controls PRIMARY KEY (space_id, sandbox_id),
    CONSTRAINT fk_sandbox_screen_controls_sandboxes_space_id_sandbox_id FOREIGN KEY (space_id, sandbox_id) REFERENCES sandboxes (space_id, id) ON DELETE CASCADE
);

ALTER TABLE sandbox_screen_controls ENABLE ROW LEVEL SECURITY;

ALTER TABLE sandbox_screen_controls FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS space_isolation ON sandbox_screen_controls;

CREATE POLICY space_isolation ON sandbox_screen_controls FOR ALL
  USING (space_id = sys.current_space())
  WITH CHECK (space_id = sys.current_space());

GRANT SELECT, INSERT, UPDATE, DELETE ON sandbox_screen_controls TO drover_app;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261221120000_SandboxScreenControls')
    ON CONFLICT (migration_id) DO NOTHING;
