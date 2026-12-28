DO $repair$
BEGIN
    SET LOCAL lock_timeout = '750ms';
    IF EXISTS (SELECT FROM pg_index WHERE indexrelid=to_regclass('public.memberships_in_space') AND NOT indisvalid) THEN
        DROP INDEX public.memberships_in_space;
    END IF;
END $repair$;

CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS memberships_in_space ON memberships(space_id,id);

-- A preview installation may already have the original board tables.
DO $preference$
BEGIN
    SET LOCAL lock_timeout = '750ms';
    ALTER TABLE memberships ADD COLUMN IF NOT EXISTS show_project_boards boolean NOT NULL DEFAULT false;
END $preference$;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261226115000_BoardMemberIndex')
    ON CONFLICT (migration_id) DO NOTHING;
