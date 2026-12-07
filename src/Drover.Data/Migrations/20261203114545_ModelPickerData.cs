using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace Drover.Data.Migrations;

/// <inheritdoc />
[DbContext(typeof(DroverDbContext))]
[Migration("20261203114545_ModelPickerData")]
public partial class ModelPickerData : Migration
{
    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        // The conversation's own effort and web search. Null follows the bot, so every conversation stored before
        // this migration keeps following the bot's settings.
        migrationBuilder.AddColumn<string>(
            name: "reasoning_effort",
            table: "threads",
            type: "character varying(32)",
            maxLength: 32,
            nullable: true);

        migrationBuilder.AddColumn<string>(
            name: "web_search",
            table: "threads",
            type: "character varying(16)",
            maxLength: 16,
            nullable: true);

        migrationBuilder.AddCheckConstraint(
            name: "ck_threads_web_search",
            table: "threads",
            sql: "web_search IS NULL OR web_search IN ('off', 'automatic', 'on')");

        // The application role may update a thread only by column.
        migrationBuilder.Sql("GRANT UPDATE (reasoning_effort, web_search) ON threads TO drover_app;");

        migrationBuilder.CreateTable(
            name: "model_favorites",
            columns: table => new
            {
                space_id = table.Column<Guid>(type: "uuid", nullable: false),
                audience_user_id = table.Column<Guid>(type: "uuid", nullable: false),
                model_connection_id = table.Column<Guid>(type: "uuid", nullable: false),
                model = table.Column<string>(type: "character varying(200)", maxLength: 200, nullable: false),
                created_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false, defaultValueSql: "now()")
            },
            constraints: table =>
            {
                table.PrimaryKey("pk_model_favorites", x => new { x.space_id, x.audience_user_id, x.model_connection_id, x.model });
                table.CheckConstraint("ck_model_favorites_one_person", "audience_user_id <> '00000000-0000-0000-0000-000000000000'::uuid");
                table.ForeignKey(
                    name: "fk_model_favorites_model_connections_space_id_model_connection",
                    columns: x => new { x.space_id, x.model_connection_id },
                    principalTable: "model_connections",
                    principalColumns: new[] { "space_id", "id" },
                    onDelete: ReferentialAction.Cascade);
            });

        migrationBuilder.CreateIndex(
            name: "ix_model_favorites_space_id_model_connection_id",
            table: "model_favorites",
            columns: new[] { "space_id", "model_connection_id" });

        // A person's own favorites: space-owned, and readable only inside a transaction running for that one person.
        // The shared audience is refused twice over, by the check above and by the one-person policy.
        migrationBuilder.IsolateBySpace("model_favorites", audience: true);
        migrationBuilder.IsolateToOnePerson("model_favorites");
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropTable(
            name: "model_favorites");

        migrationBuilder.Sql("REVOKE UPDATE (reasoning_effort, web_search) ON threads FROM drover_app;");

        migrationBuilder.DropCheckConstraint(
            name: "ck_threads_web_search",
            table: "threads");

        migrationBuilder.DropColumn(
            name: "reasoning_effort",
            table: "threads");

        migrationBuilder.DropColumn(
            name: "web_search",
            table: "threads");
    }
}
