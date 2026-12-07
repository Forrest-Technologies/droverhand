using System;
using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace Drover.Data.Migrations;

/// <inheritdoc />
public partial class _20261130140000_RuleSuggestions : Migration
{
    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.AddColumn<bool>(
            name: "suggest_rules",
            table: "bots",
            type: "boolean",
            nullable: false,
            defaultValue: true);

        migrationBuilder.CreateTable(
            name: "rule_suggestions",
            columns: table => new
            {
                id = table.Column<Guid>(type: "uuid", nullable: false),
                space_id = table.Column<Guid>(type: "uuid", nullable: false),
                audience_user_id = table.Column<Guid>(type: "uuid", nullable: false),
                thread_id = table.Column<Guid>(type: "uuid", nullable: false),
                message_id = table.Column<Guid>(type: "uuid", nullable: false),
                bot_id = table.Column<Guid>(type: "uuid", nullable: false),
                user_id = table.Column<Guid>(type: "uuid", nullable: false),
                statement = table.Column<string>(type: "character varying(200)", maxLength: 200, nullable: false),
                statement_key = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: false),
                checkpoint = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                effect = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                tool_scope = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: true),
                status = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                closed_reason = table.Column<string>(type: "character varying(40)", maxLength: 40, nullable: true),
                rule_id = table.Column<Guid>(type: "uuid", nullable: true),
                created_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false, defaultValueSql: "now()"),
                decided_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: true)
            },
            constraints: table =>
            {
                table.PrimaryKey("pk_rule_suggestions", x => x.id);
                table.CheckConstraint("ck_rule_suggestions_statement", "char_length(statement) BETWEEN 1 AND 200");
                table.CheckConstraint("ck_rule_suggestions_statement_key", "statement_key ~ '^[0-9a-f]{64}$'");
                table.CheckConstraint("ck_rule_suggestions_checkpoint", "checkpoint IN ('before_tool', 'after_tool', 'before_reply', 'message_arrives')");
                table.CheckConstraint("ck_rule_suggestions_checkpoint_allowed", "checkpoint IN ('before_tool', 'before_reply')");
                table.CheckConstraint("ck_rule_suggestions_effect", "effect IN ('redact', 'ask', 'block', 'stop')");
                table.CheckConstraint("ck_rule_suggestions_effect_allowed", "effect IN ('ask', 'block', 'stop')");
                table.CheckConstraint("ck_rule_suggestions_status", "status IN ('waiting', 'added', 'declined', 'closed')");
                table.CheckConstraint("ck_rule_suggestions_tool_scope", "tool_scope IN ('changes', 'all')");
                table.CheckConstraint("ck_rule_suggestions_closed_reason", "closed_reason IS NULL OR closed_reason IN ('bot_removed', 'no_longer_editor', 'judged_rules_off')");
                table.ForeignKey(
                    name: "fk_rule_suggestions_asp_net_users_user_id",
                    column: x => x.user_id,
                    principalTable: "users",
                    principalColumn: "id",
                    onDelete: ReferentialAction.Restrict);
                table.ForeignKey(
                    name: "fk_rule_suggestions_bots_space_id_bot_id",
                    columns: x => new { x.space_id, x.bot_id },
                    principalTable: "bots",
                    principalColumns: new[] { "space_id", "id" },
                    onDelete: ReferentialAction.Restrict);
                table.ForeignKey(
                    name: "fk_rule_suggestions_messages_message_id_audience_user_id",
                    columns: x => new { x.space_id, x.message_id, x.audience_user_id },
                    principalTable: "messages",
                    principalColumns: new[] { "space_id", "id", "audience_user_id" },
                    onUpdate: ReferentialAction.Cascade,
                    onDelete: ReferentialAction.Cascade);
                table.ForeignKey(
                    name: "fk_rule_suggestions_threads_thread_id_audience_user_id",
                    columns: x => new { x.space_id, x.thread_id, x.audience_user_id },
                    principalTable: "threads",
                    principalColumns: new[] { "space_id", "id", "audience_user_id" },
                    onUpdate: ReferentialAction.Cascade,
                    onDelete: ReferentialAction.Cascade);
            });

        migrationBuilder.CreateIndex(
            name: "ix_rule_suggestions_space_id_bot_id_statement_key",
            table: "rule_suggestions",
            columns: new[] { "space_id", "bot_id", "statement_key" });

        migrationBuilder.CreateIndex(
            name: "ix_rule_suggestions_space_id_message_id",
            table: "rule_suggestions",
            columns: new[] { "space_id", "message_id" });

        migrationBuilder.CreateIndex(
            name: "ix_rule_suggestions_space_id_thread_id_audience_user_id",
            table: "rule_suggestions",
            columns: new[] { "space_id", "thread_id", "audience_user_id" });

        migrationBuilder.CreateIndex(
            name: "ix_rule_suggestions_space_id_message_id_audience_user_id",
            table: "rule_suggestions",
            columns: new[] { "space_id", "message_id", "audience_user_id" });


        migrationBuilder.CreateIndex(
            name: "ix_rule_suggestions_user_id",
            table: "rule_suggestions",
            columns: new[] { "user_id" });

        migrationBuilder.CreateIndex(
            name: "ux_rule_suggestions_waiting_thread",
            table: "rule_suggestions",
            columns: new[] { "space_id", "thread_id" },
            unique: true,
            filter: "status = 'waiting'");

        // A suggestion reaches exactly the people its message reaches, and keeps its space's rows apart.
        migrationBuilder.IsolateBySpace("rule_suggestions", audience: true);
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropTable(
            name: "rule_suggestions");

        migrationBuilder.DropColumn(
            name: "suggest_rules",
            table: "bots");
    }
}
