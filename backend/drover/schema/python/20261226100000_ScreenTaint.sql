-- The computer whose own screen is all that tainted the run (ADR 0071). NULL says that nothing did,
-- or that anything else did too, which is also what a run from before this step says.
ALTER TABLE runs ADD COLUMN IF NOT EXISTS tainted_by_screen uuid;

-- A statement that marks a run as tainted and does not name a screen in the same breath took the
-- mark from somewhere else. So the many places that set it cannot forget to say so.
CREATE OR REPLACE FUNCTION public.forget_screen_taint()
RETURNS trigger
LANGUAGE plpgsql
SECURITY INVOKER
AS $function$
BEGIN
  IF NEW.tainted_by_screen IS NOT DISTINCT FROM OLD.tainted_by_screen THEN
    NEW.tainted_by_screen := NULL;
  END IF;
  RETURN NEW;
END;
$function$;

REVOKE ALL ON FUNCTION public.forget_screen_taint() FROM PUBLIC;

DROP TRIGGER IF EXISTS trg_runs_forget_screen_taint ON public.runs;

CREATE TRIGGER trg_runs_forget_screen_taint
  BEFORE UPDATE OF tainted ON public.runs
  FOR EACH ROW
  WHEN (OLD.tainted_by_screen IS NOT NULL)
  EXECUTE FUNCTION public.forget_screen_taint();

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261226100000_ScreenTaint')
    ON CONFLICT (migration_id) DO NOTHING;
