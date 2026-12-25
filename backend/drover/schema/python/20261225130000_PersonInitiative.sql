-- Thinking ahead belongs to a person, not to each of their bots (#2089). person_initiative holds one
-- row for each person and space, and names the one bot that leads: the primary key is what refuses
-- a second one. person_plans holds the one plan their bots share, and an entry a bot
-- wrote names it. Every plan entry and every muted topic is carried over, and the migration stops
-- if one would be lost. The old tables then go, so that a plan a person removes is gone.
-- Every statement can run again.

CREATE TABLE IF NOT EXISTS person_initiative (
    space_id uuid NOT NULL,
    audience_user_id uuid NOT NULL,
    lead_bot_id uuid,
    level character varying(32) NOT NULL DEFAULT 'draft',
    sources jsonb NOT NULL DEFAULT ('["conversations","notes","tool_reads"]'::jsonb),
    quiet_hours jsonb NOT NULL DEFAULT ('{"start":"21:00:00","end":"07:00:00","time_zone":"UTC"}'::jsonb),
    brief_time time without time zone NOT NULL DEFAULT TIME '08:00:00',
    daily_budget jsonb NOT NULL DEFAULT ('{}'::jsonb),
    next_check_at timestamp with time zone,
    next_brief_at timestamp with time zone,
    next_outreach_at timestamp with time zone,
    paused_until timestamp with time zone,
    act_after_untrusted character varying(32) NOT NULL DEFAULT 'ask',
    muted_topics jsonb NOT NULL DEFAULT ('[]'::jsonb),
    kinds jsonb NOT NULL DEFAULT ('{"morning_brief":true,"heads_up":true,"ready_draft":true}'::jsonb),
    dream_apply character varying(32) NOT NULL DEFAULT 'review',
    change_feeds jsonb NOT NULL DEFAULT ('[]'::jsonb),
    fingerprint character varying(64),
    plan_seen_at timestamp with time zone,
    last_pass_at timestamp with time zone,
    last_brief_at timestamp with time zone,
    last_brief_sent boolean,
    updated_at timestamp with time zone NOT NULL DEFAULT (now()),
    CONSTRAINT pk_person_initiative PRIMARY KEY (space_id, audience_user_id),
    CONSTRAINT ck_person_initiative_level CHECK (level IN ('off', 'suggest', 'draft', 'act')),
    CONSTRAINT ck_person_initiative_act_after_untrusted CHECK (act_after_untrusted IN ('ask', 'allow')),
    CONSTRAINT ck_person_initiative_dream_apply CHECK (dream_apply IN ('review', 'auto')),
    CONSTRAINT fk_person_initiative_bots_space_id_lead_bot_id FOREIGN KEY (space_id, lead_bot_id) REFERENCES bots (space_id, id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS person_plans (
    space_id uuid NOT NULL,
    audience_user_id uuid NOT NULL,
    content jsonb NOT NULL DEFAULT ('{"goals":[],"upcoming":[],"loops":[],"ideas":[]}'::jsonb),
    updated_at timestamp with time zone NOT NULL DEFAULT (now()),
    CONSTRAINT pk_person_plans PRIMARY KEY (space_id, audience_user_id)
);

DO $carry$
DECLARE
  entries_before bigint;
  entries_after bigint;
BEGIN
  IF to_regclass('public.bot_initiative') IS NULL THEN
    RETURN;
  END IF;

  -- The owner reads and writes every space here, and only here.
  ALTER TABLE bot_initiative NO FORCE ROW LEVEL SECURITY;
  ALTER TABLE bot_plans NO FORCE ROW LEVEL SECURITY;
  ALTER TABLE bots NO FORCE ROW LEVEL SECURITY;
  ALTER TABLE threads NO FORCE ROW LEVEL SECURITY;
  ALTER TABLE initiative_outreach NO FORCE ROW LEVEL SECURITY;

  -- The lead is the bot of the newest private conversation among those that are not off, and its
  -- settings are kept. A bot that could not lead today is taken only when there is no other.
  WITH ranked AS (
    SELECT i.*, row_number() OVER (
        PARTITION BY i.space_id, i.audience_user_id
        ORDER BY i.level <> 'off' DESC, b.status = 'active' AND b.initiative_allowed DESC,
                 (SELECT max(t.last_activity_at) FROM threads t
                   WHERE t.space_id = i.space_id AND t.bot_id = i.bot_id AND t.origin = 'chat'
                     AND t.owner_user_id = i.audience_user_id
                     AND t.audience_user_id = i.audience_user_id) DESC NULLS LAST,
                 i.updated_at DESC, i.bot_id) AS place
    FROM bot_initiative i JOIN bots b ON b.space_id = i.space_id AND b.id = i.bot_id),
  muted AS (
    SELECT space_id, audience_user_id, jsonb_agg(topic ORDER BY topic) AS topics
    FROM (SELECT DISTINCT ON (i.space_id, i.audience_user_id, lower(topic))
                 i.space_id, i.audience_user_id, topic
          FROM bot_initiative i CROSS JOIN LATERAL jsonb_array_elements_text(i.muted_topics) topic
          ORDER BY i.space_id, i.audience_user_id, lower(topic), topic) said
    GROUP BY space_id, audience_user_id),
  held AS (
    SELECT space_id, audience_user_id, min(next_outreach_at) AS next_outreach_at
    FROM bot_initiative WHERE level <> 'off' GROUP BY space_id, audience_user_id)
  INSERT INTO person_initiative (space_id, audience_user_id, lead_bot_id, level, sources, quiet_hours,
      brief_time, daily_budget, next_check_at, next_brief_at, next_outreach_at, paused_until,
      act_after_untrusted, muted_topics, kinds, dream_apply, change_feeds, fingerprint, plan_seen_at,
      last_pass_at, last_brief_at, last_brief_sent, updated_at)
  SELECT r.space_id, r.audience_user_id, r.bot_id, r.level, r.sources, r.quiet_hours,
      r.brief_time, r.daily_budget, r.next_check_at, r.next_brief_at,
      coalesce(held.next_outreach_at, r.next_outreach_at), r.paused_until,
      r.act_after_untrusted, coalesce(muted.topics, '[]'::jsonb), r.kinds, r.dream_apply,
      r.change_feeds, r.fingerprint, r.plan_seen_at, r.last_pass_at, r.last_brief_at,
      r.last_brief_sent, r.updated_at
  FROM ranked r
  LEFT JOIN muted ON muted.space_id = r.space_id AND muted.audience_user_id = r.audience_user_id
  LEFT JOIN held ON held.space_id = r.space_id AND held.audience_user_id = r.audience_user_id
  WHERE r.place = 1;

  -- Every entry of every plan, oldest first in each list, also when they are now more than fits.
  WITH entries AS (
    SELECT p.space_id, p.audience_user_id, list.key AS name,
           jsonb_agg(CASE WHEN entry.value ->> 'source' = 'person' THEN entry.value
                          ELSE entry.value || jsonb_build_object('bot_id', p.bot_id) END
                     ORDER BY entry.value ->> 'updated_at', p.bot_id, entry.ordinality) AS rows
    FROM bot_plans p
    CROSS JOIN LATERAL jsonb_each(p.content) list
    CROSS JOIN LATERAL jsonb_array_elements(list.value) WITH ORDINALITY entry
    GROUP BY p.space_id, p.audience_user_id, list.key)
  INSERT INTO person_plans (space_id, audience_user_id, content, updated_at)
  SELECT p.space_id, p.audience_user_id,
         '{"goals":[],"upcoming":[],"loops":[],"ideas":[]}'::jsonb || coalesce(
           (SELECT jsonb_object_agg(e.name, e.rows) FROM entries e
             WHERE e.space_id = p.space_id AND e.audience_user_id = p.audience_user_id), '{}'::jsonb),
         max(p.updated_at)
  FROM bot_plans p GROUP BY p.space_id, p.audience_user_id;

  SELECT count(*) INTO entries_before FROM bot_plans p, jsonb_each(p.content) list,
    jsonb_array_elements(list.value);
  SELECT count(*) INTO entries_after FROM person_plans p, jsonb_each(p.content) list,
    jsonb_array_elements(list.value);
  IF entries_before <> entries_after THEN
    RAISE EXCEPTION 'The game plans were not all carried over: % entries before, % after',
      entries_before, entries_after;
  END IF;

  -- What a bot the person turned off still held is never said. What the others held, the lead says.
  DELETE FROM initiative_outreach o USING bot_initiative i, person_initiative p
  WHERE o.state = 'held' AND i.space_id = o.space_id AND i.bot_id = o.bot_id
    AND i.audience_user_id = o.audience_user_id AND i.level = 'off'
    AND p.space_id = o.space_id AND p.audience_user_id = o.audience_user_id
    AND p.lead_bot_id <> o.bot_id;
  UPDATE initiative_outreach o SET bot_id = p.lead_bot_id FROM person_initiative p
  WHERE o.state = 'held' AND p.space_id = o.space_id AND p.audience_user_id = o.audience_user_id
    AND p.lead_bot_id <> o.bot_id;

  ALTER TABLE bots FORCE ROW LEVEL SECURITY;
  ALTER TABLE threads FORCE ROW LEVEL SECURITY;
  ALTER TABLE initiative_outreach FORCE ROW LEVEL SECURITY;
  DROP TABLE bot_plans;
  DROP TABLE bot_initiative;
END;
$carry$;

CREATE INDEX IF NOT EXISTS ix_person_initiative_next_check_at ON person_initiative (next_check_at) WHERE level <> 'off' AND next_check_at IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_person_initiative_next_brief_at ON person_initiative (next_brief_at) WHERE level <> 'off' AND next_brief_at IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_person_initiative_next_outreach_at ON person_initiative (next_outreach_at) WHERE level <> 'off' AND next_outreach_at IS NOT NULL;

-- What was said to a person is looked up across their bots now.
CREATE INDEX IF NOT EXISTS ix_initiative_outreach_space_id_audience_user_id_created_at ON initiative_outreach (space_id, audience_user_id, created_at);

CREATE INDEX IF NOT EXISTS ix_initiative_outreach_space_id_audience_user_id_fingerprint ON initiative_outreach (space_id, audience_user_id, fingerprint);

DROP INDEX IF EXISTS ix_initiative_outreach_space_id_bot_id_audience_user_id_create;

DROP INDEX IF EXISTS ix_initiative_outreach_space_id_bot_id_audience_user_id_finger;

ALTER TABLE person_initiative ENABLE ROW LEVEL SECURITY;

ALTER TABLE person_initiative FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS space_isolation ON person_initiative;

CREATE POLICY space_isolation ON person_initiative FOR ALL
  USING (space_id = sys.current_space())
  WITH CHECK (space_id = sys.current_space());

DROP POLICY IF EXISTS audience ON person_initiative;

CREATE POLICY audience ON person_initiative AS RESTRICTIVE FOR ALL
  USING (audience_user_id IN (sys.everyone(), sys.current_user_id()))
  WITH CHECK (audience_user_id IN (sys.everyone(), sys.current_user_id()));

DROP POLICY IF EXISTS one_person ON person_initiative;

CREATE POLICY one_person ON person_initiative AS RESTRICTIVE FOR ALL
  USING (audience_user_id = sys.current_user_id())
  WITH CHECK (audience_user_id = sys.current_user_id());

GRANT SELECT, INSERT, UPDATE, DELETE ON person_initiative TO drover_app;

ALTER TABLE person_plans ENABLE ROW LEVEL SECURITY;

ALTER TABLE person_plans FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS space_isolation ON person_plans;

CREATE POLICY space_isolation ON person_plans FOR ALL
  USING (space_id = sys.current_space())
  WITH CHECK (space_id = sys.current_space());

DROP POLICY IF EXISTS audience ON person_plans;

CREATE POLICY audience ON person_plans AS RESTRICTIVE FOR ALL
  USING (audience_user_id IN (sys.everyone(), sys.current_user_id()))
  WITH CHECK (audience_user_id IN (sys.everyone(), sys.current_user_id()));

DROP POLICY IF EXISTS one_person ON person_plans;

CREATE POLICY one_person ON person_plans AS RESTRICTIVE FOR ALL
  USING (audience_user_id = sys.current_user_id())
  WITH CHECK (audience_user_id = sys.current_user_id());

GRANT SELECT, INSERT, UPDATE, DELETE ON person_plans TO drover_app;

GRANT SELECT (space_id, audience_user_id, lead_bot_id, level, paused_until, next_check_at, next_brief_at, next_outreach_at)
    ON person_initiative TO drover_system;

GRANT UPDATE (next_check_at, next_brief_at, next_outreach_at) ON person_initiative TO drover_system;

GRANT CREATE ON SCHEMA sys TO drover_system;

CREATE OR REPLACE FUNCTION sys.claim_due_initiative(at_time timestamp with time zone, claim_until timestamp with time zone, max_rows integer)
RETURNS TABLE (space_id uuid, bot_id uuid, audience_user_id uuid, brief_due boolean)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $function$
#variable_conflict use_column
BEGIN
  RETURN QUERY
  WITH picked AS (
    SELECT i.space_id AS picked_space, i.lead_bot_id AS picked_bot, i.audience_user_id AS picked_person,
           (i.next_brief_at IS NOT NULL AND i.next_brief_at <= at_time) AS picked_brief
    FROM public.person_initiative i
    WHERE i.level <> 'off'
      AND i.lead_bot_id IS NOT NULL
      AND (i.paused_until IS NULL OR i.paused_until <= at_time)
      AND (i.next_check_at <= at_time OR i.next_brief_at <= at_time)
      AND at_time BETWEEN now() - interval '1 hour' AND now() + interval '1 minute'
      AND claim_until >= at_time + interval '1 second'
      AND claim_until <= now() + interval '1 hour'
    ORDER BY least(i.next_check_at, i.next_brief_at), i.space_id, i.audience_user_id
    LIMIT greatest(max_rows, 0)
    FOR UPDATE OF i SKIP LOCKED),
  claimed AS (
    UPDATE public.person_initiative
    SET next_check_at = CASE WHEN person_initiative.next_check_at <= at_time THEN claim_until ELSE person_initiative.next_check_at END,
        next_brief_at = CASE WHEN person_initiative.next_brief_at <= at_time THEN claim_until ELSE person_initiative.next_brief_at END
    FROM picked
    WHERE person_initiative.space_id = picked.picked_space
      AND person_initiative.audience_user_id = picked.picked_person
    RETURNING picked.picked_space AS claimed_space, picked.picked_bot AS claimed_bot,
              picked.picked_person AS claimed_person, picked.picked_brief AS claimed_brief),
  logged AS (
    INSERT INTO sys.audit (function_name, caller, row_count)
    SELECT 'claim_due_initiative', session_user, count(*)::integer FROM claimed)
  SELECT claimed_space, claimed_bot, claimed_person, claimed_brief FROM claimed;
END;
$function$;

CREATE OR REPLACE FUNCTION sys.claim_due_outreach(at_time timestamp with time zone, claim_until timestamp with time zone, max_rows integer)
RETURNS TABLE (space_id uuid, bot_id uuid, audience_user_id uuid)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $function$
#variable_conflict use_column
BEGIN
  RETURN QUERY
  WITH picked AS (
    SELECT i.space_id AS picked_space, i.lead_bot_id AS picked_bot, i.audience_user_id AS picked_person
    FROM public.person_initiative i
    WHERE i.level <> 'off'
      AND i.lead_bot_id IS NOT NULL
      AND (i.paused_until IS NULL OR i.paused_until <= at_time)
      AND i.next_outreach_at <= at_time
      AND at_time BETWEEN now() - interval '1 hour' AND now() + interval '1 minute'
      AND claim_until >= at_time + interval '1 second'
      AND claim_until <= now() + interval '1 hour'
    ORDER BY i.next_outreach_at, i.space_id, i.audience_user_id
    LIMIT greatest(max_rows, 0)
    FOR UPDATE OF i SKIP LOCKED),
  claimed AS (
    UPDATE public.person_initiative
    SET next_outreach_at = claim_until
    FROM picked
    WHERE person_initiative.space_id = picked.picked_space
      AND person_initiative.audience_user_id = picked.picked_person
    RETURNING picked.picked_space AS claimed_space, picked.picked_bot AS claimed_bot,
              picked.picked_person AS claimed_person),
  logged AS (
    INSERT INTO sys.audit (function_name, caller, row_count)
    SELECT 'claim_due_outreach', session_user, count(*)::integer FROM claimed)
  SELECT claimed_space, claimed_bot, claimed_person FROM claimed;
END;
$function$;

REVOKE CREATE ON SCHEMA sys FROM drover_system;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261225130000_PersonInitiative')
    ON CONFLICT (migration_id) DO NOTHING;
