ALTER TABLE expo_push_registrations
    ADD COLUMN IF NOT EXISTS preview_session uuid,
    ADD COLUMN IF NOT EXISTS preview_digest bytea;

INSERT INTO sys.python_migrations (migration_id)
VALUES ('20261223120000_NotificationPreviews')
ON CONFLICT (migration_id) DO NOTHING;
