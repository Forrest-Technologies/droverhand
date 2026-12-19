-- The server's own record of the mouse buttons people hold on sandbox screens, so that neither
-- another session's press nor a deadline's release rests on a marker the sandbox can forge,
-- remove or wedge. A bot's call deletes the rows of the buttons its sandbox reports letting go
-- of, in the update that call already makes, so bots pay no further round trip.
-- It runs in one transaction, and every statement can run again on a database that has it.

CREATE TABLE IF NOT EXISTS sandbox_pointer_holds (
    space_id uuid NOT NULL,
    sandbox_id uuid NOT NULL,
    button character varying(16) NOT NULL,
    user_id uuid NOT NULL,
    session_id uuid NOT NULL,
    pressed_at timestamp with time zone NOT NULL DEFAULT (now()),
    CONSTRAINT pk_sandbox_pointer_holds PRIMARY KEY (space_id, sandbox_id, button),
    CONSTRAINT ck_sandbox_pointer_holds_button CHECK (button IN ('left', 'middle', 'right')),
    CONSTRAINT fk_sandbox_pointer_holds_sandboxes_space_id_sandbox_id FOREIGN KEY (space_id, sandbox_id) REFERENCES sandboxes (space_id, id) ON DELETE CASCADE
);

ALTER TABLE sandbox_pointer_holds ENABLE ROW LEVEL SECURITY;

ALTER TABLE sandbox_pointer_holds FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS space_isolation ON sandbox_pointer_holds;

CREATE POLICY space_isolation ON sandbox_pointer_holds FOR ALL
  USING (space_id = sys.current_space())
  WITH CHECK (space_id = sys.current_space());

GRANT SELECT, INSERT, UPDATE, DELETE ON sandbox_pointer_holds TO drover_app;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261219140000_SandboxPointerHolds')
    ON CONFLICT (migration_id) DO NOTHING;
