using System;
using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace Drover.Data.Migrations;

/// <inheritdoc />
public partial class _20261130133307_ConversationModelConnections : Migration
{
    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.AddColumn<Guid>(
            name: "model_connection_id",
            table: "threads",
            type: "uuid",
            nullable: true);

        migrationBuilder.Sql("GRANT UPDATE (model_connection_id) ON threads TO drover_app;");
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.Sql("REVOKE UPDATE (model_connection_id) ON threads FROM drover_app;");

        migrationBuilder.DropColumn(
            name: "model_connection_id",
            table: "threads");
    }
}
