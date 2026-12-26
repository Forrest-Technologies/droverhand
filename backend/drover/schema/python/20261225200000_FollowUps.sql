-- What is open for a person is raised once, and again only when its evidence or due time changed
-- (#2095). changed_at is when either last did, and raised_at when the person was last told, by
-- whichever bot led then. A message a bot sent on its own names the matter it is about.
-- Every statement can run again.

ALTER TABLE awareness_items ADD COLUMN IF NOT EXISTS changed_at timestamp with time zone NOT NULL DEFAULT (now());

ALTER TABLE awareness_items ADD COLUMN IF NOT EXISTS raised_at timestamp with time zone;

-- "Was something already made of this source?" is asked before every new entry.
CREATE INDEX IF NOT EXISTS ix_awareness_items_evidence ON awareness_items USING gin (evidence jsonb_path_ops);

ALTER TABLE initiative_outreach ADD COLUMN IF NOT EXISTS item_id uuid;

ALTER TABLE initiative_outreach DROP CONSTRAINT IF EXISTS fk_initiative_outreach_awareness_items_space_id_item_id_audien;

ALTER TABLE initiative_outreach ADD CONSTRAINT fk_initiative_outreach_awareness_items_space_id_item_id_audien
    FOREIGN KEY (space_id, item_id, audience_user_id) REFERENCES awareness_items (space_id, id, audience_user_id) ON DELETE SET NULL (item_id);

CREATE INDEX IF NOT EXISTS ix_initiative_outreach_space_id_item_id ON initiative_outreach (space_id, item_id, audience_user_id);

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261225200000_FollowUps')
    ON CONFLICT (migration_id) DO NOTHING;
