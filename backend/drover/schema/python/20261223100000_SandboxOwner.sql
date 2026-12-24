-- The bot whose sandbox a bot works in: the one answer to who shares a sandbox. A bot listed by
-- a bot set to share by name uses that bot's sandbox. Otherwise the highest bot above it that
-- shares with its team does, when this one is set to as well. Otherwise it is the bot itself. A
-- bot that chooses who shares its own sandbox never joins another's, so shares do not chain.
-- It runs as the caller, so row-level security applies. Every statement can run again.

CREATE OR REPLACE FUNCTION sandbox_owner(target_bot_id uuid)
RETURNS uuid
LANGUAGE sql STABLE
AS $function$
  SELECT coalesce(
    CASE WHEN b.sandbox_policy IN ('private', 'subtree') THEN (
      SELECT o.id
      FROM bot_sandbox_shares s
      JOIN bots o ON o.space_id = s.space_id AND o.id = s.bot_id
      WHERE s.space_id = b.space_id AND s.shared_with_bot_id = b.id
        AND o.sandbox_policy = 'named' AND o.status <> 'removed'
      ORDER BY o.id LIMIT 1) END,
    CASE WHEN b.sandbox_policy = 'subtree' THEN (
      SELECT above.id
      FROM bot_ancestors path
      JOIN bots above ON above.space_id = path.space_id AND above.id = path.ancestor_bot_id
      WHERE path.space_id = b.space_id AND path.descendant_bot_id = b.id
        AND above.sandbox_policy = 'subtree'
      ORDER BY path.distance DESC LIMIT 1) END,
    b.id)
  FROM bots b
  WHERE b.id = target_bot_id
$function$;

REVOKE ALL ON FUNCTION sandbox_owner(uuid) FROM PUBLIC;

GRANT EXECUTE ON FUNCTION sandbox_owner(uuid) TO drover_app;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261223100000_SandboxOwner')
    ON CONFLICT (migration_id) DO NOTHING;
