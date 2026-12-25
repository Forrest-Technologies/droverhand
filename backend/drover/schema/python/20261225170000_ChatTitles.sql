-- Claim the single title attempt before leaving the transaction for the model call.
ALTER TABLE threads ADD COLUMN IF NOT EXISTS title_attempted boolean NOT NULL DEFAULT false;
GRANT UPDATE (title_attempted) ON threads TO drover_app;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261225170000_ChatTitles')
    ON CONFLICT (migration_id) DO NOTHING;
