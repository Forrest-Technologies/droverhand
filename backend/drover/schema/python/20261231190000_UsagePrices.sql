-- Existing spaces need one pass. Spaces created after this upgrade have no history.
ALTER TABLE spaces ADD COLUMN IF NOT EXISTS usage_priced_at timestamp with time zone;
ALTER TABLE spaces ALTER COLUMN usage_priced_at SET DEFAULT now();
ALTER TABLE spaces ADD COLUMN IF NOT EXISTS usage_pricing_revision bigint NOT NULL DEFAULT 0;

-- A single public price list shared by the API and workers. No identifiers from
-- any space and no credentials, requests or responses from model connections.
CREATE TABLE IF NOT EXISTS model_price_cache (
    only_row boolean PRIMARY KEY DEFAULT true CHECK (only_row),
    prices jsonb NOT NULL DEFAULT '{}',
    changed_at timestamptz,
    next_fetch timestamptz NOT NULL DEFAULT '-infinity'
);
INSERT INTO model_price_cache DEFAULT VALUES ON CONFLICT DO NOTHING;
REVOKE ALL ON model_price_cache FROM drover_app;
GRANT SELECT, UPDATE (prices, changed_at, next_fetch) ON model_price_cache TO drover_app;
GRANT SELECT (changed_at) ON model_price_cache TO drover_system;

CREATE INDEX IF NOT EXISTS ix_usage_unpriced ON usage_records(space_id, id)
    WHERE cost IS NULL AND (input_tokens>0 OR output_tokens>0);
CREATE INDEX IF NOT EXISTS ix_spaces_usage_price_version ON spaces (usage_priced_at, id);

GRANT SELECT (usage_priced_at) ON spaces TO drover_system;
GRANT CREATE ON SCHEMA sys TO drover_system;

-- Revisit the spaces whose previous pass predates a change to public prices.
CREATE OR REPLACE FUNCTION sys.usage_pricing_due(after_space uuid)
RETURNS TABLE (space_id uuid)
LANGUAGE sql
SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $function$
  WITH due AS (
    SELECT id FROM public.spaces
    WHERE (usage_priced_at IS NULL OR usage_priced_at < (SELECT changed_at FROM public.model_price_cache))
      AND (after_space IS NULL OR id > after_space)
    ORDER BY id LIMIT 50
  ), logged AS (
    INSERT INTO sys.audit (function_name, caller, row_count)
    SELECT 'usage_pricing_due', session_user, count(*)::integer FROM due HAVING count(*) > 0
  )
  SELECT id FROM due ORDER BY id;
$function$;

ALTER FUNCTION sys.usage_pricing_due(uuid) OWNER TO drover_system;
REVOKE CREATE ON SCHEMA sys FROM drover_system;
REVOKE ALL ON FUNCTION sys.usage_pricing_due(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION sys.usage_pricing_due(uuid) TO drover_app;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261231190000_UsagePrices')
    ON CONFLICT (migration_id) DO NOTHING;
