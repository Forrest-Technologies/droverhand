-- Knowledge bases (#1299): Markdown pages by subject that a bot files and links, and that a person
-- can read, correct, undo and export. A base is one bot's own, or has a name and belongs to no
-- bot. knowledge_base_bots says which bots may read it. knowledge_links holds the links in the
-- text of each page, written with the page. knowledge_changes keeps what each change replaced.
-- Every statement can run again.

CREATE TABLE IF NOT EXISTS knowledge_bases (
    space_id uuid NOT NULL,
    id uuid NOT NULL,
    bot_id uuid,
    name character varying(100),
    outline text NOT NULL DEFAULT '',
    created_at timestamp with time zone NOT NULL DEFAULT now(),
    updated_at timestamp with time zone NOT NULL DEFAULT now(),
    CONSTRAINT pk_knowledge_bases PRIMARY KEY (space_id, id),
    CONSTRAINT ck_knowledge_bases_owner CHECK (num_nonnulls(bot_id, name) = 1),
    CONSTRAINT fk_knowledge_bases_spaces_space_id FOREIGN KEY (space_id) REFERENCES spaces (id) ON DELETE CASCADE,
    CONSTRAINT fk_knowledge_bases_bots_space_id_bot_id FOREIGN KEY (space_id, bot_id) REFERENCES bots (space_id, id) ON DELETE CASCADE
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_knowledge_bases_space_id_bot_id ON knowledge_bases (space_id, bot_id) WHERE bot_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS ix_knowledge_bases_space_id_name ON knowledge_bases (space_id, lower(name)) WHERE name IS NOT NULL;

CREATE TABLE IF NOT EXISTS knowledge_base_bots (
    space_id uuid NOT NULL,
    base_id uuid NOT NULL,
    bot_id uuid NOT NULL,
    can_write boolean NOT NULL DEFAULT false,
    CONSTRAINT pk_knowledge_base_bots PRIMARY KEY (space_id, bot_id, base_id),
    CONSTRAINT fk_knowledge_base_bots_knowledge_bases_space_id_base_id FOREIGN KEY (space_id, base_id) REFERENCES knowledge_bases (space_id, id) ON DELETE CASCADE,
    CONSTRAINT fk_knowledge_base_bots_bots_space_id_bot_id FOREIGN KEY (space_id, bot_id) REFERENCES bots (space_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_knowledge_base_bots_space_id_base_id ON knowledge_base_bots (space_id, base_id);

-- The message or file a page came from may be private to one person, so it is not a foreign key:
-- the reader's own policies decide whether it is shown.
CREATE TABLE IF NOT EXISTS knowledge_pages (
    space_id uuid NOT NULL,
    id uuid NOT NULL,
    base_id uuid NOT NULL,
    path character varying(200) NOT NULL,
    title character varying(200) NOT NULL,
    text text NOT NULL,
    tainted boolean NOT NULL DEFAULT false,
    source_message_id uuid,
    source_file_id uuid,
    created_at timestamp with time zone NOT NULL DEFAULT now(),
    updated_at timestamp with time zone NOT NULL DEFAULT now(),
    document tsvector NOT NULL GENERATED ALWAYS AS (public.message_search_document(title || E'\n\n' || text)) STORED,
    CONSTRAINT pk_knowledge_pages PRIMARY KEY (space_id, id),
    CONSTRAINT ak_knowledge_pages_space_id_base_id_path UNIQUE (space_id, base_id, path),
    CONSTRAINT fk_knowledge_pages_knowledge_bases_space_id_base_id FOREIGN KEY (space_id, base_id) REFERENCES knowledge_bases (space_id, id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS knowledge_links (
    space_id uuid NOT NULL,
    page_id uuid NOT NULL,
    target character varying(200) NOT NULL,
    CONSTRAINT pk_knowledge_links PRIMARY KEY (space_id, page_id, target),
    CONSTRAINT fk_knowledge_links_knowledge_pages_space_id_page_id FOREIGN KEY (space_id, page_id) REFERENCES knowledge_pages (space_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_knowledge_links_space_id_target ON knowledge_links (space_id, target);

-- replaced is the whole page as it was before the change, and NULL when the change made the page.
-- Changes made together share an operation, and are undone together. number puts them in order.
-- A removed page keeps its history, so page_id is not a foreign key.
CREATE TABLE IF NOT EXISTS knowledge_changes (
    space_id uuid NOT NULL,
    id uuid NOT NULL,
    base_id uuid NOT NULL,
    number bigint NOT NULL,
    page_id uuid NOT NULL,
    operation_id uuid NOT NULL,
    kind character varying(16) NOT NULL,
    path character varying(200) NOT NULL,
    title character varying(200) NOT NULL,
    replaced jsonb,
    user_id uuid,
    bot_id uuid,
    run_id uuid,
    created_at timestamp with time zone NOT NULL DEFAULT now(),
    CONSTRAINT pk_knowledge_changes PRIMARY KEY (space_id, id),
    CONSTRAINT ak_knowledge_changes_space_id_base_id_number UNIQUE (space_id, base_id, number),
    CONSTRAINT ck_knowledge_changes_kind CHECK (kind IN ('created', 'changed', 'relinked', 'merged', 'removed', 'approved', 'imported', 'undone')),
    CONSTRAINT fk_knowledge_changes_knowledge_bases_space_id_base_id FOREIGN KEY (space_id, base_id) REFERENCES knowledge_bases (space_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_knowledge_changes_space_id_page_id_number ON knowledge_changes (space_id, page_id, number);

CREATE INDEX IF NOT EXISTS ix_knowledge_changes_space_id_operation_id ON knowledge_changes (space_id, operation_id);

DO $block$
DECLARE
  name text;
BEGIN
  FOREACH name IN ARRAY ARRAY['knowledge_bases', 'knowledge_base_bots', 'knowledge_pages', 'knowledge_links', 'knowledge_changes'] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', name);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', name);
    EXECUTE format('DROP POLICY IF EXISTS space_isolation ON %I', name);
    EXECUTE format('CREATE POLICY space_isolation ON %I FOR ALL USING (space_id = sys.current_space()) WITH CHECK (space_id = sys.current_space())', name);
    EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO drover_app', name);
  END LOOP;
END;
$block$;

-- A project can name the knowledge base its conversations should look in first.
ALTER TABLE projects ADD COLUMN IF NOT EXISTS knowledge_base_id uuid;

ALTER TABLE projects DROP CONSTRAINT IF EXISTS fk_projects_knowledge_bases_space_id_knowledge_base_id;

ALTER TABLE projects ADD CONSTRAINT fk_projects_knowledge_bases_space_id_knowledge_base_id
    FOREIGN KEY (space_id, knowledge_base_id) REFERENCES knowledge_bases (space_id, id) ON DELETE SET NULL (knowledge_base_id);

CREATE INDEX IF NOT EXISTS ix_projects_space_id_knowledge_base_id ON projects (space_id, knowledge_base_id) WHERE knowledge_base_id IS NOT NULL;

-- Search by meaning reads pages too. A page's vectors are made as a note's are.
ALTER TABLE memory_vectors ADD COLUMN IF NOT EXISTS page_id uuid;

ALTER TABLE memory_vectors DROP CONSTRAINT IF EXISTS ck_memory_vectors_source;

ALTER TABLE memory_vectors ADD CONSTRAINT ck_memory_vectors_source CHECK (num_nonnulls(message_id, memory_id, page_id) = 1);

ALTER TABLE memory_vectors DROP CONSTRAINT IF EXISTS fk_memory_vectors_knowledge_pages_space_id_page_id;

ALTER TABLE memory_vectors ADD CONSTRAINT fk_memory_vectors_knowledge_pages_space_id_page_id
    FOREIGN KEY (space_id, page_id) REFERENCES knowledge_pages (space_id, id) ON DELETE CASCADE;

CREATE UNIQUE INDEX IF NOT EXISTS ix_memory_vectors_space_id_page_id_passage ON memory_vectors (space_id, page_id, passage) WHERE page_id IS NOT NULL;

CREATE OR REPLACE FUNCTION public.queue_page_vector()
RETURNS trigger
LANGUAGE plpgsql
SECURITY INVOKER
AS $function$
BEGIN
  PERFORM 1 FROM public.memory_indexes WHERE space_id = NEW.space_id FOR KEY SHARE;
  IF NOT FOUND THEN
    RETURN NULL;
  END IF;
  IF TG_OP = 'UPDATE' THEN
    DELETE FROM public.memory_vectors WHERE space_id = NEW.space_id AND page_id = NEW.id;
  END IF;
  INSERT INTO public.memory_vectors (space_id, id, audience_user_id, bot_id, page_id, said_at)
  SELECT NEW.space_id, gen_random_uuid(), sys.everyone(), k.bot_id, NEW.id, NEW.updated_at
    FROM public.knowledge_bases k WHERE k.space_id = NEW.space_id AND k.id = NEW.base_id;
  RETURN NULL;
END;
$function$;

REVOKE ALL ON FUNCTION public.queue_page_vector() FROM PUBLIC;

DROP TRIGGER IF EXISTS trg_knowledge_pages_vector_insert ON public.knowledge_pages;

CREATE TRIGGER trg_knowledge_pages_vector_insert
  AFTER INSERT ON public.knowledge_pages
  FOR EACH ROW
  EXECUTE FUNCTION public.queue_page_vector();

DROP TRIGGER IF EXISTS trg_knowledge_pages_vector_update ON public.knowledge_pages;

CREATE TRIGGER trg_knowledge_pages_vector_update
  AFTER UPDATE OF title, text ON public.knowledge_pages
  FOR EACH ROW
  WHEN ((OLD.title, OLD.text) IS DISTINCT FROM (NEW.title, NEW.text))
  EXECUTE FUNCTION public.queue_page_vector();

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261223190000_Knowledge')
    ON CONFLICT (migration_id) DO NOTHING;
