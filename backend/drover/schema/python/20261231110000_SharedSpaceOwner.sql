SET LOCAL lock_timeout = '750ms';
LOCK TABLE public.spaces, public.memberships IN SHARE ROW EXCLUSIVE MODE;

-- Inspect every existing space under FORCE ROW LEVEL SECURITY while writes are blocked.
SET LOCAL ROLE drover_system;
DO $$
BEGIN
    IF EXISTS (
        SELECT FROM public.spaces s
        WHERE s.kind = 'shared' AND NOT EXISTS (
            SELECT FROM public.memberships m WHERE m.space_id = s.id AND m.role = 'owner'
        )
    ) THEN
        RAISE EXCEPTION 'Existing shared spaces need an owner before this migration can run.'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'shared_space_requires_owner';
    END IF;
END;
$$;
SET LOCAL ROLE drover_owner;

GRANT UPDATE (kind) ON public.spaces TO drover_system;
GRANT CREATE ON SCHEMA sys TO drover_system;

CREATE OR REPLACE FUNCTION sys.preserve_shared_space_owner() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
BEGIN
    IF TG_RELID <> 'public.memberships'::regclass OR TG_WHEN <> 'AFTER'
        OR TG_LEVEL <> 'ROW' OR TG_OP NOT IN ('DELETE', 'UPDATE') THEN
        RAISE EXCEPTION 'The shared-space owner guard requires a membership row change.'
            USING ERRCODE = 'insufficient_privilege';
    END IF;

    -- Create a new row version to serialize owner losses even at stronger isolation levels.
    -- A space already deleted by the same transaction has no surviving row to protect.
    UPDATE public.spaces SET kind = kind WHERE id = OLD.space_id AND kind = 'shared';
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;

    -- At READ COMMITTED this separate statement sees the previous writer's committed loss.
    IF NOT EXISTS (
        SELECT FROM public.memberships WHERE space_id = OLD.space_id AND role = 'owner'
    ) THEN
        RAISE EXCEPTION 'A space needs an owner. Make someone else an owner first.'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'shared_space_requires_owner';
    END IF;
    RETURN NULL;
END;
$$;

REVOKE ALL ON FUNCTION sys.preserve_shared_space_owner() FROM PUBLIC;
ALTER FUNCTION sys.preserve_shared_space_owner() OWNER TO drover_system;
REVOKE CREATE ON SCHEMA sys FROM drover_system;
GRANT EXECUTE ON FUNCTION sys.preserve_shared_space_owner() TO drover_app;

CREATE OR REPLACE TRIGGER preserve_shared_space_owner_delete
    AFTER DELETE ON public.memberships
    FOR EACH ROW WHEN (OLD.role = 'owner')
    EXECUTE FUNCTION sys.preserve_shared_space_owner();

CREATE OR REPLACE TRIGGER preserve_shared_space_owner_update
    AFTER UPDATE ON public.memberships
    FOR EACH ROW WHEN (
        OLD.role = 'owner' AND (NEW.role <> 'owner' OR NEW.space_id <> OLD.space_id)
    )
    EXECUTE FUNCTION sys.preserve_shared_space_owner();

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261231110000_SharedSpaceOwner')
    ON CONFLICT (migration_id) DO NOTHING;
