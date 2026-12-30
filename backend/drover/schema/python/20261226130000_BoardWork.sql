SET LOCAL lock_timeout = '750ms';
ALTER TABLE runs ADD COLUMN IF NOT EXISTS board_reported boolean NOT NULL DEFAULT false;
-- An attempt is a private run. A deleted project must never turn one into a normal chat run.
ALTER TABLE runs ADD COLUMN IF NOT EXISTS board_project_id uuid;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS board_number integer;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS board_revision integer;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS board_retry smallint NOT NULL DEFAULT 0;
ALTER TABLE runs DROP CONSTRAINT IF EXISTS fk_runs_board_card;
ALTER TABLE runs ADD CONSTRAINT fk_runs_board_card
    FOREIGN KEY(space_id,board_project_id,board_number)
    REFERENCES board_cards(space_id,project_id,number) ON DELETE SET NULL (board_project_id) NOT VALID;
INSERT INTO sys.python_migrations (migration_id) VALUES ('20261226130000_BoardWork')
    ON CONFLICT (migration_id) DO NOTHING;
