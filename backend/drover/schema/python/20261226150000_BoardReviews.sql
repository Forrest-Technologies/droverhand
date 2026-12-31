SET LOCAL lock_timeout = '750ms';
ALTER TABLE runs ADD COLUMN IF NOT EXISTS board_review boolean NOT NULL DEFAULT false;
ALTER TABLE board_sources ADD COLUMN IF NOT EXISTS review_member uuid;
ALTER TABLE board_sources ADD COLUMN IF NOT EXISTS review_bot uuid;
ALTER TABLE board_sources DROP CONSTRAINT IF EXISTS board_review_member;
ALTER TABLE board_sources ADD CONSTRAINT board_review_member FOREIGN KEY(space_id,review_member)
    REFERENCES memberships(space_id,id) ON DELETE SET NULL (review_member);
ALTER TABLE board_sources DROP CONSTRAINT IF EXISTS board_review_bot;
ALTER TABLE board_sources ADD CONSTRAINT board_review_bot FOREIGN KEY(space_id,review_bot)
    REFERENCES bots(space_id,id) ON DELETE SET NULL (review_bot);
ALTER TABLE board_events ADD COLUMN IF NOT EXISTS review_number integer;
CREATE UNIQUE INDEX IF NOT EXISTS board_review_once ON board_events(space_id,source_id,object_key)
    WHERE review_number IS NOT NULL;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261226150000_BoardReviews')
    ON CONFLICT (migration_id) DO NOTHING;
