using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace Drover.Data.Migrations;

/// <inheritdoc />
public partial class _20261128160351_DailyBotReview : Migration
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
            sql: "origin IN ('chat', 'schedule', 'delegation', 'routine_check', 'daily_review')");

        migrationBuilder.AddCheckConstraint(
            name: "ck_bot_schedules_thread_mode",
            table: "bot_schedules",
            sql: "thread_mode IN ('new_thread', 'same_thread', 'only_when_needed', 'daily_review')");
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.Sql(
            """
            ALTER TABLE runs NO FORCE ROW LEVEL SECURITY;
            ALTER TABLE threads NO FORCE ROW LEVEL SECURITY;
            ALTER TABLE bot_schedules NO FORCE ROW LEVEL SECURITY;
            DO $$
            BEGIN
                IF EXISTS (
                    SELECT 1 FROM runs
                    JOIN threads ON threads.id = runs.thread_id AND threads.space_id = runs.space_id
                    WHERE threads.origin = 'daily_review' AND runs.trigger = 'schedule'
                      AND runs.status IN ('queued', 'running', 'waiting')
                ) THEN
                    RAISE EXCEPTION 'Finish or cancel active daily reviews before rolling back the migration.';
                END IF;
            END $$;
            UPDATE bot_schedules SET thread_mode = 'only_when_needed', enabled = false, next_run_at = NULL
            WHERE thread_mode = 'daily_review';
            UPDATE threads SET origin = 'routine_check' WHERE origin = 'daily_review';
            ALTER TABLE bot_schedules FORCE ROW LEVEL SECURITY;
            ALTER TABLE threads FORCE ROW LEVEL SECURITY;
            ALTER TABLE runs FORCE ROW LEVEL SECURITY;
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
            sql: "origin IN ('chat', 'schedule', 'delegation', 'routine_check')");

        migrationBuilder.AddCheckConstraint(
            name: "ck_bot_schedules_thread_mode",
            table: "bot_schedules",
            sql: "thread_mode IN ('new_thread', 'same_thread', 'only_when_needed')");
    }
}
