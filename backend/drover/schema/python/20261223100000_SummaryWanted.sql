-- When a person last opened a conversation's summary (#453). A summary is written only for a
-- conversation that has a reader: the bot, when it shortens by summarization, or a person who
-- opened it lately. Nothing is backfilled: an older summary stays readable, and is kept up again
-- once someone opens it. The application role updates threads column by column, so it needs this one.

ALTER TABLE threads ADD COLUMN IF NOT EXISTS summary_wanted_at timestamp with time zone;

GRANT UPDATE (summary_wanted_at) ON threads TO drover_app;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261223100000_SummaryWanted')
    ON CONFLICT (migration_id) DO NOTHING;
