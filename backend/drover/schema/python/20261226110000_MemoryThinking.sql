-- How much the chat model chosen for memory thinks (#2167): the least it accepted when it was
-- chosen. NULL leaves it to the provider, which is also what a choice from before this step says.
-- Every statement can run again.

ALTER TABLE memory_models ADD COLUMN IF NOT EXISTS reasoning_effort character varying(20);

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261226110000_MemoryThinking')
    ON CONFLICT (migration_id) DO NOTHING;
