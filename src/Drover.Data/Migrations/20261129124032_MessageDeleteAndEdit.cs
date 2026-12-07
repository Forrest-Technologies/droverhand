using System;
using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace Drover.Data.Migrations;

/// <inheritdoc />
public partial class _20261129124032_MessageDeleteAndEdit : Migration
{
    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.AddColumn<DateTimeOffset>(
            name: "deleted_at",
            table: "messages",
            type: "timestamp with time zone",
            nullable: true);

        migrationBuilder.AddColumn<DateTimeOffset>(
            name: "edited_at",
            table: "messages",
            type: "timestamp with time zone",
            nullable: true);

        migrationBuilder.AddCheckConstraint(
            name: "ck_messages_deleted",
            table: "messages",
            sql: "deleted_at IS NULL OR shelved_at IS NOT NULL");
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropCheckConstraint(
            name: "ck_messages_deleted",
            table: "messages");

        migrationBuilder.DropColumn(
            name: "deleted_at",
            table: "messages");

        migrationBuilder.DropColumn(
            name: "edited_at",
            table: "messages");
    }
}
