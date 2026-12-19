DO $$ BEGIN
  EXECUTE format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database());
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO drover_app', current_database());
  EXECUTE format('GRANT CONNECT, TEMPORARY ON DATABASE %I TO drover_owner', current_database());
END $$;

REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO drover_owner;
GRANT USAGE ON SCHEMA public TO drover_app, drover_system;

CREATE SCHEMA IF NOT EXISTS sys AUTHORIZATION drover_owner;
ALTER SCHEMA sys OWNER TO drover_owner;
REVOKE ALL ON SCHEMA sys FROM PUBLIC;
GRANT USAGE ON SCHEMA sys TO drover_app, drover_system;
