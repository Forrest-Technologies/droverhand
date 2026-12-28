SET LOCAL lock_timeout = '750ms';
ALTER TABLE runs ADD COLUMN IF NOT EXISTS board_review boolean NOT NULL DEFAULT false;
ALTER TABLE board_sources ADD COLUMN IF NOT EXISTS review_member uuid;
ALTER TABLE board_sources ADD COLUMN IF NOT EXISTS review_bot uuid;
ALTER TABLE board_sources DROP CONSTRAINT IF EXISTS board_review_member;
ALTER TABLE board_sources ADD CONSTRAINT board_review_member FOREIGN KEY(space_id,review_member)
    REFERENCES memberships(space_id,id) ON DELETE SET NULL (review_member);
ALTER TABLE board_sources DROP CONSTRAINT IF EXISTS board_review_bot;
ALTER TABLE board_sources ADD CONSTRAINT board_review_bot FOREIGN KEY(space_id,review_bot)
    REFERENCES bots(space_id,id) ON DELETE SET NULL (review_bot);
ALTER TABLE board_events ADD COLUMN IF NOT EXISTS review_number integer;
CREATE UNIQUE INDEX IF NOT EXISTS board_review_once ON board_events(space_id,source_id,object_key)
    WHERE review_number IS NOT NULL;

-- Losing a grant or administrator role permanently withdraws the opt-in. The invoker
-- and the normal tenant policies apply to every row touched by these triggers.
CREATE OR REPLACE FUNCTION public.withdraw_board_review() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog, public, pg_temp AS $$
BEGIN
    IF TG_TABLE_NAME<>'board_sources' AND NOT EXISTS (SELECT FROM board_sources) THEN
        RETURN NULL;
    END IF;
    IF TG_TABLE_NAME='board_sources' THEN
        UPDATE runs r SET cancel_requested_at=now()
        WHERE r.board_review AND r.board_project_id=OLD.project_id
          AND r.status IN ('queued','running','waiting') AND r.cancel_requested_at IS NULL
          AND EXISTS (SELECT FROM board_events e WHERE e.source_id=OLD.id AND e.review_number=r.board_number);
        IF TG_OP='DELETE' THEN RETURN OLD; END IF;
        NEW.review_member := NULL; NEW.review_bot := NULL;
        RETURN NEW;
    ELSIF TG_TABLE_NAME='git_access' THEN
        UPDATE board_sources SET review_bot=NULL,review_member=NULL
        WHERE account_id=OLD.git_account_id AND review_bot=OLD.bot_id
          AND (TG_OP='DELETE' OR (cardinality(NEW.repositories)>0
              AND NOT lower(split_part(name,'/',2))=ANY(NEW.repositories)));
    ELSIF TG_TABLE_NAME='memberships' THEN
        UPDATE board_sources SET review_bot=NULL,review_member=NULL WHERE review_member=OLD.id;
    ELSIF TG_TABLE_NAME='projects' THEN
        UPDATE board_sources SET review_bot=NULL,review_member=NULL
        WHERE project_id=OLD.id AND review_bot IS NOT NULL AND (OLD.instructions IS DISTINCT FROM NEW.instructions OR (cardinality(NEW.bot_ids)>0 AND NOT review_bot=ANY(NEW.bot_ids)));
    ELSIF TG_TABLE_NAME='bots' THEN
        UPDATE board_sources SET review_bot=NULL,review_member=NULL WHERE review_bot=OLD.id;
    ELSIF TG_TABLE_NAME='tool_grants' THEN
        IF EXISTS (SELECT FROM tools WHERE id=OLD.tool_id AND source_kind='builtin' AND name IN ('board.read','board.report')) THEN
            UPDATE board_sources b SET review_bot=NULL,review_member=NULL
            WHERE b.review_bot=OLD.bot_id OR EXISTS (SELECT FROM bot_ancestors a
                WHERE a.ancestor_bot_id=OLD.bot_id AND a.descendant_bot_id=b.review_bot);
        END IF;
    ELSIF TG_TABLE_NAME='space_instructions' THEN
        UPDATE board_sources SET review_bot=NULL,review_member=NULL WHERE review_bot IS NOT NULL;
    ELSIF TG_TABLE_NAME='spaces' THEN
        UPDATE board_sources SET review_bot=NULL,review_member=NULL,finish_merge=false WHERE space_id=OLD.id;
        UPDATE board_events SET confirmed=false WHERE space_id=OLD.id AND confirmed;
    END IF;
    RETURN NULL;
END;
$$;
REVOKE ALL ON FUNCTION public.withdraw_board_review() FROM PUBLIC;
CREATE OR REPLACE TRIGGER withdraw_source_review BEFORE DELETE OR UPDATE OF review_member,review_bot ON board_sources
    FOR EACH ROW WHEN (OLD.review_bot IS NOT NULL) EXECUTE FUNCTION public.withdraw_board_review();
CREATE OR REPLACE TRIGGER withdraw_access_review AFTER DELETE OR UPDATE ON git_access
    FOR EACH ROW EXECUTE FUNCTION public.withdraw_board_review();
CREATE OR REPLACE TRIGGER withdraw_member_review AFTER UPDATE OF role ON memberships
    FOR EACH ROW WHEN (NEW.role NOT IN ('owner','admin')) EXECUTE FUNCTION public.withdraw_board_review();
CREATE OR REPLACE TRIGGER withdraw_project_review AFTER UPDATE OF bot_ids,instructions ON projects
    FOR EACH ROW WHEN (OLD.bot_ids IS DISTINCT FROM NEW.bot_ids OR OLD.instructions IS DISTINCT FROM NEW.instructions) EXECUTE FUNCTION public.withdraw_board_review();
CREATE OR REPLACE TRIGGER withdraw_bot_review AFTER UPDATE OF status,parent_bot_id ON bots
    FOR EACH ROW WHEN (NEW.status<>'active' OR OLD.parent_bot_id IS DISTINCT FROM NEW.parent_bot_id)
    EXECUTE FUNCTION public.withdraw_board_review();
CREATE OR REPLACE TRIGGER withdraw_instruction_review AFTER INSERT OR UPDATE OR DELETE ON space_instructions
    FOR EACH ROW EXECUTE FUNCTION public.withdraw_board_review();
CREATE OR REPLACE TRIGGER withdraw_edited_bot_review AFTER UPDATE OF instructions,ignores_space_instructions,model,model_connection_id ON bots
    FOR EACH ROW WHEN (OLD.instructions IS DISTINCT FROM NEW.instructions
        OR OLD.ignores_space_instructions IS DISTINCT FROM NEW.ignores_space_instructions
        OR OLD.model IS DISTINCT FROM NEW.model OR OLD.model_connection_id IS DISTINCT FROM NEW.model_connection_id)
    EXECUTE FUNCTION public.withdraw_board_review();
CREATE OR REPLACE TRIGGER withdraw_grant_review AFTER DELETE ON tool_grants
    FOR EACH ROW EXECUTE FUNCTION public.withdraw_board_review();
CREATE OR REPLACE TRIGGER withdraw_changed_grant_review AFTER UPDATE OF effect,review_state ON tool_grants
    FOR EACH ROW WHEN (OLD.effect IS DISTINCT FROM NEW.effect OR OLD.review_state IS DISTINCT FROM NEW.review_state)
    EXECUTE FUNCTION public.withdraw_board_review();
CREATE OR REPLACE TRIGGER withdraw_space_review AFTER UPDATE OF settings ON spaces
    FOR EACH ROW WHEN (NEW.settings->'allow_git_host_events'='false'::jsonb OR NEW.settings->'allow_project_boards'='false'::jsonb)
    EXECUTE FUNCTION public.withdraw_board_review();
INSERT INTO sys.python_migrations (migration_id) VALUES ('20261226150000_BoardReviews')
    ON CONFLICT (migration_id) DO NOTHING;
