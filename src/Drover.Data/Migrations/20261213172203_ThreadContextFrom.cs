#nullable disable

namespace Drover.Data.Migrations;

/// <summary>
/// A person can clear a conversation's context when a provider refuses to read it. <c>threads.context_from_position</c>
/// is the place the model reads from: nothing at or before it is given to a model, and the messages themselves stay.
/// Null, as for every conversation before this, means the whole conversation is read.
/// </summary>
public partial class _20261213172203_ThreadContextFrom : Migration
{
    #region Public Methods

    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.AddColumn<int>(
            name: "context_from_position",
            table: "threads",
            type: "integer",
            nullable: true);

        // The application role updates only the columns of a thread it is granted, so the new one is granted here.
        migrationBuilder.Sql("GRANT UPDATE (context_from_position) ON threads TO drover_app;");
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropColumn(
            name: "context_from_position",
            table: "threads");
    }

    #endregion
}
