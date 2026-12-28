SET LOCAL lock_timeout = '750ms';
-- A null switch means this project has never had a board. Keep the counter across disable.
ALTER TABLE projects ADD COLUMN IF NOT EXISTS board_enabled boolean;
ALTER TABLE projects ADD COLUMN IF NOT EXISTS board_number integer NOT NULL DEFAULT 0;
ALTER TABLE memberships ADD COLUMN IF NOT EXISTS show_project_boards boolean NOT NULL DEFAULT false;

CREATE TABLE IF NOT EXISTS board_cards (
    space_id uuid NOT NULL,
    project_id uuid NOT NULL,
    number integer NOT NULL CHECK (number > 0),
    request_id uuid NOT NULL,
    creator uuid NOT NULL,
    title varchar(200) NOT NULL,
    body varchar(8000) NOT NULL DEFAULT '',
    stage text NOT NULL DEFAULT 'backlog'
      CHECK (stage IN ('backlog','ready','working','review','done','dropped')),
    blocked varchar(500) NOT NULL DEFAULT '',
    summary varchar(2000) NOT NULL DEFAULT '',
    member_id uuid,
    bot_id uuid,
    revision integer NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(space_id,project_id,number),
    UNIQUE(space_id,project_id,creator,request_id),
    FOREIGN KEY(space_id,project_id) REFERENCES projects(space_id,id) ON DELETE CASCADE,
    FOREIGN KEY(space_id,member_id) REFERENCES memberships(space_id,id) ON DELETE SET NULL (member_id),
    FOREIGN KEY(space_id,bot_id) REFERENCES bots(space_id,id),
    CHECK (num_nonnulls(member_id,bot_id) <= 1),
    CHECK ((stage = 'done') = (summary <> '')),
    CHECK (stage NOT IN ('done','dropped') OR blocked = '')
);
CREATE TABLE IF NOT EXISTS board_links (
    space_id uuid NOT NULL,
    project_id uuid NOT NULL,
    child integer NOT NULL,
    parent integer NOT NULL,
    PRIMARY KEY(space_id,project_id,child,parent),
    CHECK (child <> parent),
    FOREIGN KEY(space_id,project_id,child) REFERENCES board_cards(space_id,project_id,number) ON DELETE CASCADE,
    FOREIGN KEY(space_id,project_id,parent) REFERENCES board_cards(space_id,project_id,number) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS board_comments (
    space_id uuid NOT NULL,
    project_id uuid NOT NULL,
    number integer NOT NULL,
    id uuid NOT NULL,
    author uuid NOT NULL,
    body varchar(4000) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(space_id,project_id,number,id),
    FOREIGN KEY(space_id,project_id,number) REFERENCES board_cards(space_id,project_id,number) ON DELETE CASCADE
);

ALTER TABLE board_cards ENABLE ROW LEVEL SECURITY;
ALTER TABLE board_cards FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS space_isolation ON board_cards;
CREATE POLICY space_isolation ON board_cards FOR ALL
    USING (space_id = sys.current_space()) WITH CHECK (space_id = sys.current_space());
GRANT SELECT, INSERT, UPDATE, DELETE ON board_cards TO drover_app;

ALTER TABLE board_links ENABLE ROW LEVEL SECURITY;
ALTER TABLE board_links FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS space_isolation ON board_links;
CREATE POLICY space_isolation ON board_links FOR ALL
    USING (space_id = sys.current_space()) WITH CHECK (space_id = sys.current_space());
GRANT SELECT, INSERT, UPDATE, DELETE ON board_links TO drover_app;

ALTER TABLE board_comments ENABLE ROW LEVEL SECURITY;
ALTER TABLE board_comments FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS space_isolation ON board_comments;
CREATE POLICY space_isolation ON board_comments FOR ALL
    USING (space_id = sys.current_space()) WITH CHECK (space_id = sys.current_space());
GRANT SELECT, INSERT, UPDATE, DELETE ON board_comments TO drover_app;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261226120000_ProjectBoards')
    ON CONFLICT (migration_id) DO NOTHING;
