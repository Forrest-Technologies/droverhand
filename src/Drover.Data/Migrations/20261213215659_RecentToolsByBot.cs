using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace Drover.Data.Migrations;

/// <inheritdoc />
public partial class _20261213215659_RecentToolsByBot : Migration
{
    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropIndex(
            name: "ix_runs_space_id_bot_id",
            table: "runs");

        migrationBuilder.CreateIndex(
            name: "ix_runs_space_id_bot_id_started_at",
            table: "runs",
            columns: new[] { "space_id", "bot_id", "started_at" });
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropIndex(
            name: "ix_runs_space_id_bot_id_started_at",
            table: "runs");

        migrationBuilder.CreateIndex(
            name: "ix_runs_space_id_bot_id",
            table: "runs",
            columns: new[] { "space_id", "bot_id" });
    }
}
