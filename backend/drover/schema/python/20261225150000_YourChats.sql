ALTER TABLE bots ADD COLUMN IF NOT EXISTS is_chat_host boolean NOT NULL DEFAULT false;
CREATE UNIQUE INDEX IF NOT EXISTS one_chat_host ON bots(space_id) WHERE is_chat_host;

-- The HTTP boundary can refuse the reserved id before parsing a bot request.
ALTER TABLE bots DROP CONSTRAINT IF EXISTS ck_chat_host;
ALTER TABLE bots ADD CONSTRAINT ck_chat_host CHECK (
    is_chat_host = (id = space_id)
    AND parent_bot_id IS DISTINCT FROM space_id
    AND (NOT is_chat_host OR (parent_bot_id IS NULL AND NOT accepts_bot_requests
         AND NOT initiative_allowed AND NOT suggest_rules AND sandbox_policy='none'
         AND voice IS NULL AND status='active'))
);

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261225150000_YourChats')
    ON CONFLICT (migration_id) DO NOTHING;
