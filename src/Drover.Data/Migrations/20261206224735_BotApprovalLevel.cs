using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace Drover.Data.Migrations;

/// <inheritdoc />
public partial class _20261206224735_BotApprovalLevel : Migration
{
    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.AddColumn<string>(
            name: "approval_level",
            table: "bots",
            type: "character varying(32)",
            maxLength: 32,
            nullable: true);

        migrationBuilder.AddCheckConstraint(
            name: "ck_bots_approval_level",
            table: "bots",
            sql: "approval_level IN ('ask_before_writes', 'ask_before_purchases', 'never_ask')");
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropCheckConstraint(
            name: "ck_bots_approval_level",
            table: "bots");

        migrationBuilder.DropColumn(
            name: "approval_level",
            table: "bots");
    }
}
