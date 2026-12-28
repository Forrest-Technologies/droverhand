DO $repair$
BEGIN
    IF EXISTS (SELECT FROM pg_index WHERE indexrelid=to_regclass('public.memberships_in_space') AND NOT indisvalid) THEN
        DROP INDEX public.memberships_in_space;
    END IF;
END $repair$;

CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS memberships_in_space ON memberships(space_id,id);

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261226115000_BoardMemberIndex')
    ON CONFLICT (migration_id) DO NOTHING;
