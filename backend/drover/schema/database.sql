DO $$ BEGIN
  EXECUTE format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database());
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO drover_app', current_database());
  EXECUTE format('GRANT CONNECT, TEMPORARY ON DATABASE %I TO drover_owner', current_database());
END $$;

REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO drover_owner;
GRANT USAGE ON SCHEMA public TO drover_app, drover_system;

-- Search by meaning needs the vector extension, and only this step may create one. A server that
-- does not have it works without: search by meaning is then off.
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'vector') THEN
    CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;
  END IF;
END $$;

CREATE SCHEMA IF NOT EXISTS sys AUTHORIZATION drover_owner;
ALTER SCHEMA sys OWNER TO drover_owner;
REVOKE ALL ON SCHEMA sys FROM PUBLIC;
GRANT USAGE ON SCHEMA sys TO drover_app, drover_system;
