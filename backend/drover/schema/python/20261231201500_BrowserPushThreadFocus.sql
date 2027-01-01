-- NULL keeps the endpoint-wide behavior of an active lease from an older client.
ALTER TABLE push_subscriptions ADD COLUMN IF NOT EXISTS focused_thread_id uuid;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261231201500_BrowserPushThreadFocus')
ON CONFLICT (migration_id) DO NOTHING;
