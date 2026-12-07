#nullable disable

namespace Drover.Data.Migrations;

/// <inheritdoc />
public partial class SecureSecretCards : Migration
{
    #region Overrides

    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropCheckConstraint(
            name: "ck_tool_calls_status",
            table: "tool_calls");

        migrationBuilder.AddColumn<string>(
            name: "secret_window_id",
            table: "tool_calls",
            type: "character varying(40)",
            maxLength: 40,
            nullable: true);

        migrationBuilder.AddColumn<string>(
            name: "secret_window_title",
            table: "tool_calls",
            type: "character varying(120)",
            maxLength: 120,
            nullable: true);

        migrationBuilder.AddColumn<string>(
            name: "secret_origin",
            table: "tool_calls",
            type: "character varying(500)",
            maxLength: 500,
            nullable: true);

        migrationBuilder.AddCheckConstraint(
            name: "ck_tool_calls_status",
            table: "tool_calls",
            sql:
            """
            status IN ('pending_approval', 'claimed', 'approved', 'denied',
                       'running', 'completed', 'failed', 'interrupted')
            """);
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropCheckConstraint(
            name: "ck_tool_calls_status",
            table: "tool_calls");

        migrationBuilder.DropColumn(
            name: "secret_window_id",
            table: "tool_calls");

        migrationBuilder.DropColumn(
            name: "secret_window_title",
            table: "tool_calls");

        migrationBuilder.DropColumn(
            name: "secret_origin",
            table: "tool_calls");

        migrationBuilder.AddCheckConstraint(
            name: "ck_tool_calls_status",
            table: "tool_calls",
            sql:
            """
            status IN ('pending_approval', 'approved', 'denied',
                       'running', 'completed', 'failed', 'interrupted')
            """);
    }

    #endregion
}
