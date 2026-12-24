-- Notes a person writes once for every bot of theirs in a space (#498): a memories row that names
-- no bot. Only a person writes one, so nothing a bot read can reach every bot through it. Its
-- audience is that person, and the row is isolated as every other note is. The key to bots still
-- carries the space: a row without a bot has nothing to point at.

ALTER TABLE memories ALTER COLUMN bot_id DROP NOT NULL;

ALTER TABLE memories DROP CONSTRAINT IF EXISTS ck_memories_shared_written_by_person;

ALTER TABLE memories ADD CONSTRAINT ck_memories_shared_written_by_person
    CHECK (bot_id IS NOT NULL OR written_by_user_id IS NOT NULL);

CREATE INDEX IF NOT EXISTS ix_memories_space_id_audience_user_id_shared
    ON memories (space_id, audience_user_id) WHERE bot_id IS NULL;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261223140000_SharedMemories')
    ON CONFLICT (migration_id) DO NOTHING;
