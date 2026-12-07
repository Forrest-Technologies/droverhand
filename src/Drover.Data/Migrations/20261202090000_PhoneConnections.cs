using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace Drover.Data.Migrations;

/// <inheritdoc />
[DbContext(typeof(DroverDbContext))]
[Migration("20261202090000_PhoneConnections")]
public partial class PhoneConnections : Migration
{
    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropCheckConstraint(
            name: "ck_secrets_kind",
            table: "secrets");

        migrationBuilder.CreateTable(
            name: "phone_connections",
            columns: table => new
            {
                id = table.Column<Guid>(type: "uuid", nullable: false),
                space_id = table.Column<Guid>(type: "uuid", nullable: false),
                kind = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: false),
                key_secret_id = table.Column<Guid>(type: "uuid", nullable: true),
                status = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                tested_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: true),
                last_error = table.Column<string>(type: "character varying(1000)", maxLength: 1000, nullable: true),
                created_by_user_id = table.Column<Guid>(type: "uuid", nullable: true),
                created_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false, defaultValueSql: "now()"),
                updated_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false, defaultValueSql: "now()")
            },
            constraints: table =>
            {
                table.PrimaryKey("pk_phone_connections", x => x.id);
                table.CheckConstraint("ck_phone_connections_status", "status IN ('pending', 'ready', 'failed', 'disabled')");
            });

        migrationBuilder.AddCheckConstraint(
            name: "ck_secrets_kind",
            table: "secrets",
            sql: "kind IN ('model_key', 'tool_header', 'oauth_tokens', 'oauth_client_secret', 'sandbox_provider_key', 'sandbox_token', 'push_key', 'sandbox_environment', 'decision_key', 'git_token', 'phone_caller_key')");

        migrationBuilder.CreateIndex(
            name: "ix_phone_connections_space_id_kind",
            table: "phone_connections",
            columns: new[] { "space_id", "kind" },
            unique: true);

        // Space-owned: one space never reads or writes another's phone connection, whatever the code above it does.
        migrationBuilder.IsolateBySpace("phone_connections");
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropTable(
            name: "phone_connections");

        migrationBuilder.DropCheckConstraint(
            name: "ck_secrets_kind",
            table: "secrets");

        migrationBuilder.AddCheckConstraint(
            name: "ck_secrets_kind",
            table: "secrets",
            sql: "kind IN ('model_key', 'tool_header', 'oauth_tokens', 'oauth_client_secret', 'sandbox_provider_key', 'sandbox_token', 'push_key', 'sandbox_environment', 'decision_key', 'git_token')");
    }
}
