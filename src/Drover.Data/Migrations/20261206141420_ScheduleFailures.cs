using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace Drover.Data.Migrations;

/// <summary>
/// A schedule counts the failed tries of its current due time, and may record that a send failed, that its message
/// still waits, that its time zone is unknown, or that it has no time left. A routine on with no next time is turned off.
/// </summary>
public partial class _20261206141420_ScheduleFailures : Migration
{
    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropCheckConstraint(
            name: "ck_bot_schedules_last_outcome",
            table: "bot_schedules");

        migrationBuilder.AddColumn<int>(
            name: "failed_attempts",
            table: "bot_schedules",
            type: "integer",
            nullable: false,
            defaultValue: 0);

        migrationBuilder.AddCheckConstraint(
            name: "ck_bot_schedules_last_outcome",
            table: "bot_schedules",
            sql: "last_outcome IN ('started', 'waiting_for_reply', 'bot_paused', 'bot_removed', 'owner_left', 'send_failed', 'still_waiting', 'time_zone_unknown', 'no_future_time')");

        // A routine saved with a time that never comes is on, has no next time, and never fires. It is turned off so
        // its row says so. The policies apply to the table's owner too, and a migration runs with no tenant, so the
        // owner reads past them for this one statement, and they are forced again before the transaction commits.
        migrationBuilder.Sql(
            """
            ALTER TABLE bot_schedules NO FORCE ROW LEVEL SECURITY;

            UPDATE bot_schedules SET enabled = false, last_outcome = 'no_future_time' WHERE enabled AND next_run_at IS NULL;

            ALTER TABLE bot_schedules FORCE ROW LEVEL SECURITY;
            """);
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        // The old constraint does not know the four new outcomes, so a row that holds one forgets it first.
        migrationBuilder.Sql(
            """
            ALTER TABLE bot_schedules NO FORCE ROW LEVEL SECURITY;

            UPDATE bot_schedules SET last_outcome = NULL
            WHERE last_outcome IN ('send_failed', 'still_waiting', 'time_zone_unknown', 'no_future_time');

            ALTER TABLE bot_schedules FORCE ROW LEVEL SECURITY;
            """);

        migrationBuilder.DropCheckConstraint(
            name: "ck_bot_schedules_last_outcome",
            table: "bot_schedules");

        migrationBuilder.DropColumn(
            name: "failed_attempts",
            table: "bot_schedules");

        migrationBuilder.AddCheckConstraint(
            name: "ck_bot_schedules_last_outcome",
            table: "bot_schedules",
            sql: "last_outcome IN ('started', 'waiting_for_reply', 'bot_paused', 'bot_removed', 'owner_left')");
    }
}
