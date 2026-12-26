-- A file a bot shares again under the same name is the next version of one entry.
-- series_id names that entry; the first version has series_id = id. Existing rows
-- become their own first version. Every statement can run again.

ALTER TABLE files ADD COLUMN IF NOT EXISTS series_id uuid;
ALTER TABLE files ADD COLUMN IF NOT EXISTS version integer NOT NULL DEFAULT 1;

-- The owner runs this with no space set, so forced row security would hide every row from it.
ALTER TABLE files NO FORCE ROW LEVEL SECURITY;

UPDATE files SET series_id = id WHERE series_id IS NULL;

ALTER TABLE files FORCE ROW LEVEL SECURITY;

ALTER TABLE files ALTER COLUMN series_id SET NOT NULL;

ALTER TABLE files DROP CONSTRAINT IF EXISTS ck_files_version;
ALTER TABLE files ADD CONSTRAINT ck_files_version CHECK (version >= 1);

CREATE UNIQUE INDEX IF NOT EXISTS ux_files_space_series_version
    ON files (space_id, series_id, version);

CREATE INDEX IF NOT EXISTS ix_files_space_series
    ON files (space_id, series_id, version);

CREATE OR REPLACE FUNCTION public.files_series_defaults()
RETURNS trigger
LANGUAGE plpgsql
AS $function$
BEGIN
  IF NEW.series_id IS NULL THEN
    NEW.series_id := NEW.id;
  END IF;
  IF NEW.version IS NULL THEN
    NEW.version := 1;
  END IF;
  RETURN NEW;
END;
$function$;

DROP TRIGGER IF EXISTS trg_files_series_defaults ON files;
CREATE TRIGGER trg_files_series_defaults
  BEFORE INSERT ON files
  FOR EACH ROW
  EXECUTE FUNCTION public.files_series_defaults();

INSERT INTO sys.python_migrations (migration_id)
VALUES ('20261225130000_FileSeries')
ON CONFLICT (migration_id) DO NOTHING;
