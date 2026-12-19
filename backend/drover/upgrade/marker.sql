-- Where this database stands in the one-time upgrade from the .NET server (drover/upgrade).
-- One row. fresh: made by this server. python: made by an earlier build of this server.
-- pending: .NET data, not backed up yet. backed-up: .NET data, a verified backup is named.
-- converted: .NET data, converted. The serving processes read it and refuse the two middle states.
-- Run by drover_owner (migrations) or by the superuser (the backup step); every statement can run again.
CREATE TABLE IF NOT EXISTS sys.dotnet_upgrade (
    id boolean NOT NULL DEFAULT true,
    state character varying(16) NOT NULL,
    backup character varying(200),
    changed_at timestamp with time zone NOT NULL DEFAULT (now()),
    CONSTRAINT pk_dotnet_upgrade PRIMARY KEY (id),
    CONSTRAINT ck_dotnet_upgrade_one CHECK (id),
    CONSTRAINT ck_dotnet_upgrade_state
        CHECK (state IN ('fresh', 'python', 'pending', 'backed-up', 'converted'))
);
ALTER TABLE sys.dotnet_upgrade OWNER TO drover_owner;
REVOKE ALL ON sys.dotnet_upgrade FROM PUBLIC;
GRANT SELECT ON sys.dotnet_upgrade TO drover_app;
