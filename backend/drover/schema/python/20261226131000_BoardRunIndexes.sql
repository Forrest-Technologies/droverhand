DO $repair$
BEGIN
    SET LOCAL lock_timeout = '750ms';
    IF EXISTS (SELECT FROM pg_index WHERE indexrelid=to_regclass('public.one_board_attempt') AND NOT indisvalid) THEN
        DROP INDEX public.one_board_attempt;
    END IF;
END $repair$;

CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS one_board_attempt ON runs(space_id,board_project_id,board_number)
    WHERE board_number IS NOT NULL AND status IN ('queued','running','waiting');

DO $repair$
BEGIN
    SET LOCAL lock_timeout = '750ms';
    IF EXISTS (SELECT FROM pg_index WHERE indexrelid=to_regclass('public.board_run_history') AND NOT indisvalid) THEN
        DROP INDEX public.board_run_history;
    END IF;
END $repair$;

CREATE INDEX CONCURRENTLY IF NOT EXISTS board_run_history ON runs(space_id,board_project_id,board_number)
    WHERE board_project_id IS NOT NULL;

ALTER TABLE runs VALIDATE CONSTRAINT fk_runs_board_card;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261226131000_BoardRunIndexes')
    ON CONFLICT (migration_id) DO NOTHING;
