-- A bot could save a due date in the year 1 for "no date", which no time zone west of UTC can show.
-- Such a date is cleared and the entry keeps everything else. The years are can_be_due's in
-- drover/awareness/items.py.
-- The owner runs this with no space set, so forced row security would hide every row from it.
ALTER TABLE person_plans NO FORCE ROW LEVEL SECURITY;
ALTER TABLE awareness_items NO FORCE ROW LEVEL SECURITY;

-- The look at the due time goes with it. One the lead asked for stays.
UPDATE awareness_items SET due_at = NULL,
    next_check_at = CASE WHEN check_reason IS NOT NULL THEN next_check_at END
  WHERE due_at < '1970-01-01Z' OR due_at >= '9999-01-01Z';

-- A stored date is ISO text, so its year is its first four digits. Anything else is left as it is.
UPDATE person_plans p SET content = fixed.content
  FROM (
    SELECT space_id, audience_user_id, jsonb_object_agg(list.key, CASE
        WHEN jsonb_typeof(list.value) = 'array' THEN (
          SELECT coalesce(jsonb_agg(CASE
              WHEN e.value ->> 'due' ~ '^\d{4}-' AND left(e.value ->> 'due', 4) NOT BETWEEN '1970' AND '9998'
              THEN e.value || '{"due":null}' ELSE e.value END ORDER BY e.ordinality), '[]')
          FROM jsonb_array_elements(CASE WHEN jsonb_typeof(list.value) = 'array' THEN list.value END)
            WITH ORDINALITY e)
        ELSE list.value END) AS content
    FROM person_plans CROSS JOIN LATERAL jsonb_each(person_plans.content) list
    GROUP BY space_id, audience_user_id) fixed
  WHERE p.space_id = fixed.space_id AND p.audience_user_id = fixed.audience_user_id
    AND p.content <> fixed.content;

ALTER TABLE awareness_items FORCE ROW LEVEL SECURITY;
ALTER TABLE person_plans FORCE ROW LEVEL SECURITY;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261227100000_PlanDueDates')
    ON CONFLICT (migration_id) DO NOTHING;
