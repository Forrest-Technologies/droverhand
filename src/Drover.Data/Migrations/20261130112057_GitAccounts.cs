using System;
using System.Collections.Generic;
using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace Drover.Data.Migrations;

/// <inheritdoc />
public partial class _20261130112057_GitAccounts : Migration
{
    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.CreateTable(
            name: "git_accounts",
            columns: table => new
            {
                id = table.Column<Guid>(type: "uuid", nullable: false),
                space_id = table.Column<Guid>(type: "uuid", nullable: false),
                host = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                external_id = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: false),
                login = table.Column<string>(type: "character varying(39)", maxLength: 39, nullable: false),
                kind = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                connected_by_user_id = table.Column<Guid>(type: "uuid", nullable: false),
                connected_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false, defaultValueSql: "now()")
            },
            constraints: table =>
            {
                table.PrimaryKey("pk_git_accounts", x => x.id);
                table.UniqueConstraint("ak_git_accounts_space_id_id", x => new { x.space_id, x.id });
                table.CheckConstraint("ck_git_accounts_host", "host ~ '^[a-z][a-z0-9_]{0,31}$'");
                table.CheckConstraint("ck_git_accounts_kind", "kind IN ('user', 'organization')");
                table.CheckConstraint("ck_git_accounts_login", "login ~ '^[a-z0-9](?:[a-z0-9-]{0,38})$'");
                table.ForeignKey(
                    name: "fk_git_accounts_asp_net_users_connected_by_user_id",
                    column: x => x.connected_by_user_id,
                    principalTable: "users",
                    principalColumn: "id",
                    onDelete: ReferentialAction.Restrict);
            });

        migrationBuilder.CreateTable(
            name: "git_access",
            columns: table => new
            {
                space_id = table.Column<Guid>(type: "uuid", nullable: false),
                git_account_id = table.Column<Guid>(type: "uuid", nullable: false),
                bot_id = table.Column<Guid>(type: "uuid", nullable: false),
                access = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                repositories = table.Column<List<string>>(type: "text[]", nullable: false, defaultValueSql: "'{}'::text[]"),
                granted_by_user_id = table.Column<Guid>(type: "uuid", nullable: false),
                granted_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false, defaultValueSql: "now()")
            },
            constraints: table =>
            {
                table.PrimaryKey("pk_git_access", x => new { x.space_id, x.git_account_id, x.bot_id });
                table.CheckConstraint("ck_git_access_access", "access IN ('read', 'write')");
                table.CheckConstraint("ck_git_access_repositories", "cardinality(repositories) <= 100");
                table.ForeignKey(
                    name: "fk_git_access_asp_net_users_granted_by_user_id",
                    column: x => x.granted_by_user_id,
                    principalTable: "users",
                    principalColumn: "id",
                    onDelete: ReferentialAction.Restrict);
                table.ForeignKey(
                    name: "fk_git_access_bots_space_id_bot_id",
                    columns: x => new { x.space_id, x.bot_id },
                    principalTable: "bots",
                    principalColumns: new[] { "space_id", "id" },
                    onDelete: ReferentialAction.Restrict);
                table.ForeignKey(
                    name: "fk_git_access_git_accounts_space_id_git_account_id",
                    columns: x => new { x.space_id, x.git_account_id },
                    principalTable: "git_accounts",
                    principalColumns: new[] { "space_id", "id" },
                    onDelete: ReferentialAction.Cascade);
            });

        migrationBuilder.CreateIndex(
            name: "ix_git_access_granted_by_user_id",
            table: "git_access",
            column: "granted_by_user_id");

        migrationBuilder.CreateIndex(
            name: "ix_git_access_space_id_bot_id",
            table: "git_access",
            columns: new[] { "space_id", "bot_id" });

        migrationBuilder.CreateIndex(
            name: "ix_git_accounts_connected_by_user_id",
            table: "git_accounts",
            column: "connected_by_user_id");

        migrationBuilder.CreateIndex(
            name: "ix_git_accounts_space_id_host_external_id",
            table: "git_accounts",
            columns: new[] { "space_id", "host", "external_id" },
            unique: true);

        // Connected git accounts and their use by bots are space-owned: row-level security keeps one space
        // from reading or writing another's.
        migrationBuilder.IsolateBySpace("git_accounts");
        migrationBuilder.IsolateBySpace("git_access");
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropTable(
            name: "git_access");

        migrationBuilder.DropTable(
            name: "git_accounts");
    }
}
