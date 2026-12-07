using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace Drover.Data.Migrations;

/// <inheritdoc />
public partial class _20261128035009_QuietRoutines : Migration
{
    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropCheckConstraint(
            name: "ck_threads_origin",
            table: "threads");

        migrationBuilder.DropCheckConstraint(
            name: "ck_bot_schedules_thread_mode",
            table: "bot_schedules");

        migrationBuilder.AddCheckConstraint(
            name: "ck_threads_origin",
            table: "threads",
            sql: "origin IN ('chat', 'schedule', 'delegation', 'routine_check')");

        migrationBuilder.AddCheckConstraint(
            name: "ck_bot_schedules_thread_mode",
            table: "bot_schedules",
            sql: "thread_mode IN ('new_thread', 'same_thread', 'only_when_needed')");
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.Sql(
            """
            ALTER TABLE bot_schedules NO FORCE ROW LEVEL SECURITY;
            ALTER TABLE threads NO FORCE ROW LEVEL SECURITY;
            UPDATE bot_schedules SET thread_mode = 'new_thread', enabled = false, next_run_at = NULL
            WHERE thread_mode = 'only_when_needed';
            UPDATE threads SET origin = 'schedule' WHERE origin = 'routine_check';
            ALTER TABLE threads FORCE ROW LEVEL SECURITY;
            ALTER TABLE bot_schedules FORCE ROW LEVEL SECURITY;
            """);

        migrationBuilder.DropCheckConstraint(
            name: "ck_threads_origin",
            table: "threads");

        migrationBuilder.DropCheckConstraint(
            name: "ck_bot_schedules_thread_mode",
            table: "bot_schedules");

        migrationBuilder.AddCheckConstraint(
            name: "ck_threads_origin",
            table: "threads",
            sql: "origin IN ('chat', 'schedule', 'delegation')");

        migrationBuilder.AddCheckConstraint(
            name: "ck_bot_schedules_thread_mode",
            table: "bot_schedules",
            sql: "thread_mode IN ('new_thread', 'same_thread')");
    }
}
