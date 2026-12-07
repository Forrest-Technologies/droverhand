using System;
using System.Collections.Generic;
using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace Drover.Data.Migrations;

/// <inheritdoc />
public partial class _20261206173136_SpaceRules : Migration
{
    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.AlterColumn<Guid>(
            name: "bot_id",
            table: "bot_rules",
            type: "uuid",
            nullable: true,
            oldClrType: typeof(Guid),
            oldType: "uuid");

        migrationBuilder.AddColumn<bool>(
            name: "locked",
            table: "bot_rules",
            type: "boolean",
            nullable: false,
            defaultValue: false);

        migrationBuilder.AddColumn<List<Guid>>(
            name: "off_for_bot_ids",
            table: "bot_rules",
            type: "uuid[]",
            nullable: false,
            defaultValueSql: "'{}'::uuid[]");

        migrationBuilder.AddCheckConstraint(
            name: "ck_bot_rules_locked_for_all",
            table: "bot_rules",
            sql: "NOT locked OR cardinality(off_for_bot_ids) = 0");

        migrationBuilder.AddCheckConstraint(
            name: "ck_bot_rules_space_only",
            table: "bot_rules",
            sql: "bot_id IS NULL OR (NOT locked AND cardinality(off_for_bot_ids) = 0)");
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropCheckConstraint(
            name: "ck_bot_rules_locked_for_all",
            table: "bot_rules");

        migrationBuilder.DropCheckConstraint(
            name: "ck_bot_rules_space_only",
            table: "bot_rules");

        migrationBuilder.DropColumn(
            name: "locked",
            table: "bot_rules");

        migrationBuilder.DropColumn(
            name: "off_for_bot_ids",
            table: "bot_rules");

        // A rule for all bots has no bot to belong to once bot_id is required again.
        migrationBuilder.Sql("DELETE FROM bot_rules WHERE bot_id IS NULL;");

        migrationBuilder.AlterColumn<Guid>(
            name: "bot_id",
            table: "bot_rules",
            type: "uuid",
            nullable: false,
            defaultValue: new Guid("00000000-0000-0000-0000-000000000000"),
            oldClrType: typeof(Guid),
            oldType: "uuid",
            oldNullable: true);
    }
}
