ALTER TABLE connectors
    ADD COLUMN IF NOT EXISTS refresh_previous_stamp uuid,
    ADD COLUMN IF NOT EXISTS refresh_confirmed boolean NOT NULL DEFAULT true;

INSERT INTO sys.python_migrations (migration_id)
VALUES ('20261220103000_ConnectorRefreshRotation')
ON CONFLICT (migration_id) DO NOTHING;
