-- That the memory service did not answer a space's last call (#1054). The worker makes the calls
-- and another process answers the bot editor, so it is stored. No row means the service works, and
-- a row counts for an hour after failed_at. It is written when the service stops or starts
-- answering, and every few minutes while it does not, never on every call. Every statement can run
-- again.

CREATE TABLE IF NOT EXISTS memory_service_status (
    space_id uuid NOT NULL,
    failed_at timestamp with time zone NOT NULL,
    CONSTRAINT pk_memory_service_status PRIMARY KEY (space_id)
);

ALTER TABLE memory_service_status ENABLE ROW LEVEL SECURITY;

ALTER TABLE memory_service_status FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS space_isolation ON memory_service_status;

CREATE POLICY space_isolation ON memory_service_status FOR ALL
  USING (space_id = sys.current_space())
  WITH CHECK (space_id = sys.current_space());

GRANT SELECT, INSERT, UPDATE, DELETE ON memory_service_status TO drover_app;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261223145000_MemoryServiceStatus')
    ON CONFLICT (migration_id) DO NOTHING;
