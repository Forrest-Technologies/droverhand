#nullable disable

namespace Drover.Data.Migrations;

/// <summary>
/// A person can let only chosen bots use one of their computers. <c>connectors.only_chosen_bots</c> is the switch, off
/// for every computer paired before this, so nothing changes for them. <c>connector_bots</c> holds the chosen bots: a
/// space-owned table with a single-person audience like the rest of the connector tables, gone with its computer or its
/// bot.
/// </summary>
public partial class _20261211172939_ConnectorChosenBots : Migration
{
    #region Public Methods

    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.AddColumn<bool>(
            name: "only_chosen_bots",
            table: "connectors",
            type: "boolean",
            nullable: false,
            defaultValue: false);

        migrationBuilder.CreateTable(
            name: "connector_bots",
            columns: table => new
            {
                space_id = table.Column<Guid>(type: "uuid", nullable: false),
                audience_user_id = table.Column<Guid>(type: "uuid", nullable: false),
                connector_id = table.Column<Guid>(type: "uuid", nullable: false),
                bot_id = table.Column<Guid>(type: "uuid", nullable: false)
            },
            constraints: table =>
            {
                table.PrimaryKey("pk_connector_bots", x => new { x.space_id, x.connector_id, x.audience_user_id, x.bot_id });
                table.CheckConstraint("ck_connector_bots_one_person", "audience_user_id <> sys.everyone()");
                table.ForeignKey(
                    name: "fk_connector_bots_bots_space_id_bot_id",
                    columns: x => new { x.space_id, x.bot_id },
                    principalTable: "bots",
                    principalColumns: new[] { "space_id", "id" },
                    onDelete: ReferentialAction.Cascade);
                table.ForeignKey(
                    name: "fk_connector_bots_connectors",
                    columns: x => new { x.space_id, x.connector_id, x.audience_user_id },
                    principalTable: "connectors",
                    principalColumns: new[] { "space_id", "id", "audience_user_id" },
                    onDelete: ReferentialAction.Cascade);
            });

        migrationBuilder.CreateIndex(
            name: "ix_connector_bots_space_id_bot_id",
            table: "connector_bots",
            columns: new[] { "space_id", "bot_id" });

        migrationBuilder.IsolateBySpace("connector_bots", audience: true);
        migrationBuilder.IsolateToOnePerson("connector_bots");
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropTable(
            name: "connector_bots");

        migrationBuilder.DropColumn(
            name: "only_chosen_bots",
            table: "connectors");
    }

    #endregion
}
