-- The key belongs to the space. Personal windows have the credential's audience policy.
ALTER TABLE model_connections ADD COLUMN IF NOT EXISTS quota_windows jsonb;
ALTER TABLE model_connection_credentials ADD COLUMN IF NOT EXISTS quota_windows jsonb;
-- Renewal keeps the same login. Signing in again must invalidate late responses.
ALTER TABLE model_connection_credentials ADD COLUMN IF NOT EXISTS quota_generation uuid NOT NULL DEFAULT gen_random_uuid();

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261231200000_ProviderLimits')
    ON CONFLICT (migration_id) DO NOTHING;
