using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace Drover.Data.Migrations;

/// <inheritdoc />
public partial class TalkingAvatarProviderKey : Migration
{
    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropCheckConstraint(
            name: "ck_secrets_kind",
            table: "secrets");

        migrationBuilder.CreateIndex(
            name: "ix_secrets_space_talking_avatar_key",
            table: "secrets",
            column: "space_id",
            unique: true,
            filter: "kind = 'talking_avatar_key'");

        migrationBuilder.AddCheckConstraint(
            name: "ck_secrets_kind",
            table: "secrets",
            sql: "kind IN ('model_key', 'tool_header', 'oauth_tokens', 'oauth_client_secret', 'sandbox_provider_key', 'sandbox_token', 'push_key', 'sandbox_environment', 'decision_key', 'git_token', 'phone_caller_key', 'simli_key', 'talking_avatar_key')");
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropIndex(
            name: "ix_secrets_space_talking_avatar_key",
            table: "secrets");

        migrationBuilder.DropCheckConstraint(
            name: "ck_secrets_kind",
            table: "secrets");

        migrationBuilder.AddCheckConstraint(
            name: "ck_secrets_kind",
            table: "secrets",
            sql: "kind IN ('model_key', 'tool_header', 'oauth_tokens', 'oauth_client_secret', 'sandbox_provider_key', 'sandbox_token', 'push_key', 'sandbox_environment', 'decision_key', 'git_token', 'phone_caller_key', 'simli_key')");
    }
}
