using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace Drover.Data.Migrations;

/// <summary>
/// A bot's own voice: the model and voice that read its replies aloud and hold its live calls. Null follows the
/// space's voice settings, so every bot stored before this migration keeps speaking as it did.
/// </summary>
[DbContext(typeof(DroverDbContext))]
[Migration("20261204120000_BotVoices")]
public partial class BotVoices : Migration
{
    #region Public Methods

    protected override void Up(MigrationBuilder migrationBuilder) =>
        migrationBuilder.AddColumn<string>(
            name: "voice",
            table: "bots",
            type: "jsonb",
            nullable: true);

    protected override void Down(MigrationBuilder migrationBuilder) =>
        migrationBuilder.DropColumn(name: "voice", table: "bots");

    #endregion
}
