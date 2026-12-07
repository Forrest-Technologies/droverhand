using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace Drover.Data.Migrations;

/// <inheritdoc />
public partial class _20261201023603_GitTokenNamesAndOwners : Migration
{
    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropIndex(
            name: "ix_git_accounts_space_id_host_external_id",
            table: "git_accounts");

        migrationBuilder.AddColumn<string>(
            name: "label",
            table: "git_accounts",
            type: "character varying(60)",
            maxLength: 60,
            nullable: true);

        migrationBuilder.AddColumn<bool>(
            name: "token_is_personal",
            table: "git_accounts",
            type: "boolean",
            nullable: false,
            defaultValue: false);

        migrationBuilder.CreateIndex(
            name: "ix_git_accounts_space_id_host_external_id",
            table: "git_accounts",
            columns: new[] { "space_id", "host", "external_id" },
            unique: true,
            filter: "token_secret_id IS NULL");

        migrationBuilder.CreateIndex(
            name: "ix_git_accounts_space_id_host_external_id_connected_by_user_id",
            table: "git_accounts",
            columns: new[] { "space_id", "host", "external_id", "connected_by_user_id" },
            unique: true,
            filter: "token_secret_id IS NOT NULL");
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropIndex(
            name: "ix_git_accounts_space_id_host_external_id",
            table: "git_accounts");

        migrationBuilder.DropIndex(
            name: "ix_git_accounts_space_id_host_external_id_connected_by_user_id",
            table: "git_accounts");

        migrationBuilder.DropColumn(
            name: "label",
            table: "git_accounts");

        migrationBuilder.DropColumn(
            name: "token_is_personal",
            table: "git_accounts");

        migrationBuilder.CreateIndex(
            name: "ix_git_accounts_space_id_host_external_id",
            table: "git_accounts",
            columns: new[] { "space_id", "host", "external_id" },
            unique: true);
    }
}
