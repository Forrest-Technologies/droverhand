-- A location outlives the files row until the deletion worker removes the bytes.
-- No location means local, including every upload from before this migration.
CREATE TABLE IF NOT EXISTS file_destinations (
    space_id uuid NOT NULL REFERENCES spaces(id) ON DELETE CASCADE,
    id uuid NOT NULL,
    configuration bytea NOT NULL,
    active boolean NOT NULL DEFAULT false,
    PRIMARY KEY (space_id, id)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_file_destination ON file_destinations(space_id) WHERE active;
CREATE TABLE IF NOT EXISTS file_locations (
    space_id uuid NOT NULL,
    id uuid NOT NULL,
    destination_id uuid NOT NULL,
    cleanup_after timestamptz DEFAULT (now() + interval '1 day'),
    writing boolean NOT NULL DEFAULT false,
    claimed boolean NOT NULL DEFAULT false,
    PRIMARY KEY (space_id, id),
    FOREIGN KEY (space_id, destination_id) REFERENCES file_destinations(space_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS file_locations_destination ON file_locations(space_id, destination_id);

ALTER TABLE file_destinations ENABLE ROW LEVEL SECURITY;
ALTER TABLE file_destinations FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS space_isolation ON file_destinations;
CREATE POLICY space_isolation ON file_destinations FOR ALL
    USING (space_id = sys.current_space()) WITH CHECK (space_id = sys.current_space());

ALTER TABLE file_locations ENABLE ROW LEVEL SECURITY;
ALTER TABLE file_locations FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS space_isolation ON file_locations;
CREATE POLICY space_isolation ON file_locations FOR ALL
    USING (space_id = sys.current_space()) WITH CHECK (space_id = sys.current_space());

-- A shared thread becomes the audience only when its author sends the message.
-- The space-only expiry worker has no user. Bot publications are governed separately.
DROP POLICY IF EXISTS unsent_upload_owner ON files;
CREATE POLICY unsent_upload_owner ON files AS RESTRICTIVE FOR ALL USING (
    thread_id IS NULL OR message_id IS NOT NULL OR created_by_user_id IS NULL
    OR sys.current_user_id() IS NULL OR created_by_user_id = sys.current_user_id()
);

GRANT SELECT, INSERT, UPDATE, DELETE ON file_destinations, file_locations TO drover_app;
-- Keep a receipt before PUT. Only the files transaction can cancel its expiry.
CREATE INDEX IF NOT EXISTS file_locations_cleanup ON file_locations(cleanup_after)
    WHERE cleanup_after IS NOT NULL;
CREATE OR REPLACE FUNCTION public.file_location_lifetime() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    UPDATE public.file_locations SET cleanup_after=now()+interval '1 hour'
      WHERE space_id=OLD.space_id AND id=OLD.id;
    RETURN OLD;
END;
$$;
REVOKE ALL ON FUNCTION public.file_location_lifetime() FROM PUBLIC;
DROP TRIGGER IF EXISTS file_location_lifetime ON files;
CREATE TRIGGER file_location_lifetime AFTER DELETE ON files
    FOR EACH ROW EXECUTE FUNCTION public.file_location_lifetime();

GRANT SELECT (space_id,id,cleanup_after), UPDATE (cleanup_after,claimed)
    ON file_locations TO drover_system;
GRANT CREATE ON SCHEMA sys TO drover_system;
CREATE OR REPLACE FUNCTION sys.claim_orphan_file_locations()
RETURNS TABLE (space_id uuid, file_id uuid)
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    WITH picked AS (
        SELECT l.space_id,l.id FROM public.file_locations l
        WHERE l.cleanup_after<=now()
        ORDER BY l.cleanup_after LIMIT 50 FOR UPDATE SKIP LOCKED
    ), claimed AS (
        UPDATE public.file_locations l SET cleanup_after=now()+interval '5 minutes',claimed=true
        FROM picked p WHERE (l.space_id,l.id)=(p.space_id,p.id)
        RETURNING l.space_id,l.id
    ), logged AS (
        INSERT INTO sys.audit(function_name,caller,row_count)
        SELECT 'claim_orphan_file_locations',session_user,count(*)::integer FROM claimed HAVING count(*)>0
    )
    SELECT c.space_id,c.id FROM claimed c;
$$;
ALTER FUNCTION sys.claim_orphan_file_locations() OWNER TO drover_system;
REVOKE CREATE ON SCHEMA sys FROM drover_system;
REVOKE ALL ON FUNCTION sys.claim_orphan_file_locations() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION sys.claim_orphan_file_locations() TO drover_app;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261231180000_FileDestinations')
    ON CONFLICT (migration_id) DO NOTHING;
