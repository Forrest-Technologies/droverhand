SET LOCAL lock_timeout = '750ms';
-- Regranting access must not revive an unanswered approval. These triggers run with the
-- caller's privileges and the same space isolation as every other run update.
CREATE OR REPLACE FUNCTION public.stop_board_work() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog, public, pg_temp AS $$
DECLARE principal uuid; target uuid;
BEGIN
    -- In spaces without a board, avoid taking a run lock on ordinary settings edits.
    IF NOT EXISTS (SELECT FROM projects WHERE space_id=sys.current_space() AND board_enabled) THEN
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

CREATE OR REPLACE TRIGGER stop_member_board_work AFTER DELETE ON memberships
    FOR EACH ROW EXECUTE FUNCTION public.stop_board_work();
CREATE OR REPLACE TRIGGER stop_bot_board_work AFTER UPDATE OF status ON bots
    FOR EACH ROW WHEN (OLD.status IS DISTINCT FROM NEW.status AND NEW.status <> 'active')
    EXECUTE FUNCTION public.stop_board_work();
CREATE OR REPLACE TRIGGER stop_edited_bot_board_work AFTER UPDATE OF parent_bot_id,instructions,ignores_space_instructions,model,model_connection_id ON bots
    FOR EACH ROW WHEN (OLD.parent_bot_id IS DISTINCT FROM NEW.parent_bot_id OR OLD.instructions IS DISTINCT FROM NEW.instructions
        OR OLD.ignores_space_instructions IS DISTINCT FROM NEW.ignores_space_instructions
        OR OLD.model IS DISTINCT FROM NEW.model OR OLD.model_connection_id IS DISTINCT FROM NEW.model_connection_id)
    EXECUTE FUNCTION public.stop_board_work();
CREATE OR REPLACE TRIGGER stop_instruction_board_work AFTER INSERT OR UPDATE OR DELETE ON space_instructions
    FOR EACH ROW EXECUTE FUNCTION public.stop_board_work();
CREATE OR REPLACE TRIGGER stop_space_board_work AFTER UPDATE OF settings ON spaces
    FOR EACH ROW WHEN (OLD.settings->'allow_project_boards' IS DISTINCT FROM NEW.settings->'allow_project_boards')
    EXECUTE FUNCTION public.stop_board_work();
CREATE OR REPLACE TRIGGER stop_grant_board_work AFTER DELETE ON tool_grants
    FOR EACH ROW EXECUTE FUNCTION public.stop_board_work();
CREATE OR REPLACE TRIGGER stop_changed_grant_board_work AFTER UPDATE OF effect,review_state ON tool_grants
    FOR EACH ROW WHEN (OLD.effect IS DISTINCT FROM NEW.effect OR OLD.review_state IS DISTINCT FROM NEW.review_state)
    EXECUTE FUNCTION public.stop_board_work();

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261226132000_BoardWorkGuards')
    ON CONFLICT (migration_id) DO NOTHING;
