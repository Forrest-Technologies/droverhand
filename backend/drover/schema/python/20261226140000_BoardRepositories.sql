SET LOCAL lock_timeout = '750ms';
CREATE TABLE IF NOT EXISTS board_sources (
    space_id uuid NOT NULL,
    id uuid NOT NULL,
    project_id uuid NOT NULL,
    account_id uuid NOT NULL,
    host text NOT NULL,
    installation text NOT NULL,
    repository text NOT NULL,
    name text NOT NULL,
    finish_merge boolean NOT NULL DEFAULT false,
    bound_at timestamptz NOT NULL DEFAULT now(),
    next_poll timestamptz NOT NULL DEFAULT now(),
    cursor integer NOT NULL DEFAULT 1,
    PRIMARY KEY(space_id,id),
    UNIQUE(space_id,project_id,host,installation,repository),
    FOREIGN KEY(space_id,project_id) REFERENCES projects(space_id,id) ON DELETE CASCADE,
    FOREIGN KEY(space_id,account_id) REFERENCES git_accounts(space_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS board_due ON board_sources(next_poll);
CREATE INDEX IF NOT EXISTS board_delivery ON board_sources(host,installation,repository);
CREATE TABLE IF NOT EXISTS board_events (
    space_id uuid NOT NULL,
    id uuid NOT NULL,
    source_id uuid NOT NULL,
    kind text NOT NULL,
    object_key text NOT NULL,
    head text NOT NULL,
    happened timestamptz NOT NULL,
    opened timestamptz,
    card integer,
    confirmed boolean NOT NULL DEFAULT false,
    delivery text,
    followup integer,
    PRIMARY KEY(space_id,id),
    FOREIGN KEY(space_id,source_id) REFERENCES board_sources(space_id,id) ON DELETE CASCADE,
    UNIQUE(space_id,source_id,kind,object_key,head)
);
CREATE INDEX IF NOT EXISTS board_event_order ON board_events(space_id,source_id,object_key,happened DESC);
CREATE INDEX IF NOT EXISTS board_event_delivery ON board_events(space_id,source_id,delivery);
ALTER TABLE board_sources ENABLE ROW LEVEL SECURITY;
ALTER TABLE board_sources FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS space_isolation ON board_sources;
CREATE POLICY space_isolation ON board_sources FOR ALL USING(space_id=sys.current_space()) WITH CHECK(space_id=sys.current_space());
GRANT SELECT,INSERT,UPDATE,DELETE ON board_sources TO drover_app;
ALTER TABLE board_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE board_events FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS space_isolation ON board_events;
CREATE POLICY space_isolation ON board_events FOR ALL USING(space_id=sys.current_space()) WITH CHECK(space_id=sys.current_space());
GRANT SELECT,INSERT,UPDATE,DELETE ON board_events TO drover_app;

-- The worker has no tenant before a poll. A signed callback identifies a repository, not
-- a tenant. Reveal only IDs to both callers. They reload the binding with RLS in force.
GRANT SELECT(space_id,id,host,installation,repository,next_poll),UPDATE(next_poll)
    ON board_sources TO drover_system;
GRANT CREATE ON SCHEMA sys TO drover_system;
CREATE OR REPLACE FUNCTION sys.board_sources_due(provider text,account text,repo text)
RETURNS TABLE(space_id uuid,source_id uuid) LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog, public, pg_temp AS $$
DECLARE total integer;
BEGIN
    IF provider IS NULL AND account IS NULL AND repo IS NULL THEN
        RETURN QUERY WITH picked AS (
            SELECT b.space_id,b.id FROM public.board_sources b WHERE b.next_poll<=now()
            ORDER BY b.next_poll,b.id LIMIT 10 FOR UPDATE SKIP LOCKED
        ) UPDATE public.board_sources b SET next_poll=now()+interval '5 minutes'
            FROM picked p WHERE b.space_id=p.space_id AND b.id=p.id RETURNING b.space_id,b.id;
    ELSE
        RETURN QUERY SELECT b.space_id,b.id FROM public.board_sources b
            WHERE b.host=provider AND b.installation=account AND b.repository=repo;
    END IF;
    GET DIAGNOSTICS total = ROW_COUNT;
    IF total > 0 THEN
        INSERT INTO sys.audit(function_name,caller,row_count) VALUES ('board_sources_due',session_user,total);
    END IF;
END;
$$;
ALTER FUNCTION sys.board_sources_due(text,text,text) OWNER TO drover_system;
REVOKE CREATE ON SCHEMA sys FROM drover_system;
REVOKE ALL ON FUNCTION sys.board_sources_due(text,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION sys.board_sources_due(text,text,text) TO drover_app;
INSERT INTO sys.python_migrations (migration_id) VALUES ('20261226140000_BoardRepositories')
    ON CONFLICT (migration_id) DO NOTHING;
