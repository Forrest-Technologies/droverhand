-- Install the lead's follow-up tool in existing spaces (#2101). Only a new tool row adds
-- grants. Running the step again preserves any grant that a person changed or removed.
DO $add$
BEGIN
  -- The owner writes every space here, and only here.
  ALTER TABLE bots NO FORCE ROW LEVEL SECURITY;
  ALTER TABLE tools NO FORCE ROW LEVEL SECURITY;
  ALTER TABLE tool_grants NO FORCE ROW LEVEL SECURITY;

  WITH added AS (
    INSERT INTO tools (id, space_id, source_kind, name, title, description, input_schema,
                       definition_hash, sensitivity, state, first_seen_at, last_seen_at)
    SELECT gen_random_uuid(), space_id, 'builtin', 'plan.look_again', 'Look at something again',
           $text$Sets when you look again at one entry in loops or upcoming of the game plan. You get one planning pass then, not a routine. An entry holds one such moment, and a new one takes its place. What somebody owes the person is looked at by itself when it is due.$text$,
           $schema${"type":"object","properties":{"entry_id":{"type":"string","format":"uuid"},"when":{"type":"string","description":"An ISO date and time, or a day such as tomorrow or friday 09:00. One that is too soon is moved later."},"reason":{"type":"string","description":"What to look for then, in a few words."}},"required":["entry_id","when","reason"]}$schema$::jsonb,
           '4A4008CDBCB61D1C23841389ADF00EA236E9BF3FD723DB61916BA4CAFA39556B', 'write', 'available', now(), now()
    FROM (SELECT DISTINCT space_id FROM tools WHERE source_kind = 'builtin') AS spaces_with_tools
    ON CONFLICT DO NOTHING
    RETURNING id, space_id)
  INSERT INTO tool_grants (space_id, bot_id, tool_id, effect, review_state)
  SELECT bots.space_id, bots.id, added.id, 'allow', 'current'
  FROM bots JOIN added ON added.space_id = bots.space_id
  WHERE bots.id <> bots.space_id
  ON CONFLICT DO NOTHING;

  ALTER TABLE tool_grants FORCE ROW LEVEL SECURITY;
  ALTER TABLE tools FORCE ROW LEVEL SECURITY;
  ALTER TABLE bots FORCE ROW LEVEL SECURITY;
END;
$add$;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261225210000_LookAgain')
    ON CONFLICT (migration_id) DO NOTHING;
