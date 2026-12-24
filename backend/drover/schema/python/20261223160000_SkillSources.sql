-- A skill may now come from a bot's proposal or from outside the space. Text a person did not
-- write is untrusted, and the check below keeps it so. Files beside a SKILL.md are one stored
-- archive, listed in content_files. content_file_id has no foreign key, as with every other id
-- of a file: a key to a table with an audience would need one here. Every statement can run again.

ALTER TABLE skills
  ADD COLUMN IF NOT EXISTS content_file_id uuid,
  ADD COLUMN IF NOT EXISTS content_files jsonb NOT NULL DEFAULT ('[]'::jsonb),
  ADD COLUMN IF NOT EXISTS needs character varying(64)[] NOT NULL DEFAULT ('{}'),
  ADD COLUMN IF NOT EXISTS origin character varying(500),
  ADD COLUMN IF NOT EXISTS origin_url character varying(2000),
  ADD COLUMN IF NOT EXISTS origin_commit character varying(64),
  ADD COLUMN IF NOT EXISTS proposed_by_bot_id uuid,
  ADD COLUMN IF NOT EXISTS approved_by_user_id uuid,
  ADD COLUMN IF NOT EXISTS approved_at timestamp with time zone;

ALTER TABLE skills DROP CONSTRAINT IF EXISTS ck_skills_source;

ALTER TABLE skills ADD CONSTRAINT ck_skills_source CHECK (source IN ('person', 'bot', 'import'));

ALTER TABLE skills DROP CONSTRAINT IF EXISTS ck_skills_trust;

ALTER TABLE skills ADD CONSTRAINT ck_skills_trust CHECK (trust IN ('trusted', 'untrusted'));

ALTER TABLE skills DROP CONSTRAINT IF EXISTS ck_skills_trusted_source;

ALTER TABLE skills ADD CONSTRAINT ck_skills_trusted_source CHECK (trust = 'untrusted' OR source = 'person');

ALTER TABLE skills DROP CONSTRAINT IF EXISTS ck_skills_origin;

ALTER TABLE skills ADD CONSTRAINT ck_skills_origin CHECK ((source = 'import') = (origin IS NOT NULL));

ALTER TABLE skills DROP CONSTRAINT IF EXISTS ck_skills_content_files;

ALTER TABLE skills ADD CONSTRAINT ck_skills_content_files CHECK ((content_file_id IS NULL) = (content_files = '[]'::jsonb));

ALTER TABLE skills DROP CONSTRAINT IF EXISTS fk_skills_bots_space_id_proposed_by_bot_id;

ALTER TABLE skills ADD CONSTRAINT fk_skills_bots_space_id_proposed_by_bot_id FOREIGN KEY (space_id, proposed_by_bot_id) REFERENCES bots (space_id, id) ON DELETE RESTRICT;

ALTER TABLE skills DROP CONSTRAINT IF EXISTS fk_skills_users_approved_by_user_id;

ALTER TABLE skills ADD CONSTRAINT fk_skills_users_approved_by_user_id FOREIGN KEY (approved_by_user_id) REFERENCES users (id) ON DELETE RESTRICT;

CREATE INDEX IF NOT EXISTS ix_skills_space_id_proposed_by_bot_id ON skills (space_id, proposed_by_bot_id);

CREATE INDEX IF NOT EXISTS ix_skills_approved_by_user_id ON skills (approved_by_user_id);

-- The hash now covers every path with its bytes, so one SKILL.md is a folder of one file.
ALTER TABLE skills NO FORCE ROW LEVEL SECURITY;

UPDATE skills SET content_hash = encode(sha256(convert_to(
    encode(sha256(convert_to(document, 'UTF8')), 'hex') || '  SKILL.md' || chr(10), 'UTF8')), 'hex')
  WHERE content_file_id IS NULL;

ALTER TABLE skills FORCE ROW LEVEL SECURITY;

-- A skill's archive belongs to no conversation, project or bot. Its bytes leave the disk too.
DROP TRIGGER IF EXISTS trg_files_queue_upload_deletion ON public.files;

CREATE TRIGGER trg_files_queue_upload_deletion
  AFTER DELETE ON public.files
  FOR EACH ROW
  WHEN (OLD.project_id IS NULL)
  EXECUTE FUNCTION sys.queue_upload_deletion();

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261223160000_SkillSources')
    ON CONFLICT (migration_id) DO NOTHING;
