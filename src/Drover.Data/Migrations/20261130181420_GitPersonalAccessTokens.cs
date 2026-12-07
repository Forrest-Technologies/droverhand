using System;
using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace Drover.Data.Migrations;

/// <inheritdoc />
public partial class _20261130181420_GitPersonalAccessTokens : Migration
{
    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropCheckConstraint(
            name: "ck_secrets_kind",
            table: "secrets");

        migrationBuilder.AddColumn<Guid>(
            name: "token_secret_id",
            table: "git_accounts",
            type: "uuid",
            nullable: true);

        migrationBuilder.AddCheckConstraint(
            name: "ck_secrets_kind",
            table: "secrets",
            sql: "kind IN ('model_key', 'tool_header', 'oauth_tokens', 'oauth_client_secret', 'sandbox_provider_key', 'sandbox_token', 'push_key', 'sandbox_environment', 'decision_key', 'git_token')");
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropCheckConstraint(
            name: "ck_secrets_kind",
            table: "secrets");

        migrationBuilder.DropColumn(
            name: "token_secret_id",
            table: "git_accounts");

        migrationBuilder.AddCheckConstraint(
            name: "ck_secrets_kind",
            table: "secrets",
            sql: "kind IN ('model_key', 'tool_header', 'oauth_tokens', 'oauth_client_secret', 'sandbox_provider_key', 'sandbox_token', 'push_key', 'sandbox_environment', 'decision_key')");
    }
}
