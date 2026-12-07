#nullable disable

namespace Drover.Data.Migrations;

public partial class LookJobs : Migration
{
    #region Overrides

    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.CreateTable(
            name: "look_jobs",
            columns: table => new
            {
                id = table.Column<Guid>(type: "uuid", nullable: false),
                space_id = table.Column<Guid>(type: "uuid", nullable: false),
                bot_id = table.Column<Guid>(type: "uuid", nullable: false),
                started_by_user_id = table.Column<Guid>(type: "uuid", nullable: false),
                status = table.Column<string>(type: "character varying(16)", maxLength: 16, nullable: false),
                step = table.Column<string>(type: "character varying(16)", maxLength: 16, nullable: false),
                description = table.Column<string>(type: "character varying(1500)", maxLength: 1500, nullable: false),
                source_file_id = table.Column<Guid>(type: "uuid", nullable: true),
                owns_source = table.Column<bool>(type: "boolean", nullable: false),
                model_connection_id = table.Column<Guid>(type: "uuid", nullable: true),
                model = table.Column<string>(type: "character varying(200)", maxLength: 200, nullable: true),
                problem = table.Column<string>(type: "character varying(500)", maxLength: 500, nullable: true),
                note = table.Column<string>(type: "character varying(500)", maxLength: 500, nullable: true),
                sheet_file_id = table.Column<Guid>(type: "uuid", nullable: true),
                still_file_id = table.Column<Guid>(type: "uuid", nullable: true),
                sheet = table.Column<string>(type: "jsonb", nullable: true),
                created_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false, defaultValueSql: "now()"),
                updated_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false, defaultValueSql: "now()")
            },
            constraints: table =>
            {
                table.PrimaryKey("pk_look_jobs", x => x.id);
                table.ForeignKey(
                    name: "fk_look_jobs_bots_space_id_bot_id",
                    columns: x => new { x.space_id, x.bot_id },
                    principalTable: "bots",
                    principalColumns: new[] { "space_id", "id" },
                    onDelete: ReferentialAction.Cascade);
            });

        migrationBuilder.CreateIndex(
            name: "ix_look_jobs_space_id_bot_id",
            table: "look_jobs",
            columns: new[] { "space_id", "bot_id" },
            unique: true);

        // A look job belongs to its bot's space, like the bot and the files it makes.
        migrationBuilder.IsolateBySpace("look_jobs");
    }

    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropTable(
            name: "look_jobs");
    }

    #endregion
}
