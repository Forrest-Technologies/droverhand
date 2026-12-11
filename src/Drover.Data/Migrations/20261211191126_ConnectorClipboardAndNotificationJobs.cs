#nullable disable

namespace Drover.Data.Migrations;

/// <summary>
/// <c>connector_jobs.kind</c> takes <c>screen_clipboard_read</c> and <c>screen_clipboard_write</c>, the jobs that read
/// and replace the clipboard of a person's own computer or phone, and <c>screen_notifications</c>, the job that reads the
/// notifications showing on a person's own phone as text. Only the check constraint on the column changes: no table,
/// column, policy, grant or ownership does.
/// </summary>
public partial class _20261211191126_ConnectorClipboardAndNotificationJobs : Migration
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
            sql: "kind IN ('run', 'read_file', 'write_file', 'list_files', 'agent', 'screen_windows', 'screen_look', 'screen_click', 'screen_type', 'screen_key', 'screen_scroll', 'screen_open', 'screen_clipboard_read', 'screen_clipboard_write', 'screen_notifications')");
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropCheckConstraint(
            name: "ck_connector_jobs_kind",
            table: "connector_jobs");

        // A job lives only while its tool call waits. One the older constraint refuses is removed, so the constraint
        // can be put back; its call then fails as a job whose row is gone does.
        migrationBuilder.Sql("DELETE FROM connector_jobs WHERE kind IN ('screen_clipboard_read', 'screen_clipboard_write', 'screen_notifications');");

        migrationBuilder.AddCheckConstraint(
            name: "ck_connector_jobs_kind",
            table: "connector_jobs",
            sql: "kind IN ('run', 'read_file', 'write_file', 'list_files', 'agent', 'screen_windows', 'screen_look', 'screen_click', 'screen_type', 'screen_key', 'screen_scroll', 'screen_open')");
    }

    #endregion
}
