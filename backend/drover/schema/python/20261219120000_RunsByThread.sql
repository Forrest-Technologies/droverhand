-- The thread list reads runs by thread three times per thread; with no index on thread_id each
-- read scanned the space's runs. EXPLAIN ANALYZE, 1.28M runs, 260k in the listing space, 2,000
-- threads, JIT off: owner list 37-44 s to 148-178 ms, bot list 7.5-8.5 s to 26 ms. Built
-- concurrently, so run writes are never blocked. Each statement runs on its own, outside a
-- transaction, and each can run again: a build that was interrupted leaves an invalid index,
-- which is dropped and built again; a valid one, made here or by a later Drover.Data
-- migration, is kept.
DO $RunsByThread$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_index i
                WHERE i.indexrelid = to_regclass('public.ix_runs_space_id_thread_id')
                  AND NOT i.indisvalid) THEN
        DROP INDEX public.ix_runs_space_id_thread_id;
    END IF;
END $RunsByThread$;

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_runs_space_id_thread_id ON runs (space_id, thread_id);

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261219120000_RunsByThread')
    ON CONFLICT (migration_id) DO NOTHING;
