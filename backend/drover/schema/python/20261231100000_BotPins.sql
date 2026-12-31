CREATE TABLE IF NOT EXISTS bot_pins (
    space_id uuid NOT NULL,
    audience_user_id uuid NOT NULL CHECK (audience_user_id <> sys.everyone()),
    bot_id uuid NOT NULL,
    pinned_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (space_id, audience_user_id, bot_id),
    FOREIGN KEY (space_id, bot_id) REFERENCES bots(space_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS ix_bot_pins_bot ON bot_pins(space_id, bot_id);

ALTER TABLE bot_pins ENABLE ROW LEVEL SECURITY;
ALTER TABLE bot_pins FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS space_isolation ON bot_pins;
CREATE POLICY space_isolation ON bot_pins FOR ALL
    USING (space_id = sys.current_space()) WITH CHECK (space_id = sys.current_space());
DROP POLICY IF EXISTS audience ON bot_pins;
CREATE POLICY audience ON bot_pins AS RESTRICTIVE FOR ALL
    USING (audience_user_id IN (sys.everyone(), sys.current_user_id()))
    WITH CHECK (audience_user_id IN (sys.everyone(), sys.current_user_id()));
DROP POLICY IF EXISTS one_person ON bot_pins;
CREATE POLICY one_person ON bot_pins AS RESTRICTIVE FOR ALL
    USING (audience_user_id = sys.current_user_id())
    WITH CHECK (audience_user_id = sys.current_user_id());

GRANT SELECT, INSERT, UPDATE, DELETE ON bot_pins TO drover_app;
INSERT INTO sys.python_migrations (migration_id) VALUES ('20261231100000_BotPins')
    ON CONFLICT (migration_id) DO NOTHING;
