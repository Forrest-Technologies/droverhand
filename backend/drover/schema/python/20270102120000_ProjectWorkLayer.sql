SET LOCAL lock_timeout = '750ms';

-- The owner runs with no space set. Forced row security would hide every tenant row.
ALTER TABLE projects NO FORCE ROW LEVEL SECURITY;
ALTER TABLE board_cards NO FORCE ROW LEVEL SECURITY;
ALTER TABLE board_comments NO FORCE ROW LEVEL SECURITY;
ALTER TABLE board_links NO FORCE ROW LEVEL SECURITY;
ALTER TABLE files NO FORCE ROW LEVEL SECURITY;
ALTER TABLE threads NO FORCE ROW LEVEL SECURITY;
ALTER TABLE memberships NO FORCE ROW LEVEL SECURITY;
ALTER TABLE audit_log NO FORCE ROW LEVEL SECURITY;
ALTER TABLE board_events NO FORCE ROW LEVEL SECURITY;
ALTER TABLE board_sources NO FORCE ROW LEVEL SECURITY;
ALTER TABLE runs NO FORCE ROW LEVEL SECURITY;
ALTER TABLE bots NO FORCE ROW LEVEL SECURITY;

ALTER TABLE projects ADD COLUMN IF NOT EXISTS closed_at timestamptz;
ALTER TABLE projects ADD COLUMN IF NOT EXISTS last_moved_at timestamptz;

ALTER TABLE board_cards ADD COLUMN IF NOT EXISTS resume_stage text;
ALTER TABLE board_cards ADD COLUMN IF NOT EXISTS needs_review boolean NOT NULL DEFAULT false;
ALTER TABLE board_cards ADD COLUMN IF NOT EXISTS review_user_id uuid;
ALTER TABLE board_cards ADD COLUMN IF NOT EXISTS review_requested_at timestamptz;
ALTER TABLE board_cards ADD COLUMN IF NOT EXISTS review_requested_by uuid;
ALTER TABLE board_cards ADD COLUMN IF NOT EXISTS assignee_unavailable boolean NOT NULL DEFAULT false;
ALTER TABLE board_events ADD COLUMN IF NOT EXISTS confirmed_by uuid;
ALTER TABLE board_sources ADD COLUMN IF NOT EXISTS automation_enabled boolean NOT NULL DEFAULT true;

UPDATE board_sources b SET automation_enabled = false
FROM projects p
WHERE p.space_id = b.space_id AND p.id = b.project_id
  AND (p.board_enabled IS FALSE OR p.closed_at IS NOT NULL);

DO $drop$
DECLARE item record;
BEGIN
    FOR item IN
        SELECT c.conname, pg_get_constraintdef(c.oid) AS def
        FROM pg_constraint c
        WHERE c.conrelid = 'public.board_cards'::regclass AND c.contype = 'c'
    LOOP
        IF item.def LIKE '%number > 0%' OR item.def LIKE '%num_nonnulls(member_id, bot_id)%'
           OR item.def LIKE '%num_nonnulls(member_id,bot_id)%' THEN
            CONTINUE;
        END IF;
        IF item.def LIKE '%stage%' OR item.def LIKE '%blocked%' OR item.def LIKE '%summary%'
           OR item.def LIKE '%resume_stage%' OR item.def LIKE '%needs_review%'
           OR item.def LIKE '%review_user_id%' THEN
            EXECUTE format('ALTER TABLE board_cards DROP CONSTRAINT IF EXISTS %I', item.conname);
        END IF;
    END LOOP;
END
$drop$;

-- Rewrite only rows that still use the old stage names.
UPDATE board_cards SET
    resume_stage = CASE
        WHEN stage IN ('backlog','ready') AND blocked <> '' THEN 'planned'
        WHEN stage IN ('working','review') AND blocked <> '' THEN 'working'
        ELSE NULL END,
    stage = CASE
        WHEN stage IN ('backlog','ready') AND blocked <> '' THEN 'blocked'
        WHEN stage IN ('backlog','ready') THEN 'planned'
        WHEN stage IN ('working','review') AND blocked <> '' THEN 'blocked'
        WHEN stage = 'review' THEN 'working'
        WHEN stage = 'done' THEN 'complete'
        ELSE stage END,
    needs_review = CASE WHEN stage = 'review' AND blocked = '' THEN true
        WHEN stage = 'review' THEN true ELSE needs_review END,
    review_requested_at = CASE WHEN stage = 'review' THEN updated_at ELSE review_requested_at END,
    summary = CASE WHEN stage = 'dropped' THEN '' ELSE summary END,
    blocked = CASE WHEN stage IN ('done','dropped') THEN '' ELSE blocked END
WHERE stage IN ('backlog','ready','working','review','done','dropped')
  AND (
    stage IN ('backlog','ready','review','done')
    OR (stage IN ('working','dropped') AND blocked <> '')
    OR (stage = 'dropped' AND (summary <> '' OR needs_review OR review_user_id IS NOT NULL
        OR resume_stage IS NOT NULL))
  );

UPDATE board_cards SET
    blocked = '',
    resume_stage = NULL,
    needs_review = false,
    review_user_id = NULL,
    review_requested_at = NULL,
    review_requested_by = NULL,
    summary = CASE WHEN stage = 'dropped' THEN '' ELSE summary END
WHERE stage IN ('complete','dropped');

UPDATE board_cards c SET
    review_user_id = coalesce(
        (SELECT r.principal_user_id FROM runs r
          JOIN memberships m ON m.space_id = r.space_id AND m.user_id = r.principal_user_id
         WHERE r.space_id = c.space_id AND r.board_project_id = c.project_id
           AND r.board_number = c.number
         ORDER BY r.id DESC LIMIT 1),
        (SELECT m.author FROM board_comments m
          JOIN memberships s ON s.space_id = m.space_id AND s.user_id = m.author
         WHERE m.space_id = c.space_id AND m.project_id = c.project_id AND m.number = c.number
         ORDER BY m.created_at DESC, m.id DESC LIMIT 1),
        (SELECT c.creator FROM memberships m
         WHERE m.space_id = c.space_id AND m.user_id = c.creator
           AND c.creator <> sys.everyone()),
        (SELECT a.actor_id FROM audit_log a
          JOIN memberships m ON m.space_id = a.space_id AND m.user_id = a.actor_id
         WHERE a.space_id = c.space_id AND a.action = 'project.created'
           AND a.target_id = c.project_id
         ORDER BY a.created_at, a.id LIMIT 1),
        (SELECT m.user_id FROM memberships m
         WHERE m.space_id = c.space_id AND m.role = 'owner'
         ORDER BY m.id LIMIT 1),
        (SELECT m.user_id FROM memberships m
         WHERE m.space_id = c.space_id
         ORDER BY CASE m.role WHEN 'admin' THEN 0 ELSE 1 END, m.id LIMIT 1)
    ),
    review_requested_by = c.review_requested_by
WHERE c.needs_review AND c.review_user_id IS NULL;

UPDATE board_cards SET
    review_requested_by = coalesce(review_requested_by, review_user_id)
WHERE needs_review AND review_user_id IS NOT NULL AND review_requested_by IS NULL;

UPDATE board_cards SET needs_review = false, review_requested_at = NULL, review_requested_by = NULL
WHERE needs_review AND review_user_id IS NULL;

UPDATE board_cards SET
    resume_stage = CASE
        WHEN stage = 'blocked' AND resume_stage IS NULL AND blocked <> '' THEN 'planned'
        ELSE resume_stage END,
    blocked = CASE WHEN stage = 'blocked' AND blocked = '' THEN 'Blocked' ELSE blocked END
WHERE stage = 'blocked';

UPDATE board_cards SET stage = 'blocked', resume_stage = coalesce(resume_stage, 'planned')
WHERE blocked <> '' AND stage NOT IN ('blocked','complete','dropped');

ALTER TABLE board_cards ALTER COLUMN stage SET DEFAULT 'planned';

ALTER TABLE board_cards DROP CONSTRAINT IF EXISTS board_cards_stage;
ALTER TABLE board_cards ADD CONSTRAINT board_cards_stage
    CHECK (stage IN ('planned','working','blocked','complete','dropped'));
ALTER TABLE board_cards DROP CONSTRAINT IF EXISTS board_cards_blocked;
ALTER TABLE board_cards ADD CONSTRAINT board_cards_blocked
    CHECK ((stage = 'blocked') = (blocked <> ''));
ALTER TABLE board_cards DROP CONSTRAINT IF EXISTS board_cards_resume;
ALTER TABLE board_cards ADD CONSTRAINT board_cards_resume
    CHECK ((stage = 'blocked') = (resume_stage IS NOT NULL));
ALTER TABLE board_cards DROP CONSTRAINT IF EXISTS board_cards_resume_stage;
ALTER TABLE board_cards ADD CONSTRAINT board_cards_resume_stage
    CHECK (resume_stage IS NULL OR resume_stage IN ('planned','working'));
ALTER TABLE board_cards DROP CONSTRAINT IF EXISTS board_cards_summary;
ALTER TABLE board_cards ADD CONSTRAINT board_cards_summary
    CHECK ((stage = 'complete') = (summary <> ''));
ALTER TABLE board_cards DROP CONSTRAINT IF EXISTS board_cards_review;
ALTER TABLE board_cards ADD CONSTRAINT board_cards_review
    CHECK (needs_review = (review_user_id IS NOT NULL));
ALTER TABLE board_cards DROP CONSTRAINT IF EXISTS board_cards_history;
ALTER TABLE board_cards ADD CONSTRAINT board_cards_history
    CHECK (stage NOT IN ('complete','dropped') OR (
        blocked = '' AND resume_stage IS NULL AND NOT needs_review AND review_user_id IS NULL));

UPDATE projects p SET last_moved_at = greatest(
    p.created_at,
    coalesce((SELECT max(c.updated_at) FROM board_cards c
              WHERE c.space_id = p.space_id AND c.project_id = p.id), p.created_at),
    coalesce((SELECT max(m.created_at) FROM board_comments m
              WHERE m.space_id = p.space_id AND m.project_id = p.id), p.created_at),
    coalesce((SELECT max(f.created_at) FROM files f
              WHERE f.space_id = p.space_id AND f.project_id = p.id), p.created_at),
    coalesce((SELECT max(t.last_activity_at) FROM threads t
              WHERE t.space_id = p.space_id AND t.project_id = p.id
                AND t.audience_user_id = sys.everyone()), p.created_at)
)
WHERE p.last_moved_at IS NULL;

ALTER TABLE projects ALTER COLUMN last_moved_at SET DEFAULT now();
ALTER TABLE projects ALTER COLUMN last_moved_at SET NOT NULL;

CREATE OR REPLACE FUNCTION public.stop_board_work() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog, public, pg_temp AS $$
DECLARE principal uuid; target uuid;
BEGIN
    IF NOT EXISTS (SELECT FROM runs WHERE space_id=sys.current_space() AND board_number IS NOT NULL
                 AND status IN ('queued','running','waiting') AND cancel_requested_at IS NULL)
     AND NOT EXISTS (SELECT FROM board_cards WHERE space_id=sys.current_space()
                     AND stage IN ('planned','working'))
     AND NOT EXISTS (SELECT FROM board_sources WHERE space_id=sys.current_space()
                     AND review_bot IS NOT NULL) THEN
        RETURN NULL;
    END IF;
    IF TG_TABLE_NAME='memberships' THEN
        principal := OLD.user_id;
    ELSIF TG_TABLE_NAME='bots' THEN
        target := OLD.id;
    ELSIF TG_TABLE_NAME='tool_grants' THEN
        IF NOT EXISTS (SELECT FROM tools WHERE id=OLD.tool_id AND source_kind='builtin'
                        AND name IN ('board.read','board.report','board.plan')) THEN
            RETURN NULL;
        END IF;
        target := OLD.bot_id;
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(sys.current_space()::text, 2176));
    UPDATE runs r SET cancel_requested_at=now()
    WHERE r.space_id=sys.current_space() AND r.board_number IS NOT NULL
      AND r.status IN ('queued','running','waiting') AND r.cancel_requested_at IS NULL
      AND (principal IS NULL OR r.principal_user_id=principal)
      AND (target IS NULL OR r.bot_id=target OR EXISTS (
          SELECT FROM bot_ancestors a WHERE a.ancestor_bot_id=target AND a.descendant_bot_id=r.bot_id));
    RETURN NULL;
END;
$$;
REVOKE ALL ON FUNCTION public.stop_board_work() FROM PUBLIC;

CREATE OR REPLACE FUNCTION public.mark_departed_board_assignee() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog, public, pg_temp AS $$
BEGIN
    UPDATE board_cards SET assignee_unavailable=true
    WHERE space_id=sys.current_space() AND member_id=OLD.id
      AND stage NOT IN ('complete','dropped');
    RETURN OLD;
END;
$$;
REVOKE ALL ON FUNCTION public.mark_departed_board_assignee() FROM PUBLIC;
DROP TRIGGER IF EXISTS mark_departed_board_assignee ON memberships;
CREATE TRIGGER mark_departed_board_assignee BEFORE DELETE ON memberships
    FOR EACH ROW EXECUTE FUNCTION public.mark_departed_board_assignee();

CREATE TABLE IF NOT EXISTS work_captures (
    space_id uuid NOT NULL,
    id uuid NOT NULL,
    audience_user_id uuid NOT NULL CHECK (audience_user_id <> sys.everyone()),
    body varchar(4000) NOT NULL CHECK (btrim(body) <> ''),
    source text NOT NULL DEFAULT 'desk' CHECK (source IN ('desk','chat','brief')),
    source_ref uuid,
    is_idea boolean NOT NULL DEFAULT false,
    shaped_project_id uuid,
    filed_at timestamptz,
    filed_space_id uuid,
    filed_project_id uuid,
    filed_number integer CHECK (filed_number IS NULL OR filed_number > 0),
    filed_request_id uuid,
    discarded_at timestamptz,
    request_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (space_id, id),
    UNIQUE (space_id, audience_user_id, request_id),
    FOREIGN KEY (space_id, shaped_project_id) REFERENCES projects(space_id, id)
        ON DELETE SET NULL (shaped_project_id),
    CHECK (num_nonnulls(filed_at, filed_space_id, filed_project_id, filed_number, filed_request_id) IN (0, 5)),
    CHECK (filed_at IS NULL OR discarded_at IS NULL)
);

ALTER TABLE work_captures ENABLE ROW LEVEL SECURITY;
ALTER TABLE work_captures FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS space_isolation ON work_captures;
CREATE POLICY space_isolation ON work_captures FOR ALL
    USING (space_id = sys.current_space())
    WITH CHECK (space_id = sys.current_space());
DROP POLICY IF EXISTS audience ON work_captures;
CREATE POLICY audience ON work_captures AS RESTRICTIVE FOR ALL
    USING (audience_user_id IN (sys.everyone(), sys.current_user_id()))
    WITH CHECK (audience_user_id IN (sys.everyone(), sys.current_user_id()));
DROP POLICY IF EXISTS one_person ON work_captures;
CREATE POLICY one_person ON work_captures AS RESTRICTIVE FOR ALL
    USING (audience_user_id = sys.current_user_id())
    WITH CHECK (audience_user_id = sys.current_user_id());
GRANT SELECT, INSERT, UPDATE, DELETE ON work_captures TO drover_app;
CREATE INDEX IF NOT EXISTS ix_work_captures_open
    ON work_captures (space_id, audience_user_id, created_at DESC, id DESC)
    WHERE filed_at IS NULL AND discarded_at IS NULL;

ALTER TABLE projects FORCE ROW LEVEL SECURITY;
ALTER TABLE board_cards FORCE ROW LEVEL SECURITY;
ALTER TABLE board_comments FORCE ROW LEVEL SECURITY;
ALTER TABLE board_links FORCE ROW LEVEL SECURITY;
ALTER TABLE files FORCE ROW LEVEL SECURITY;
ALTER TABLE threads FORCE ROW LEVEL SECURITY;
ALTER TABLE memberships FORCE ROW LEVEL SECURITY;
ALTER TABLE audit_log FORCE ROW LEVEL SECURITY;
ALTER TABLE board_events FORCE ROW LEVEL SECURITY;
ALTER TABLE board_sources FORCE ROW LEVEL SECURITY;
ALTER TABLE runs FORCE ROW LEVEL SECURITY;
ALTER TABLE bots FORCE ROW LEVEL SECURITY;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20270102120000_ProjectWorkLayer')
    ON CONFLICT (migration_id) DO NOTHING;
