ALTER TABLE tool_connections
    ADD COLUMN IF NOT EXISTS kind character varying(32) NOT NULL DEFAULT 'mcp';

ALTER TABLE tool_connections DROP CONSTRAINT IF EXISTS ck_tool_connections_kind;
ALTER TABLE tool_connections
    ADD CONSTRAINT ck_tool_connections_kind CHECK (kind IN ('mcp', 'openapi'));

ALTER TABLE tools DROP CONSTRAINT IF EXISTS ck_tools_source_kind;
ALTER TABLE tools
    ADD CONSTRAINT ck_tools_source_kind CHECK (source_kind IN ('builtin', 'mcp', 'openapi'));

CREATE TABLE IF NOT EXISTS tool_connection_documents (
    id uuid NOT NULL,
    space_id uuid NOT NULL,
    tool_connection_id uuid NOT NULL,
    document text NOT NULL,
    content_hash character varying(64) NOT NULL,
    fetched_from character varying(2048),
    operations jsonb NOT NULL,
    created_at timestamp with time zone NOT NULL DEFAULT (now()),
    updated_at timestamp with time zone NOT NULL DEFAULT (now()),
    CONSTRAINT pk_tool_connection_documents PRIMARY KEY (id),
    CONSTRAINT ux_tool_connection_documents_connection UNIQUE (space_id, tool_connection_id),
    CONSTRAINT fk_tool_connection_documents_connection
        FOREIGN KEY (space_id, tool_connection_id)
        REFERENCES tool_connections (space_id, id) ON DELETE CASCADE
);

ALTER TABLE tool_connection_documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE tool_connection_documents FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS space_isolation ON tool_connection_documents;
CREATE POLICY space_isolation ON tool_connection_documents FOR ALL
  USING (space_id = sys.current_space())
  WITH CHECK (space_id = sys.current_space());

GRANT SELECT, INSERT, UPDATE, DELETE ON tool_connection_documents TO drover_app;

INSERT INTO sys.python_migrations (migration_id)
VALUES ('20261225120000_OpenApiTools')
ON CONFLICT (migration_id) DO NOTHING;
