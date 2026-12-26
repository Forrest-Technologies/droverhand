-- A memory service reaches models through this server (#2098). server_owner records the account
-- made at first setup, who alone chooses the models. memory_models holds the choice in the space
-- that owns the connection, so the space's policy covers it and its usage is recorded there.
-- Every statement can run again.

CREATE TABLE IF NOT EXISTS server_owner (
    only_row boolean NOT NULL DEFAULT true,
    user_id uuid NOT NULL,
    CONSTRAINT pk_server_owner PRIMARY KEY (only_row),
    CONSTRAINT ck_server_owner_only_row CHECK (only_row),
    CONSTRAINT fk_server_owner_users_user_id FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE RESTRICT
);

ALTER TABLE server_owner ENABLE ROW LEVEL SECURITY;

ALTER TABLE server_owner FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS first_account ON server_owner;

CREATE POLICY first_account ON server_owner FOR INSERT
  WITH CHECK (user_id = sys.current_user_id());

REVOKE ALL ON server_owner FROM PUBLIC;

GRANT INSERT ON server_owner TO drover_app;

GRANT SELECT (user_id) ON server_owner TO drover_system;

-- An existing server's owner is its oldest account. No table says when an account was made: its
-- personal space got its first tools in the same transaction, so their time stands for it. The
-- policies hide every row from the migration's own role, so the one statement runs as the role
-- that is not subject to them, with privileges it holds for this statement only.
GRANT INSERT ON server_owner TO drover_system;

GRANT SELECT (space_id, first_seen_at) ON tools TO drover_system;

SET LOCAL ROLE drover_system;

INSERT INTO public.server_owner (user_id)
SELECT u.id
  FROM public.users u
  LEFT JOIN public.memberships m ON m.user_id = u.id AND m.role = 'owner'
   AND EXISTS (SELECT 1 FROM public.spaces s WHERE s.id = m.space_id AND s.kind = 'personal')
  LEFT JOIN public.tools t ON t.space_id = m.space_id
 WHERE NOT EXISTS (SELECT o.user_id FROM public.server_owner o)
 GROUP BY u.id
 ORDER BY min(t.first_seen_at) NULLS LAST, u.id
 LIMIT 1;

SET LOCAL ROLE drover_owner;

REVOKE INSERT ON server_owner FROM drover_system;

REVOKE SELECT (space_id, first_seen_at) ON tools FROM drover_system;

-- The connection may go while the choice stays: its size is what the memory service's stored
-- vectors have, and choosing another size later still has to be confirmed.
CREATE TABLE IF NOT EXISTS memory_models (
    space_id uuid NOT NULL,
    use character varying(16) NOT NULL,
    model_connection_id uuid,
    model character varying(200) NOT NULL,
    dimensions integer,
    chosen_by_user_id uuid NOT NULL,
    chosen_at timestamp with time zone NOT NULL DEFAULT now(),
    CONSTRAINT pk_memory_models PRIMARY KEY (space_id, use),
    CONSTRAINT ck_memory_models_use CHECK (use IN ('chat', 'embedding')),
    CONSTRAINT ck_memory_models_dimensions CHECK (
        CASE WHEN use = 'embedding' THEN coalesce(dimensions > 0, false) ELSE dimensions IS NULL END),
    CONSTRAINT fk_memory_models_model_connections_space_id_model_connection_id FOREIGN KEY (space_id, model_connection_id) REFERENCES model_connections (space_id, id) ON DELETE SET NULL (model_connection_id),
    CONSTRAINT fk_memory_models_users_chosen_by_user_id FOREIGN KEY (chosen_by_user_id) REFERENCES users (id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS ix_memory_models_space_id_model_connection_id ON memory_models (space_id, model_connection_id);

ALTER TABLE memory_models ENABLE ROW LEVEL SECURITY;

ALTER TABLE memory_models FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS space_isolation ON memory_models;

CREATE POLICY space_isolation ON memory_models FOR ALL
  USING (space_id = sys.current_space())
  WITH CHECK (space_id = sys.current_space());

GRANT SELECT, INSERT, UPDATE, DELETE ON memory_models TO drover_app;

GRANT SELECT (space_id, use, chosen_by_user_id, chosen_at) ON memory_models TO drover_system;

-- What the memory service spends belongs to the space of the connection, to no bot, run or person.
-- Every other row still names its bot.
ALTER TABLE usage_records ALTER COLUMN bot_id DROP NOT NULL;

ALTER TABLE usage_records ADD COLUMN IF NOT EXISTS purpose character varying(16);

ALTER TABLE usage_records DROP CONSTRAINT IF EXISTS ck_usage_records_purpose;

ALTER TABLE usage_records ADD CONSTRAINT ck_usage_records_purpose CHECK (
    CASE WHEN bot_id IS NULL
         THEN purpose IS NOT DISTINCT FROM 'memory'
              AND num_nonnulls(run_id, root_run_id, principal_user_id) = 0
         ELSE purpose IS NULL END);

GRANT CREATE ON SCHEMA sys TO drover_system;

CREATE OR REPLACE FUNCTION sys.is_server_owner()
RETURNS boolean
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $function$
  SELECT EXISTS (SELECT 1 FROM public.server_owner o WHERE o.user_id = sys.current_user_id());
$function$;

CREATE OR REPLACE FUNCTION sys.memory_model_spaces()
RETURNS TABLE (use text, space_id uuid, user_id uuid)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $function$
#variable_conflict use_column
BEGIN
  RETURN QUERY
  WITH found AS (
    SELECT DISTINCT ON (m.use) m.use::text AS found_use, m.space_id AS found_space,
           m.chosen_by_user_id AS found_user
    FROM public.memory_models m
    ORDER BY m.use, m.chosen_at DESC, m.space_id),
  logged AS (
    INSERT INTO sys.audit (function_name, caller, row_count)
    SELECT 'memory_model_spaces', session_user, count(*)::integer FROM found HAVING count(*) > 0)
  SELECT found_use, found_space, found_user FROM found;
END;
$function$;

ALTER FUNCTION sys.is_server_owner() OWNER TO drover_system;

ALTER FUNCTION sys.memory_model_spaces() OWNER TO drover_system;

REVOKE CREATE ON SCHEMA sys FROM drover_system;

REVOKE ALL ON FUNCTION sys.is_server_owner() FROM PUBLIC;

REVOKE ALL ON FUNCTION sys.memory_model_spaces() FROM PUBLIC;

GRANT EXECUTE ON FUNCTION sys.is_server_owner() TO drover_app;

GRANT EXECUTE ON FUNCTION sys.memory_model_spaces() TO drover_app;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261225160000_MemoryModels')
    ON CONFLICT (migration_id) DO NOTHING;
