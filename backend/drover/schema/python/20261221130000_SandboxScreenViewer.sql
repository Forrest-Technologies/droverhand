-- One live-screen lease belongs to one viewer socket, not to a login session.
-- Two tabs of the same sign-in therefore cannot share or release each other's control.

ALTER TABLE sandbox_screen_controls
    ADD COLUMN IF NOT EXISTS viewer_id uuid;

UPDATE sandbox_screen_controls
   SET viewer_id = session_id
 WHERE viewer_id IS NULL;

ALTER TABLE sandbox_screen_controls
    ALTER COLUMN viewer_id SET NOT NULL;

INSERT INTO sys.python_migrations (migration_id)
VALUES ('20261221130000_SandboxScreenViewer')
ON CONFLICT (migration_id) DO NOTHING;
