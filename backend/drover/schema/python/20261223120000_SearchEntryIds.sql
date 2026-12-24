-- One page of a search over search_entries, best match first. Under row-level security
-- PostgreSQL cannot use the full-text index, because @@ is not leakproof, so this function
-- applies the space and audience itself for the transaction's own person and returns ids only.
-- The caller reads the messages back under the policies. Every statement can run again.

GRANT SELECT (space_id, id, audience_user_id, thread_id, kind, message_id, file_id, created_at, document) ON search_entries TO drover_system;

GRANT SELECT (id, space_id, role, position, shelved_at) ON messages TO drover_system;

GRANT SELECT (bot_id, owner_user_id, archived_at) ON threads TO drover_system;

GRANT SELECT (id, space_id, status) ON bots TO drover_system;

GRANT CREATE ON SCHEMA sys TO drover_system;

-- The matches are ranked before messages is read, so only the messages of the page are looked
-- up. A plan is made for each call: how many entries a query matches decides which plan is right.
CREATE OR REPLACE FUNCTION sys.search_entry_ids(
  p_query tsquery, p_mine_only boolean, p_bot_ids uuid[], p_project_id uuid, p_thread_id uuid,
  p_since timestamp with time zone, p_until timestamp with time zone, p_from_role text,
  p_after_rank real, p_after_created timestamp with time zone, p_after_id uuid, p_limit integer)
RETURNS TABLE (entry_id uuid, kind text, message_id uuid, file_id uuid, rank real, created_at timestamp with time zone)
LANGUAGE plpgsql
SECURITY DEFINER
ROWS 50
SET search_path = pg_catalog, public, pg_temp
SET plan_cache_mode = force_custom_plan
SET jit = off
AS $function$
#variable_conflict use_column
DECLARE
  v_space_id uuid := sys.current_space();
  v_user_id uuid := sys.current_user_id();
BEGIN
  IF v_space_id IS NULL OR v_user_id IS NULL THEN
    RETURN;
  END IF;
  RETURN QUERY
  WITH found AS (
    SELECT hit.id, hit.kind::text AS kind, hit.message_id, hit.file_id, hit.place, hit.created_at
    FROM (
      SELECT ranked.*
      FROM (
        SELECT e.id, e.kind, e.message_id, e.file_id, e.created_at,
               ts_rank(e.document, p_query) AS place
        FROM public.search_entries e
        JOIN public.threads t ON t.space_id = e.space_id AND t.id = e.thread_id
        JOIN public.bots b ON b.space_id = t.space_id AND b.id = t.bot_id
        WHERE e.document @@ p_query
          AND e.space_id = v_space_id
          AND e.audience_user_id IN (sys.everyone(), v_user_id)
          AND t.archived_at IS NULL
          AND b.status <> 'removed'
          AND (NOT coalesce(p_mine_only, false) OR t.owner_user_id = v_user_id)
          AND (p_bot_ids IS NULL OR t.bot_id = ANY (p_bot_ids))
          AND (p_project_id IS NULL OR t.project_id = p_project_id)
          AND (p_thread_id IS NULL OR e.thread_id = p_thread_id)
          AND (p_since IS NULL OR e.created_at >= p_since)
          AND (p_until IS NULL OR e.created_at <= p_until)) AS ranked
      WHERE p_after_rank IS NULL
         OR (ranked.place, ranked.created_at, ranked.id) < (p_after_rank, p_after_created, p_after_id)
      ORDER BY ranked.place DESC, ranked.created_at DESC, ranked.id DESC
      OFFSET 0) AS hit
    WHERE (hit.kind = 'file' AND p_from_role IS NULL)
       OR EXISTS (
         SELECT 1
         FROM public.messages m
         WHERE m.id = hit.message_id
           AND m.space_id = v_space_id
           AND m.position IS NOT NULL
           AND m.shelved_at IS NULL
           AND (p_from_role IS NULL OR m.role = p_from_role))
    ORDER BY hit.place DESC, hit.created_at DESC, hit.id DESC
    LIMIT least(greatest(p_limit, 1), 50)),
  logged AS (
    INSERT INTO sys.audit (function_name, caller, row_count)
    SELECT 'search_entry_ids', session_user, count(*)::integer FROM found)
  SELECT id, kind, message_id, file_id, place, created_at
  FROM found
  ORDER BY place DESC, created_at DESC, id DESC;
END;
$function$;

ALTER FUNCTION sys.search_entry_ids(tsquery, boolean, uuid[], uuid, uuid, timestamp with time zone, timestamp with time zone, text, real, timestamp with time zone, uuid, integer) OWNER TO drover_system;

REVOKE CREATE ON SCHEMA sys FROM drover_system;

REVOKE ALL ON FUNCTION sys.search_entry_ids(tsquery, boolean, uuid[], uuid, uuid, timestamp with time zone, timestamp with time zone, text, real, timestamp with time zone, uuid, integer) FROM PUBLIC;

GRANT EXECUTE ON FUNCTION sys.search_entry_ids(tsquery, boolean, uuid[], uuid, uuid, timestamp with time zone, timestamp with time zone, text, real, timestamp with time zone, uuid, integer) TO drover_app;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261223120000_SearchEntryIds')
    ON CONFLICT (migration_id) DO NOTHING;
