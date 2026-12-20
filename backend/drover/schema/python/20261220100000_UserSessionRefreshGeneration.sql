ALTER TABLE user_sessions
    ADD COLUMN IF NOT EXISTS refresh_generation integer NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS refresh_confirmed boolean NOT NULL DEFAULT true;

INSERT INTO sys.python_migrations (migration_id)
VALUES ('20261220100000_UserSessionRefreshGeneration')
ON CONFLICT (migration_id) DO NOTHING;
