-- A skill is one standard SKILL.md, kept whole in document. Its name and description are
-- copies taken from the file on every save, for listing and lookup. A bot_skills row means the
-- skill is on for that bot. Every statement can run again.

CREATE TABLE IF NOT EXISTS skills (
    id uuid NOT NULL,
    space_id uuid NOT NULL,
    name character varying(64) NOT NULL,
    description character varying(1024) NOT NULL,
    document text NOT NULL,
    content_hash character varying(64) NOT NULL,
    source character varying(32) NOT NULL,
    trust character varying(32) NOT NULL,
    created_at timestamp with time zone NOT NULL DEFAULT (now()),
    updated_at timestamp with time zone NOT NULL DEFAULT (now()),
    CONSTRAINT pk_skills PRIMARY KEY (id),
    CONSTRAINT ak_skills_space_id_id UNIQUE (space_id, id),
    CONSTRAINT ak_skills_space_id_name UNIQUE (space_id, name),
    CONSTRAINT ck_skills_source CHECK (source IN ('person')),
    CONSTRAINT ck_skills_trust CHECK (trust IN ('trusted'))
);

ALTER TABLE skills ENABLE ROW LEVEL SECURITY;

ALTER TABLE skills FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS space_isolation ON skills;

CREATE POLICY space_isolation ON skills FOR ALL
  USING (space_id = sys.current_space())
  WITH CHECK (space_id = sys.current_space());

GRANT SELECT, INSERT, UPDATE, DELETE ON skills TO drover_app;

CREATE TABLE IF NOT EXISTS bot_skills (
    space_id uuid NOT NULL,
    bot_id uuid NOT NULL,
    skill_id uuid NOT NULL,
    CONSTRAINT pk_bot_skills PRIMARY KEY (space_id, bot_id, skill_id),
    CONSTRAINT fk_bot_skills_bots_space_id_bot_id FOREIGN KEY (space_id, bot_id) REFERENCES bots (space_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_bot_skills_skills_space_id_skill_id FOREIGN KEY (space_id, skill_id) REFERENCES skills (space_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_bot_skills_space_id_skill_id ON bot_skills (space_id, skill_id);

ALTER TABLE bot_skills ENABLE ROW LEVEL SECURITY;

ALTER TABLE bot_skills FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS space_isolation ON bot_skills;

CREATE POLICY space_isolation ON bot_skills FOR ALL
  USING (space_id = sys.current_space())
  WITH CHECK (space_id = sys.current_space());

GRANT SELECT, INSERT, UPDATE, DELETE ON bot_skills TO drover_app;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261222100000_Skills')
    ON CONFLICT (migration_id) DO NOTHING;
