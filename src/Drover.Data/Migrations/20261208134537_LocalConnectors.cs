#nullable disable

namespace Drover.Data.Migrations;

/// <summary>
/// Local connectors: paired computers belonging to one member of a space, short-lived jobs queued for them, and
/// once-per-conversation approvals. All three tables carry an audience that can never be everyone, and member removal
/// cascades through <c>connectors</c> to its jobs and approvals. <c>sys.connector_for_pairing_code</c> resolves a live
/// pairing code hash to ids only.
/// </summary>
public partial class _20261208134537_LocalConnectors : Migration
{
    #region Public Methods

    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.AddUniqueConstraint(
            name: "ak_memberships_space_id_user_id",
            table: "memberships",
            columns: new[] { "space_id", "user_id" });

        migrationBuilder.CreateTable(
            name: "connectors",
            columns: table => new
            {
                id = table.Column<Guid>(type: "uuid", nullable: false),
                space_id = table.Column<Guid>(type: "uuid", nullable: false),
                audience_user_id = table.Column<Guid>(type: "uuid", nullable: false),
                name = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: false, defaultValue: ""),
                platform = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: false, defaultValue: ""),
                version = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: true),
                folders = table.Column<string>(type: "jsonb", nullable: false, defaultValueSql: "'[]'::jsonb"),
                agents = table.Column<string>(type: "jsonb", nullable: false, defaultValueSql: "'[]'::jsonb"),
                allow_routines = table.Column<bool>(type: "boolean", nullable: false, defaultValue: false),
                allow_shared = table.Column<bool>(type: "boolean", nullable: false, defaultValue: false),
                pairing_code_hash = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: true),
                pairing_expires_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: true),
                paired_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: true),
                credential_stamp = table.Column<Guid>(type: "uuid", nullable: false),
                last_seen_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: true),
                created_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false, defaultValueSql: "now()")
            },
            constraints: table =>
            {
                table.PrimaryKey("pk_connectors", x => x.id);
                table.UniqueConstraint("ak_connectors_space_id_id_audience_user_id", x => new { x.space_id, x.id, x.audience_user_id });
                table.CheckConstraint("ck_connectors_agents", "jsonb_typeof(agents) = 'array' AND jsonb_array_length(agents) <= 16");
                table.CheckConstraint("ck_connectors_folders", "jsonb_typeof(folders) = 'array' AND jsonb_array_length(folders) <= 16");
                table.CheckConstraint("ck_connectors_name", "char_length(name) <= 64 AND name !~ '[[:cntrl:]]' AND (paired_at IS NULL OR char_length(name) >= 1)");
                table.CheckConstraint("ck_connectors_one_person", "audience_user_id <> sys.everyone()");
                table.ForeignKey(
                    name: "fk_connectors_memberships_space_id_audience_user_id",
                    columns: x => new { x.space_id, x.audience_user_id },
                    principalTable: "memberships",
                    principalColumns: new[] { "space_id", "user_id" },
                    onDelete: ReferentialAction.Cascade);
            });

        migrationBuilder.CreateTable(
            name: "connector_jobs",
            columns: table => new
            {
                id = table.Column<Guid>(type: "uuid", nullable: false),
                space_id = table.Column<Guid>(type: "uuid", nullable: false),
                audience_user_id = table.Column<Guid>(type: "uuid", nullable: false),
                connector_id = table.Column<Guid>(type: "uuid", nullable: false),
                tool_call_id = table.Column<Guid>(type: "uuid", nullable: false),
                kind = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                request = table.Column<JsonElement>(type: "jsonb", nullable: false, defaultValueSql: "'{}'::jsonb"),
                status = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                claim_id = table.Column<Guid>(type: "uuid", nullable: true),
                unattended = table.Column<bool>(type: "boolean", nullable: false, defaultValue: false),
                shared = table.Column<bool>(type: "boolean", nullable: false, defaultValue: false),
                lease_expires_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: true),
                result = table.Column<JsonElement>(type: "jsonb", nullable: true),
                created_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false, defaultValueSql: "now()")
            },
            constraints: table =>
            {
                table.PrimaryKey("pk_connector_jobs", x => x.id);
                table.CheckConstraint("ck_connector_jobs_kind", "kind IN ('run', 'read_file', 'write_file', 'list_files', 'agent')");
                table.CheckConstraint("ck_connector_jobs_one_person", "audience_user_id <> sys.everyone()");
                table.CheckConstraint("ck_connector_jobs_status", "status IN ('queued', 'claimed', 'done')");
                table.ForeignKey(
                    name: "fk_connector_jobs_connectors",
                    columns: x => new { x.space_id, x.connector_id, x.audience_user_id },
                    principalTable: "connectors",
                    principalColumns: new[] { "space_id", "id", "audience_user_id" },
                    onDelete: ReferentialAction.Cascade);
            });

        migrationBuilder.CreateTable(
            name: "connector_thread_approvals",
            columns: table => new
            {
                space_id = table.Column<Guid>(type: "uuid", nullable: false),
                connector_id = table.Column<Guid>(type: "uuid", nullable: false),
                thread_id = table.Column<Guid>(type: "uuid", nullable: false),
                bot_id = table.Column<Guid>(type: "uuid", nullable: false),
                audience_user_id = table.Column<Guid>(type: "uuid", nullable: false),
                approved_by = table.Column<Guid>(type: "uuid", nullable: false),
                approved_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false, defaultValueSql: "now()"),
                approved_shared = table.Column<bool>(type: "boolean", nullable: false, defaultValue: false)
            },
            constraints: table =>
            {
                table.PrimaryKey("pk_connector_thread_approvals", x => new { x.space_id, x.connector_id, x.thread_id, x.bot_id });
                table.CheckConstraint("ck_connector_thread_approvals_one_person", "audience_user_id <> sys.everyone()");
                table.ForeignKey(
                    name: "fk_connector_thread_approvals_connectors",
                    columns: x => new { x.space_id, x.connector_id, x.audience_user_id },
                    principalTable: "connectors",
                    principalColumns: new[] { "space_id", "id", "audience_user_id" },
                    onDelete: ReferentialAction.Cascade);
                table.ForeignKey(
                    name: "fk_connector_thread_approvals_users_approved_by",
                    column: x => x.approved_by,
                    principalTable: "users",
                    principalColumn: "id",
                    onDelete: ReferentialAction.Restrict);
            });

        migrationBuilder.CreateIndex(
            name: "ix_connector_jobs_space_id_connector_id_audience_user_id",
            table: "connector_jobs",
            columns: new[] { "space_id", "connector_id", "audience_user_id" });

        migrationBuilder.CreateIndex(
            name: "ix_connector_jobs_space_id_connector_id_status_id",
            table: "connector_jobs",
            columns: new[] { "space_id", "connector_id", "status", "id" });

        migrationBuilder.CreateIndex(
            name: "ix_connector_jobs_space_id_tool_call_id",
            table: "connector_jobs",
            columns: new[] { "space_id", "tool_call_id" });

        migrationBuilder.CreateIndex(
            name: "ix_connector_thread_approvals_approved_by",
            table: "connector_thread_approvals",
            column: "approved_by");

        migrationBuilder.CreateIndex(
            name: "ix_connector_thread_approvals_space_id_connector_id_audience_u",
            table: "connector_thread_approvals",
            columns: new[] { "space_id", "connector_id", "audience_user_id" });

        migrationBuilder.CreateIndex(
            name: "ix_connector_thread_approvals_space_id_connector_id_bot_id",
            table: "connector_thread_approvals",
            columns: new[] { "space_id", "connector_id", "bot_id" });

        migrationBuilder.CreateIndex(
            name: "ix_connectors_space_id_audience_user_id",
            table: "connectors",
            columns: new[] { "space_id", "audience_user_id" });

        migrationBuilder.CreateIndex(
            name: "ux_connectors_pairing_code_hash",
            table: "connectors",
            column: "pairing_code_hash",
            unique: true,
            filter: "pairing_code_hash IS NOT NULL");

        migrationBuilder.Sql(
            """
            CREATE UNIQUE INDEX ux_connectors_space_id_audience_user_id_lower_name
            ON connectors (space_id, audience_user_id, lower(name))
            WHERE paired_at IS NOT NULL;
            """);

        // A computer belongs to one space and one person, never shared. Both the check constraint above and the
        // one-person policy refuse the shared audience.
        migrationBuilder.IsolateBySpace("connectors", audience: true);
        migrationBuilder.IsolateToOnePerson("connectors");
        migrationBuilder.IsolateBySpace("connector_jobs", audience: true);
        migrationBuilder.IsolateToOnePerson("connector_jobs");
        migrationBuilder.IsolateBySpace("connector_thread_approvals", audience: true);
        migrationBuilder.IsolateToOnePerson("connector_thread_approvals");

        // What the function reads, by column, and nothing else: never name, folders, agents, or credential_stamp.
        migrationBuilder.Sql(
            "GRANT SELECT (id, space_id, audience_user_id, pairing_code_hash, pairing_expires_at, paired_at) ON connectors TO drover_system;");

        // Pairing a computer arrives with no space or session, carrying only the pairing code. This maps the SHA-256
        // hash of a live, unused code to its space, user, and connector ids only; consumption then runs atomically
        // inside the connector's own tenant scope. An unknown, expired, or already-used hash returns no row and writes
        // no sys.audit row, so an unauthenticated caller cannot grow sys.audit without limit.
        migrationBuilder.CreateSystemFunction(
            "connector_for_pairing_code",
            [("code_hash", "text")],
            "TABLE (space_id uuid, user_id uuid, connector_id uuid)",
            """
            #variable_conflict use_column
            BEGIN
              RETURN QUERY
              WITH found AS (
                SELECT c.space_id AS found_space, c.audience_user_id AS found_user, c.id AS found_connector
                FROM public.connectors c
                WHERE c.pairing_code_hash = code_hash
                  AND c.pairing_expires_at > now()
                  AND c.paired_at IS NULL
                LIMIT 1),
              logged AS (
                INSERT INTO sys.audit (function_name, caller, row_count)
                SELECT 'connector_for_pairing_code', session_user, count(*)::integer FROM found HAVING count(*) > 0)
              SELECT found_space, found_user, found_connector FROM found;
            END;
            """);
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropSystemFunction("connector_for_pairing_code", "text");
        migrationBuilder.Sql(
            "REVOKE SELECT (id, space_id, audience_user_id, pairing_code_hash, pairing_expires_at, paired_at) ON connectors FROM drover_system;");
        migrationBuilder.Sql("DROP INDEX ux_connectors_space_id_audience_user_id_lower_name;");

        migrationBuilder.DropTable(
            name: "connector_jobs");

        migrationBuilder.DropTable(
            name: "connector_thread_approvals");

        migrationBuilder.DropTable(
            name: "connectors");

        migrationBuilder.DropUniqueConstraint(
            name: "ak_memberships_space_id_user_id",
            table: "memberships");
    }

    #endregion
}
