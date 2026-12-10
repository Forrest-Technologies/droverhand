#nullable disable

namespace Drover.Data.Migrations;

/// <summary>
/// <c>connectors.screen</c>: the screen a person's computer offers, as its primary display's <c>width</c> and
/// <c>height</c> in pixels and its <c>platform</c>. Null, the value of every existing row, means the computer offers
/// no screen. Only the computer itself reports it, through <c>PUT /api/connector/state</c>. A column on a table that
/// is already isolated by space and by person: no policy, grant or ownership changes.
/// </summary>
public partial class _20261210120000_ConnectorScreen : Migration
{
    #region Public Methods

    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.AddColumn<string>(
            name: "screen",
            table: "connectors",
            type: "jsonb",
            nullable: true);
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropColumn(
            name: "screen",
            table: "connectors");
    }

    #endregion
}
