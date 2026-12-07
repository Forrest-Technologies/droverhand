#nullable disable

namespace Drover.Data.Migrations;

/// <summary>
/// Instructions written once and added to every bot: a space's named blocks, a person's output style, and the switch
/// that keeps a space's blocks out of one bot. A space's default style is a member of its settings and needs no column.
/// </summary>
public partial class InstructionsForEveryBot : Migration
{
    #region Public Methods

    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.AddColumn<bool>(
            name: "ignores_space_instructions",
            table: "bots",
            type: "boolean",
            nullable: false,
            defaultValue: false);

        migrationBuilder.CreateTable(
            name: "space_instructions",
            columns: table => new
            {
                id = table.Column<Guid>(type: "uuid", nullable: false),
                space_id = table.Column<Guid>(type: "uuid", nullable: false),
                name = table.Column<string>(type: "character varying(100)", maxLength: 100, nullable: false),
                text = table.Column<string>(type: "character varying(8000)", maxLength: 8000, nullable: false),
                position = table.Column<int>(type: "integer", nullable: false),
                enabled = table.Column<bool>(type: "boolean", nullable: false, defaultValue: true),
                created_at = table.Column<DateTimeOffset>(
                    type: "timestamp with time zone",
                    nullable: false,
                    defaultValueSql: "now()"),
                updated_at = table.Column<DateTimeOffset>(
                    type: "timestamp with time zone",
                    nullable: false,
                    defaultValueSql: "now()"),
            },
            constraints: table =>
            {
                table.PrimaryKey("pk_space_instructions", row => row.id);
                table.CheckConstraint("ck_space_instructions_name", "char_length(btrim(name)) > 0");
                table.CheckConstraint("ck_space_instructions_position", "position >= 0");
            });

        migrationBuilder.CreateTable(
            name: "user_output_styles",
            columns: table => new
            {
                user_id = table.Column<Guid>(type: "uuid", nullable: false),
                text = table.Column<string>(type: "character varying(4000)", maxLength: 4000, nullable: false),
                updated_at = table.Column<DateTimeOffset>(
                    type: "timestamp with time zone",
                    nullable: false,
                    defaultValueSql: "now()"),
            },
            constraints: table =>
            {
                table.PrimaryKey("pk_user_output_styles", row => row.user_id);
                table.ForeignKey(
                    name: "fk_user_output_styles_users_user_id",
                    column: row => row.user_id,
                    principalTable: "users",
                    principalColumn: "id",
                    onDelete: ReferentialAction.Cascade);
            });

        migrationBuilder.CreateIndex(
            name: "ix_space_instructions_space_id_position",
            table: "space_instructions",
            columns: new[] { "space_id", "position" });

        migrationBuilder.IsolateBySpace("space_instructions");
        migrationBuilder.IsolateByUser("user_output_styles");
    }

    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropTable(name: "space_instructions");
        migrationBuilder.DropTable(name: "user_output_styles");
        migrationBuilder.DropColumn(name: "ignores_space_instructions", table: "bots");
    }

    #endregion
}
