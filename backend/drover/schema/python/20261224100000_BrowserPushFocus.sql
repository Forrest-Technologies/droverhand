ALTER TABLE push_subscriptions
    ADD COLUMN IF NOT EXISTS focused_tab uuid,
    ADD COLUMN IF NOT EXISTS focused_until timestamptz;

INSERT INTO sys.python_migrations (migration_id)
VALUES ('20261224100000_BrowserPushFocus')
ON CONFLICT (migration_id) DO NOTHING;
