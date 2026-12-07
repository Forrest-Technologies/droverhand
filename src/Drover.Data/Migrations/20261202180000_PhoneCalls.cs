#nullable disable

namespace Drover.Data.Migrations;

/// <inheritdoc />
[DbContext(typeof(DroverDbContext))]
[Migration("20261202180000_PhoneCalls")]
public partial class PhoneCalls : Migration
{
    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.CreateTable(
            name: "phone_calls",
            columns: table => new
            {
                id = table.Column<Guid>(type: "uuid", nullable: false),
                space_id = table.Column<Guid>(type: "uuid", nullable: false),
                audience_user_id = table.Column<Guid>(type: "uuid", nullable: false),
                bot_id = table.Column<Guid>(type: "uuid", nullable: false),
                thread_id = table.Column<Guid>(type: "uuid", nullable: false),
                run_id = table.Column<Guid>(type: "uuid", nullable: false),
                principal_user_id = table.Column<Guid>(type: "uuid", nullable: false),
                provider_kind = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: false),
                provider_call_id = table.Column<string>(
                    type: "character varying(200)",
                    maxLength: 200,
                    nullable: false),
                phone_number = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                task_summary = table.Column<string>(type: "character varying(2000)", maxLength: 2000, nullable: false),
                status = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                created_at = table.Column<DateTimeOffset>(
                    type: "timestamp with time zone",
                    nullable: false,
                    defaultValueSql: "now()"),
                updated_at = table.Column<DateTimeOffset>(
                    type: "timestamp with time zone",
                    nullable: false,
                    defaultValueSql: "now()")
            },
            constraints: table =>
            {
                table.PrimaryKey("pk_phone_calls", call => call.id);
                table.CheckConstraint(
                    "ck_phone_calls_status",
                    """
                    status IN ('queued', 'in_progress', 'completed', 'failed',
                               'no_answer', 'cancelled', 'unknown')
                    """);
            });

        migrationBuilder.CreateIndex(
            name: "ix_phone_calls_space_id_run_id",
            table: "phone_calls",
            columns: new[] { "space_id", "run_id" });

        migrationBuilder.CreateIndex(
            name: "ix_phone_calls_space_id_bot_id",
            table: "phone_calls",
            columns: new[] { "space_id", "bot_id" });

        migrationBuilder.CreateIndex(
            name: "ix_phone_calls_space_id_thread_id_audience_user_id",
            table: "phone_calls",
            columns: new[] { "space_id", "thread_id", "audience_user_id" });

        migrationBuilder.CreateIndex(
            name: "ix_phone_calls_principal_user_id",
            table: "phone_calls",
            column: "principal_user_id");

        migrationBuilder.AddForeignKey(
            name: "fk_phone_calls_bots_space_id_bot_id",
            table: "phone_calls",
            columns: new[] { "space_id", "bot_id" },
            principalTable: "bots",
            principalColumns: new[] { "space_id", "id" },
            onDelete: ReferentialAction.Restrict);

        migrationBuilder.AddForeignKey(
            name: "fk_phone_calls_threads_space_id_thread_id_audience_user_id",
            table: "phone_calls",
            columns: new[] { "space_id", "thread_id", "audience_user_id" },
            principalTable: "threads",
            principalColumns: new[] { "space_id", "id", "audience_user_id" },
            onUpdate: ReferentialAction.Cascade,
            onDelete: ReferentialAction.Restrict);

        migrationBuilder.AddForeignKey(
            name: "fk_phone_calls_runs_space_id_run_id",
            table: "phone_calls",
            columns: new[] { "space_id", "run_id" },
            principalTable: "runs",
            principalColumns: new[] { "space_id", "id" },
            onDelete: ReferentialAction.Restrict);

        migrationBuilder.AddForeignKey(
            name: "fk_phone_calls_asp_net_users_principal_user_id",
            table: "phone_calls",
            column: "principal_user_id",
            principalTable: "users",
            principalColumn: "id",
            onDelete: ReferentialAction.Restrict);

        migrationBuilder.IsolateBySpace("phone_calls", audience: true);
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropTable(name: "phone_calls");
    }
}
