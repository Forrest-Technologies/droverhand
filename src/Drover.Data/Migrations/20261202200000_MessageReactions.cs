#nullable disable

namespace Drover.Data.Migrations;

[DbContext(typeof(DroverDbContext))]
[Migration("20261202200000_MessageReactions")]
public sealed class MessageReactions : Migration
{
    #region Overrides

    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.CreateTable(
            name: "message_reactions",
            columns: table => new
            {
                id = table.Column<Guid>(type: "uuid", nullable: false),
                space_id = table.Column<Guid>(type: "uuid", nullable: false),
                audience_user_id = table.Column<Guid>(type: "uuid", nullable: false),
                thread_id = table.Column<Guid>(type: "uuid", nullable: false),
                message_id = table.Column<Guid>(type: "uuid", nullable: false),
                reactor_user_id = table.Column<Guid>(type: "uuid", nullable: true),
                reactor_bot_id = table.Column<Guid>(type: "uuid", nullable: true),
                key = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                note = table.Column<string>(type: "character varying(500)", maxLength: 500, nullable: true),
                reason = table.Column<string>(type: "character varying(500)", maxLength: 500, nullable: true),
                created_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false, defaultValueSql: "now()")
            },
            constraints: table =>
            {
                table.PrimaryKey("pk_message_reactions", x => x.id);
                table.CheckConstraint("ck_message_reactions_reactor", "(reactor_user_id IS NULL) <> (reactor_bot_id IS NULL)");
                table.ForeignKey(
                    name: "fk_message_reactions_asp_net_users_reactor_user_id",
                    column: x => x.reactor_user_id,
                    principalTable: "users",
                    principalColumn: "id",
                    onDelete: ReferentialAction.Restrict);
                table.ForeignKey(
                    name: "fk_message_reactions_messages_message_id_audience_user_id",
                    columns: x => new { x.space_id, x.message_id, x.audience_user_id },
                    principalTable: "messages",
                    principalColumns: new[] { "space_id", "id", "audience_user_id" },
                    onUpdate: ReferentialAction.Cascade,
                    onDelete: ReferentialAction.Cascade);
            });

        migrationBuilder.CreateIndex(
            name: "ix_message_reactions_space_id_message_id",
            table: "message_reactions",
            columns: new[] { "space_id", "message_id" });

        migrationBuilder.CreateIndex(
            name: "ix_message_reactions_space_id_message_id_audience_user_id",
            table: "message_reactions",
            columns: new[] { "space_id", "message_id", "audience_user_id" });

        migrationBuilder.CreateIndex(
            name: "ix_message_reactions_space_id_message_id_reactor_user_id_key",
            table: "message_reactions",
            columns: new[] { "space_id", "message_id", "reactor_user_id", "key" },
            unique: true,
            filter: "reactor_user_id IS NOT NULL");

        migrationBuilder.CreateIndex(
            name: "ix_message_reactions_space_id_message_id_reactor_bot_id_key",
            table: "message_reactions",
            columns: new[] { "space_id", "message_id", "reactor_bot_id", "key" },
            unique: true,
            filter: "reactor_bot_id IS NOT NULL");

        migrationBuilder.CreateIndex(
            name: "ix_message_reactions_reactor_user_id",
            table: "message_reactions",
            column: "reactor_user_id");

        // A reaction reaches exactly the people its message reaches, and keeps its space's rows apart.
        migrationBuilder.IsolateBySpace("message_reactions", audience: true);
        migrationBuilder.Sql("REVOKE UPDATE ON message_reactions FROM drover_app;");
    }

    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropTable(
            name: "message_reactions");
    }

    #endregion
}
