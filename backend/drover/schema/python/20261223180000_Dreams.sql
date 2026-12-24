-- A bot tidies its notes and its plan at night (#1258). Each row is one night for one bot and one
-- person: what the bot was given, and the changes it proposes. Nothing in memories or bot_plans
-- changes until the row is applied. Every change holds the entries it takes away, so they can be put
-- back. thread_id is the hidden conversation the run worked in; it has no key, like
-- initiative_outreach.draft_thread_id. Every statement can run again.

CREATE TABLE IF NOT EXISTS dreams (
    id uuid NOT NULL,
    space_id uuid NOT NULL,
    audience_user_id uuid NOT NULL,
    bot_id uuid NOT NULL,
    thread_id uuid NOT NULL,
    status character varying(32) NOT NULL,
    tainted boolean NOT NULL DEFAULT false,
    seen jsonb,
    seen_at timestamp with time zone,
    changes jsonb NOT NULL DEFAULT ('[]'::jsonb),
    unchanged integer NOT NULL DEFAULT 0,
    plan_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL DEFAULT (now()),
    decided_at timestamp with time zone,
    CONSTRAINT pk_dreams PRIMARY KEY (id),
    CONSTRAINT ck_dreams_status CHECK (status IN ('dreaming', 'nothing', 'failed', 'waiting', 'applied', 'discarded', 'undone', 'closed')),
    CONSTRAINT ck_dreams_changes CHECK (jsonb_typeof(changes) = 'array' AND (status <> 'waiting' OR changes <> '[]'::jsonb)),
    CONSTRAINT ck_dreams_decided CHECK (status NOT IN ('applied', 'discarded', 'undone') OR decided_at IS NOT NULL),
    CONSTRAINT fk_dreams_bots_space_id_bot_id FOREIGN KEY (space_id, bot_id) REFERENCES bots (space_id, id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS ix_dreams_space_id_bot_id_audience_user_id_created_at ON dreams (space_id, bot_id, audience_user_id, created_at DESC);

CREATE INDEX IF NOT EXISTS ix_dreams_space_id_thread_id ON dreams (space_id, thread_id);

CREATE UNIQUE INDEX IF NOT EXISTS ux_dreams_waiting ON dreams (space_id, bot_id, audience_user_id) WHERE status = 'waiting';

ALTER TABLE dreams ENABLE ROW LEVEL SECURITY;

ALTER TABLE dreams FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS space_isolation ON dreams;

CREATE POLICY space_isolation ON dreams FOR ALL
  USING (space_id = sys.current_space())
  WITH CHECK (space_id = sys.current_space());

DROP POLICY IF EXISTS audience ON dreams;

CREATE POLICY audience ON dreams AS RESTRICTIVE FOR ALL
  USING (audience_user_id IN (sys.everyone(), sys.current_user_id()))
  WITH CHECK (audience_user_id IN (sys.everyone(), sys.current_user_id()));

DROP POLICY IF EXISTS one_person ON dreams;

CREATE POLICY one_person ON dreams AS RESTRICTIVE FOR ALL
  USING (audience_user_id = sys.current_user_id())
  WITH CHECK (audience_user_id = sys.current_user_id());

GRANT SELECT, INSERT, UPDATE, DELETE ON dreams TO drover_app;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261223180000_Dreams')
    ON CONFLICT (migration_id) DO NOTHING;
