SET LOCAL lock_timeout = '750ms';
-- A deployment may provide a repository scoped to one space. A managed installation
-- has no user account or command grants and cannot authorize review runs.
ALTER TABLE board_sources ALTER COLUMN account_id DROP NOT NULL;
ALTER TABLE board_sources DROP CONSTRAINT IF EXISTS board_managed_review;
ALTER TABLE board_sources ADD CONSTRAINT board_managed_review CHECK
    (account_id IS NOT NULL OR (review_member IS NULL AND review_bot IS NULL));
INSERT INTO sys.python_migrations (migration_id) VALUES ('20261226160000_ManagedBoardInstallations')
    ON CONFLICT (migration_id) DO NOTHING;
