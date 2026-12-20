CREATE TABLE IF NOT EXISTS rate_limit_windows (
    bucket character varying(64) NOT NULL,
    key_hash bytea NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    requests integer NOT NULL,
    CONSTRAINT pk_rate_limit_windows PRIMARY KEY (bucket, key_hash),
    CONSTRAINT ck_rate_limit_windows_requests CHECK (requests > 0)
);

CREATE INDEX IF NOT EXISTS ix_rate_limit_windows_partition
    ON rate_limit_windows (bucket, get_byte(key_hash, 0), expires_at);

REVOKE ALL ON rate_limit_windows FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON rate_limit_windows TO drover_app;

INSERT INTO sys.python_migrations (migration_id)
VALUES ('20261220110000_SharedRateLimits')
ON CONFLICT (migration_id) DO NOTHING;
