#nullable disable

namespace Drover.Data.Migrations;

/// <summary>
/// <c>connector_thread_approvals.scope</c> says what a once-per-conversation approval of a person's own computer
/// covers: <c>folder</c> or <c>screen</c>. It is part of the primary key, so the same bot in the same conversation
/// holds one of each and neither stands for the other. Every row written before this is a folder approval. The
/// table's policies, grants, foreign keys and ownership are untouched.
/// </summary>
public partial class _20261210134446_ConnectorApprovalScope : Migration
{
    #region Public Methods

    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropPrimaryKey(
            name: "pk_connector_thread_approvals",
            table: "connector_thread_approvals");

        migrationBuilder.AddColumn<string>(
            name: "scope",
            table: "connector_thread_approvals",
            type: "character varying(32)",
            maxLength: 32,
            nullable: false,
            defaultValue: "folder");

        migrationBuilder.AddPrimaryKey(
            name: "pk_connector_thread_approvals",
            table: "connector_thread_approvals",
            columns: new[] { "space_id", "connector_id", "thread_id", "bot_id", "scope" });

        migrationBuilder.AddCheckConstraint(
            name: "ck_connector_thread_approvals_scope",
            table: "connector_thread_approvals",
            sql: "scope IN ('folder', 'screen')");
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        // Without the column every row reads as a folder approval. A screen approval must never become one, so it is
        // removed: the person is asked again for the screen once the column is back.
        migrationBuilder.Sql("DELETE FROM connector_thread_approvals WHERE scope = 'screen';");

        migrationBuilder.DropPrimaryKey(
            name: "pk_connector_thread_approvals",
            table: "connector_thread_approvals");

        migrationBuilder.DropCheckConstraint(
            name: "ck_connector_thread_approvals_scope",
            table: "connector_thread_approvals");

        migrationBuilder.DropColumn(
            name: "scope",
            table: "connector_thread_approvals");

        migrationBuilder.AddPrimaryKey(
            name: "pk_connector_thread_approvals",
            table: "connector_thread_approvals",
            columns: new[] { "space_id", "connector_id", "thread_id", "bot_id" });
    }

    #endregion
}
