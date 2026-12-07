namespace Drover.Data.Migrations;

/// <inheritdoc />
public partial class _20261208120000_RoutineSignedDeliveries : Migration
{
    #region Overrides

    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropCheckConstraint(
            name: "ck_secrets_kind",
            table: "secrets");

        migrationBuilder.DropCheckConstraint(
            name: "ck_bot_schedules_call",
            table: "bot_schedules");

        migrationBuilder.AddColumn<Guid>(
            name: "audience_user_id",
            table: "bot_schedules",
            type: "uuid",
            nullable: false,
            defaultValue: Guid.Empty);

        migrationBuilder.AddColumn<string>(
            name: "call_auth",
            table: "bot_schedules",
            type: "jsonb",
            nullable: true);

        migrationBuilder.AddColumn<Guid>(
            name: "call_signing_secret_id",
            table: "bot_schedules",
            type: "uuid",
            nullable: true);

        migrationBuilder.AddColumn<int>(
            name: "calls_filtered_today",
            table: "bot_schedules",
            type: "integer",
            nullable: false,
            defaultValue: 0);

        migrationBuilder.AddColumn<int>(
            name: "calls_repeated_today",
            table: "bot_schedules",
            type: "integer",
            nullable: false,
            defaultValue: 0);

        migrationBuilder.AddColumn<int>(
            name: "calls_started_today",
            table: "bot_schedules",
            type: "integer",
            nullable: false,
            defaultValue: 0);

        migrationBuilder.AddColumn<string>(
            name: "event_filter",
            table: "bot_schedules",
            type: "jsonb",
            nullable: true);

        migrationBuilder.AddColumn<string>(
            name: "last_refusal",
            table: "bot_schedules",
            type: "jsonb",
            nullable: true);

        migrationBuilder.AddUniqueConstraint(
            name: "ak_bot_schedules_space_id_id",
            table: "bot_schedules",
            columns: ["space_id", "id"]);

        migrationBuilder.CreateTable(
            name: "routine_deliveries",
            columns: table => new
            {
                id = table.Column<Guid>(type: "uuid", nullable: false),
                space_id = table.Column<Guid>(type: "uuid", nullable: false),
                schedule_id = table.Column<Guid>(type: "uuid", nullable: false),
                delivery_id = table.Column<string>(type: "text", nullable: false),
                signed_body_hash = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: true),
                received_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false, defaultValueSql: "now()"),
                outcome = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false)
            },
            constraints: table =>
            {
                table.PrimaryKey("pk_routine_deliveries", x => x.id);
                table.CheckConstraint("ck_routine_deliveries_outcome", "outcome IN ('started', 'filtered', 'rate_limited')");
                table.ForeignKey(
                    name: "fk_routine_deliveries_bot_schedules_space_id_schedule_id",
                    columns: x => new { x.space_id, x.schedule_id },
                    principalTable: "bot_schedules",
                    principalColumns: ["space_id", "id"],
                    onDelete: ReferentialAction.Cascade);
            });

        migrationBuilder.AddCheckConstraint(
            name: "ck_secrets_kind",
            table: "secrets",
            sql: "kind IN ('model_key', 'tool_header', 'oauth_tokens', 'oauth_client_secret', 'sandbox_provider_key', 'sandbox_token', 'push_key', 'sandbox_environment', 'decision_key', 'git_token', 'phone_caller_key', 'simli_key', 'talking_avatar_key', 'routine_call_signing')");

        migrationBuilder.CreateIndex(
            name: "ix_bot_schedules_call_signing_secret",
            table: "bot_schedules",
            columns: ["space_id", "call_signing_secret_id", "audience_user_id"]);

        migrationBuilder.AddCheckConstraint(
            name: "ck_bot_schedules_call",
            table: "bot_schedules",
            sql: "(trigger = 'call' AND call_key IS NOT NULL AND cron = '' AND next_run_at IS NULL AND ((call_secret_hash IS NOT NULL AND call_signing_secret_id IS NULL AND call_auth IS NULL) OR (call_secret_hash IS NULL AND call_signing_secret_id IS NOT NULL AND call_auth IS NOT NULL))) OR (trigger = 'time' AND call_key IS NULL AND call_secret_hash IS NULL AND call_signing_secret_id IS NULL AND call_auth IS NULL AND event_filter IS NULL)");

        migrationBuilder.AddCheckConstraint(
            name: "ck_bot_schedules_call_signing_audience",
            table: "bot_schedules",
            sql: "audience_user_id = '00000000-0000-0000-0000-000000000000'::uuid");

        migrationBuilder.CreateIndex(
            name: "ix_routine_deliveries_space_id_schedule_id_delivery_id",
            table: "routine_deliveries",
            columns: ["space_id", "schedule_id", "delivery_id"],
            unique: true);

        migrationBuilder.CreateIndex(
            name: "ix_routine_deliveries_space_id_schedule_id_received_at",
            table: "routine_deliveries",
            columns: ["space_id", "schedule_id", "received_at"]);

        migrationBuilder.CreateIndex(
            name: "ix_routine_deliveries_space_id_schedule_id_signed_body_hash",
            table: "routine_deliveries",
            columns: ["space_id", "schedule_id", "signed_body_hash"],
            unique: true,
            filter: "signed_body_hash IS NOT NULL");

        migrationBuilder.AddForeignKey(
            name: "fk_bot_schedules_secrets_call_signing_secret",
            table: "bot_schedules",
            columns: ["space_id", "call_signing_secret_id", "audience_user_id"],
            principalTable: "secrets",
            principalColumns: ["space_id", "id", "audience_user_id"],
            onDelete: ReferentialAction.Restrict);

        migrationBuilder.IsolateBySpace("routine_deliveries");
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropForeignKey(
            name: "fk_bot_schedules_secrets_call_signing_secret",
            table: "bot_schedules");

        migrationBuilder.DropTable(
            name: "routine_deliveries");

        migrationBuilder.DropCheckConstraint(
            name: "ck_secrets_kind",
            table: "secrets");

        migrationBuilder.DropUniqueConstraint(
            name: "ak_bot_schedules_space_id_id",
            table: "bot_schedules");

        migrationBuilder.DropIndex(
            name: "ix_bot_schedules_call_signing_secret",
            table: "bot_schedules");

        migrationBuilder.DropCheckConstraint(
            name: "ck_bot_schedules_call",
            table: "bot_schedules");

        // Keep signed routines disabled until their owners replace the secret with one the previous version can verify.
        migrationBuilder.Sql(
            """
            ALTER TABLE bot_schedules NO FORCE ROW LEVEL SECURITY;
            ALTER TABLE secrets NO FORCE ROW LEVEL SECURITY;

            UPDATE bot_schedules
            SET enabled = false, call_secret_hash = decode(repeat('00', 32), 'hex')
            WHERE call_signing_secret_id IS NOT NULL;

            DELETE FROM secrets WHERE kind = 'routine_call_signing';

            ALTER TABLE secrets FORCE ROW LEVEL SECURITY;
            ALTER TABLE bot_schedules FORCE ROW LEVEL SECURITY;
            """);

        migrationBuilder.DropCheckConstraint(
            name: "ck_bot_schedules_call_signing_audience",
            table: "bot_schedules");

        migrationBuilder.DropColumn(
            name: "audience_user_id",
            table: "bot_schedules");

        migrationBuilder.DropColumn(
            name: "call_auth",
            table: "bot_schedules");

        migrationBuilder.DropColumn(
            name: "call_signing_secret_id",
            table: "bot_schedules");

        migrationBuilder.DropColumn(
            name: "calls_filtered_today",
            table: "bot_schedules");

        migrationBuilder.DropColumn(
            name: "calls_repeated_today",
            table: "bot_schedules");

        migrationBuilder.DropColumn(
            name: "calls_started_today",
            table: "bot_schedules");

        migrationBuilder.DropColumn(
            name: "event_filter",
            table: "bot_schedules");

        migrationBuilder.DropColumn(
            name: "last_refusal",
            table: "bot_schedules");

        migrationBuilder.AddCheckConstraint(
            name: "ck_secrets_kind",
            table: "secrets",
            sql: "kind IN ('model_key', 'tool_header', 'oauth_tokens', 'oauth_client_secret', 'sandbox_provider_key', 'sandbox_token', 'push_key', 'sandbox_environment', 'decision_key', 'git_token', 'phone_caller_key', 'simli_key', 'talking_avatar_key')");

        migrationBuilder.AddCheckConstraint(
            name: "ck_bot_schedules_call",
            table: "bot_schedules",
            sql: "(trigger = 'call' AND call_key IS NOT NULL AND call_secret_hash IS NOT NULL AND cron = '' AND next_run_at IS NULL) OR (trigger = 'time' AND call_key IS NULL AND call_secret_hash IS NULL)");
    }
    #endregion
}
