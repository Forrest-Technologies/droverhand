-- What filled the model's context on a run's last model call (#1312): the input tokens the provider
-- reported, shared out over the parts of the request, and the context size of the model. Written
-- as the run ends. A run that ended before this, or whose model reports no usage, has none.
ALTER TABLE runs ADD COLUMN IF NOT EXISTS context_use jsonb;

-- A person asked for this conversation to be shortened, so a bot that does not shorten by itself
-- starts from the summary here too. Cleared with the summary.
ALTER TABLE threads ADD COLUMN IF NOT EXISTS starts_from_summary boolean NOT NULL DEFAULT false;

GRANT UPDATE (starts_from_summary) ON threads TO drover_app;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261223146000_RunContext')
    ON CONFLICT (migration_id) DO NOTHING;
