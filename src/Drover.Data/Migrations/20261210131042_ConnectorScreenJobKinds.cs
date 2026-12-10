#nullable disable

namespace Drover.Data.Migrations;

/// <summary>
/// <c>connector_jobs.kind</c> takes the six screen jobs of a person's own computer: <c>screen_windows</c>,
/// <c>screen_look</c>, <c>screen_click</c>, <c>screen_type</c>, <c>screen_key</c> and <c>screen_scroll</c>. Only the
/// check constraint on the column changes: no table, column, policy, grant or ownership does.
/// </summary>
public partial class _20261210131042_ConnectorScreenJobKinds : Migration
{
    #region Public Methods

    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropCheckConstraint(
            name: "ck_connector_jobs_kind",
            table: "connector_jobs");

        migrationBuilder.AddCheckConstraint(
            name: "ck_connector_jobs_kind",
            table: "connector_jobs",
            sql: "kind IN ('run', 'read_file', 'write_file', 'list_files', 'agent', 'screen_windows', 'screen_look', 'screen_click', 'screen_type', 'screen_key', 'screen_scroll')");
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropCheckConstraint(
            name: "ck_connector_jobs_kind",
            table: "connector_jobs");

        // A job lives only while its tool call waits. One of a kind the older constraint refuses is removed, so the
        // constraint can be put back; its call then fails as a job whose row is gone does.
        migrationBuilder.Sql(
            "DELETE FROM connector_jobs WHERE kind IN ('screen_windows', 'screen_look', 'screen_click', 'screen_type', 'screen_key', 'screen_scroll');");

        migrationBuilder.AddCheckConstraint(
            name: "ck_connector_jobs_kind",
            table: "connector_jobs",
            sql: "kind IN ('run', 'read_file', 'write_file', 'list_files', 'agent')");
    }

    #endregion
}
