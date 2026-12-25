-- The composite writer FK and ck_chat_host reserve this one bot id in each space.
ALTER TABLE memories DROP CONSTRAINT IF EXISTS ck_memories_shared_written_by_person;
ALTER TABLE memories ADD CONSTRAINT ck_memories_shared_written_by_person CHECK (
    bot_id IS NOT NULL OR written_by_user_id IS NOT NULL OR written_by_bot_id = space_id
);

ALTER TABLE memberships ADD COLUMN IF NOT EXISTS saves_chat_notes_without_asking
    boolean NOT NULL DEFAULT false;
-- A fork copies visible answers without copying the runs that read outside text.
ALTER TABLE threads ADD COLUMN IF NOT EXISTS inherited_chat_taint boolean NOT NULL DEFAULT false;
-- Bind an approval to the displayed revision. Keep the inverse of an applied
-- edit private to its call until it is undone or the conversation is deleted.
ALTER TABLE tool_calls ADD COLUMN IF NOT EXISTS chat_note jsonb;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261225160000_ChatNotes')
    ON CONFLICT (migration_id) DO NOTHING;
