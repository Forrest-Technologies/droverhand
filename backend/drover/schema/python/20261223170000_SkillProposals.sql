-- After a conversation goes quiet its bot may review it (#1300). The review is a hidden conversation
-- of its own, tied to the one it reads: reviews_thread_id, and the position of the last message it
-- covers. What it proposes waits in skill_proposals for a person. At most one waits in a
-- conversation. Every statement can run again.

ALTER TABLE threads
  ADD COLUMN IF NOT EXISTS reviews_thread_id uuid,
  ADD COLUMN IF NOT EXISTS reviews_through_position integer;

ALTER TABLE threads DROP CONSTRAINT IF EXISTS ck_threads_reviews;

ALTER TABLE threads ADD CONSTRAINT ck_threads_reviews CHECK (
  (reviews_thread_id IS NULL) = (reviews_through_position IS NULL)
  AND (reviews_thread_id IS NULL OR origin = 'initiative'));

ALTER TABLE threads DROP CONSTRAINT IF EXISTS fk_threads_threads_reviews_thread_id;

ALTER TABLE threads ADD CONSTRAINT fk_threads_threads_reviews_thread_id
  FOREIGN KEY (space_id, reviews_thread_id, audience_user_id)
  REFERENCES threads (space_id, id, audience_user_id) ON UPDATE CASCADE ON DELETE RESTRICT;

CREATE INDEX IF NOT EXISTS ix_threads_space_id_reviews_thread_id ON threads (space_id, reviews_thread_id, audience_user_id)
  WHERE reviews_thread_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS skill_proposals (
    id uuid NOT NULL,
    space_id uuid NOT NULL,
    audience_user_id uuid NOT NULL,
    thread_id uuid NOT NULL,
    bot_id uuid NOT NULL,
    run_id uuid NOT NULL,
    skill_id uuid,
    kind character varying(32) NOT NULL,
    status character varying(32) NOT NULL,
    what character varying(200),
    name character varying(64),
    description character varying(1024),
    steps text,
    message_ids uuid[] NOT NULL,
    before_document text,
    before_trust character varying(32),
    before_hash character varying(64),
    applied_hash character varying(64),
    decided_by_user_id uuid,
    created_at timestamp with time zone NOT NULL DEFAULT (now()),
    decided_at timestamp with time zone,
    CONSTRAINT pk_skill_proposals PRIMARY KEY (id),
    CONSTRAINT ck_skill_proposals_kind CHECK (kind IN ('change', 'new', 'problem')),
    CONSTRAINT ck_skill_proposals_status CHECK (status IN ('waiting', 'applied', 'discarded', 'undone', 'closed')),
    CONSTRAINT ck_skill_proposals_messages CHECK (cardinality(message_ids) > 0),
    CONSTRAINT ck_skill_proposals_values CHECK (
        CASE WHEN kind = 'problem' THEN num_nonnulls(what, name, description, steps) = 0
             ELSE num_nulls(what, name, description, steps) = 0 END),
    CONSTRAINT ck_skill_proposals_before CHECK (
        num_nonnulls(before_document, before_trust, before_hash) = CASE WHEN kind = 'new' THEN 0 ELSE 3 END),
    CONSTRAINT ck_skill_proposals_applied CHECK ((applied_hash IS NOT NULL) = (status IN ('applied', 'undone'))),
    CONSTRAINT fk_skill_proposals_threads_thread_id_audience_user_id FOREIGN KEY (space_id, thread_id, audience_user_id) REFERENCES threads (space_id, id, audience_user_id) ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT fk_skill_proposals_bots_space_id_bot_id FOREIGN KEY (space_id, bot_id) REFERENCES bots (space_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_skill_proposals_runs_space_id_run_id FOREIGN KEY (space_id, run_id) REFERENCES runs (space_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_skill_proposals_skills_space_id_skill_id FOREIGN KEY (space_id, skill_id) REFERENCES skills (space_id, id) ON DELETE SET NULL (skill_id),
    CONSTRAINT fk_skill_proposals_users_decided_by_user_id FOREIGN KEY (decided_by_user_id) REFERENCES users (id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS ix_skill_proposals_space_id_thread_id_audience_user_id ON skill_proposals (space_id, thread_id, audience_user_id);

CREATE INDEX IF NOT EXISTS ix_skill_proposals_space_id_bot_id ON skill_proposals (space_id, bot_id);

CREATE INDEX IF NOT EXISTS ix_skill_proposals_space_id_run_id ON skill_proposals (space_id, run_id);

CREATE INDEX IF NOT EXISTS ix_skill_proposals_space_id_skill_id ON skill_proposals (space_id, skill_id);

CREATE INDEX IF NOT EXISTS ix_skill_proposals_decided_by_user_id ON skill_proposals (decided_by_user_id);

CREATE UNIQUE INDEX IF NOT EXISTS ux_skill_proposals_waiting_thread ON skill_proposals (space_id, thread_id) WHERE status = 'waiting';

ALTER TABLE skill_proposals ENABLE ROW LEVEL SECURITY;

ALTER TABLE skill_proposals FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS space_isolation ON skill_proposals;

CREATE POLICY space_isolation ON skill_proposals FOR ALL
  USING (space_id = sys.current_space())
  WITH CHECK (space_id = sys.current_space());

DROP POLICY IF EXISTS audience ON skill_proposals;

CREATE POLICY audience ON skill_proposals AS RESTRICTIVE FOR ALL
  USING (audience_user_id IN (sys.everyone(), sys.current_user_id()))
  WITH CHECK (audience_user_id IN (sys.everyone(), sys.current_user_id()));

GRANT SELECT, INSERT, UPDATE, DELETE ON skill_proposals TO drover_app;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261223170000_SkillProposals')
    ON CONFLICT (migration_id) DO NOTHING;
