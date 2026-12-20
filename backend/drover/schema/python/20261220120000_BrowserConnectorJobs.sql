-- Browser peers receive their own job kind and cannot accept desktop jobs.
ALTER TABLE connector_jobs DROP CONSTRAINT IF EXISTS ck_connector_jobs_kind;

ALTER TABLE connector_jobs ADD CONSTRAINT ck_connector_jobs_kind CHECK (kind IN ('run', 'read_file', 'write_file', 'list_files', 'agent', 'browser', 'screen_windows', 'screen_look', 'screen_click', 'screen_type', 'screen_key', 'screen_scroll', 'screen_open', 'screen_clipboard_read', 'screen_clipboard_write', 'screen_notifications'));

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261220120000_BrowserConnectorJobs')
    ON CONFLICT (migration_id) DO NOTHING;
