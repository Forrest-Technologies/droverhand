using System;
using System.Collections.Generic;
using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace Drover.Data.Migrations;

/// <inheritdoc />
public partial class _20261215005500_ProjectWorkspace : Migration
{
    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.AddColumn<List<Guid>>(
            name: "bot_ids",
            table: "projects",
            type: "uuid[]",
            nullable: false,
            defaultValueSql: "'{}'::uuid[]");

        migrationBuilder.AddColumn<string>(
            name: "description",
            table: "projects",
            type: "character varying(500)",
            maxLength: 500,
            nullable: false,
            defaultValue: "");
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropColumn(
            name: "bot_ids",
            table: "projects");

        migrationBuilder.DropColumn(
            name: "description",
            table: "projects");
    }
}
