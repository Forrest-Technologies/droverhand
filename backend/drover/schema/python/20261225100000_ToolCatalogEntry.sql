ALTER TABLE tool_connections
    ADD COLUMN IF NOT EXISTS catalog_entry_id character varying(64);

INSERT INTO sys.python_migrations (migration_id)
VALUES ('20261225100000_ToolCatalogEntry')
ON CONFLICT (migration_id) DO NOTHING;
