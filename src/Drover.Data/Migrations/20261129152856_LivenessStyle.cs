using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace Drover.Data.Migrations;

/// <inheritdoc />
public partial class _20261129152856_LivenessStyle : Migration
{
    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.AddColumn<string>(
            name: "liveness",
            table: "user_appearance",
            type: "character varying(20)",
            maxLength: 20,
            nullable: false,
            defaultValue: "trail-ticker");
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropColumn(
            name: "liveness",
            table: "user_appearance");
    }
}
