-- A planning pass's change check asks when the person's conversations with a bot last changed:
-- the newest positioned, undeleted message of each conversation, shelved versions included
-- (InitiativeRepository.FindNewestMessageAt). With no index by creation time each conversation's
-- messages were read and sorted. 42,000 messages in 41 conversations: 20.8 ms to 0.25 ms (the
-- .NET join and max takes 35.0 ms). Built concurrently, so message writes are never blocked. Each
-- statement runs on its own, outside a transaction, and each can run again: an interrupted build
-- leaves an invalid index, which is dropped and built again; a valid one is kept.
DO $MessagesNewestByThread$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_index i
                WHERE i.indexrelid = to_regclass('public.ix_messages_space_id_thread_id_created_at')
                  AND NOT i.indisvalid) THEN
        DROP INDEX public.ix_messages_space_id_thread_id_created_at;
    END IF;
END $MessagesNewestByThread$;

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_messages_space_id_thread_id_created_at
    ON messages (space_id, thread_id, created_at DESC)
    WHERE position IS NOT NULL AND deleted_at IS NULL;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261219160000_MessagesNewestByThread')
    ON CONFLICT (migration_id) DO NOTHING;
