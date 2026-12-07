#nullable disable

namespace Drover.Data.Migrations;

/// <summary>
/// A routine can be started by a call from another system. A routine's trigger is a time or a call; a call routine has
/// an address key, the hash of its secret, and the counts of today's calls and of the current hour's. Finding the
/// routine a call names crosses spaces, so it goes through <c>sys.find_call_routine</c>, which returns ids only.
/// </summary>
public partial class RoutineCalls : Migration
{
    #region Public Methods

    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropCheckConstraint(
            name: "ck_bot_schedules_last_outcome",
            table: "bot_schedules");

        migrationBuilder.AddColumn<DateTimeOffset>(
            name: "call_hour_started_at",
            table: "bot_schedules",
            type: "timestamp with time zone",
            nullable: true);

        migrationBuilder.AddColumn<string>(
            name: "call_key",
            table: "bot_schedules",
            type: "character varying(64)",
            maxLength: 64,
            nullable: true);

        migrationBuilder.AddColumn<byte[]>(
            name: "call_secret_hash",
            table: "bot_schedules",
            type: "bytea",
            nullable: true);

        migrationBuilder.AddColumn<DateOnly>(
            name: "calls_day",
            table: "bot_schedules",
            type: "date",
            nullable: true);

        migrationBuilder.AddColumn<int>(
            name: "calls_refused_today",
            table: "bot_schedules",
            type: "integer",
            nullable: false,
            defaultValue: 0);

        migrationBuilder.AddColumn<int>(
            name: "calls_this_hour",
            table: "bot_schedules",
            type: "integer",
            nullable: false,
            defaultValue: 0);

        migrationBuilder.AddColumn<int>(
            name: "calls_today",
            table: "bot_schedules",
            type: "integer",
            nullable: false,
            defaultValue: 0);

        migrationBuilder.AddColumn<string>(
            name: "trigger",
            table: "bot_schedules",
            type: "character varying(32)",
            maxLength: 32,
            nullable: false,
            defaultValue: "time");

        migrationBuilder.CreateIndex(
            name: "ix_bot_schedules_call_key",
            table: "bot_schedules",
            column: "call_key",
            unique: true,
            filter: "call_key IS NOT NULL");

        migrationBuilder.AddCheckConstraint(
            name: "ck_bot_schedules_call",
            table: "bot_schedules",
            sql: "(trigger = 'call' AND call_key IS NOT NULL AND call_secret_hash IS NOT NULL AND cron = '' AND next_run_at IS NULL) OR (trigger = 'time' AND call_key IS NULL AND call_secret_hash IS NULL)");

        migrationBuilder.AddCheckConstraint(
            name: "ck_bot_schedules_last_outcome",
            table: "bot_schedules",
            sql: "last_outcome IN ('started', 'waiting_for_reply', 'bot_paused', 'bot_removed', 'owner_left', 'send_failed', 'still_waiting', 'time_zone_unknown', 'no_future_time', 'calls_over_rate', 'owner_not_admin')");

        migrationBuilder.AddCheckConstraint(
            name: "ck_bot_schedules_trigger",
            table: "bot_schedules",
            sql: "trigger IN ('time', 'call')");

        // What the function reads, by column, and nothing else: never the secret's hash, the prompt, or the counts.
        migrationBuilder.Sql("GRANT SELECT (call_key, trigger) ON bot_schedules TO drover_system;");

        // A call from another system names a routine by its address and carries no space and no person, so finding the
        // routine has no tenant. Only an enabled call routine matches; a time routine, a turned-off routine, and an
        // unknown key all return no row, alike. The secret is checked afterwards, inside the routine's own tenant
        // scope as its owner, so the hash never leaves the tenant's rows. Ids only. The audit row is written only when a
        // routine was found: anyone may call an address, so a row for every unknown key would let a stranger grow
        // sys.audit without limit. It cannot wait for the secret to match, because the application role may not write
        // sys.audit and a second function only for that would widen the sys path.
        migrationBuilder.CreateSystemFunction(
            "find_call_routine",
            [("routine_key", "text")],
            "TABLE (space_id uuid, schedule_id uuid, owner_user_id uuid)",
            """
            #variable_conflict use_column
            BEGIN
              RETURN QUERY
              WITH found AS (
                SELECT s.space_id AS found_space, s.id AS found_schedule, s.owner_user_id AS found_owner
                FROM public.bot_schedules s
                WHERE s.trigger = 'call'
                  AND s.enabled
                  AND s.call_key = routine_key
                LIMIT 1),
              logged AS (
                INSERT INTO sys.audit (function_name, caller, row_count)
                SELECT 'find_call_routine', session_user, count(*)::integer FROM found HAVING count(*) > 0)
              SELECT found_space, found_schedule, found_owner FROM found;
            END;
            """);
    }

    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropSystemFunction("find_call_routine", "text");
        migrationBuilder.Sql("REVOKE SELECT (call_key, trigger) ON bot_schedules FROM drover_system;");

        migrationBuilder.DropIndex(
            name: "ix_bot_schedules_call_key",
            table: "bot_schedules");

        migrationBuilder.DropCheckConstraint(
            name: "ck_bot_schedules_call",
            table: "bot_schedules");

        migrationBuilder.DropCheckConstraint(
            name: "ck_bot_schedules_last_outcome",
            table: "bot_schedules");

        migrationBuilder.DropCheckConstraint(
            name: "ck_bot_schedules_trigger",
            table: "bot_schedules");

        migrationBuilder.DropColumn(
            name: "call_hour_started_at",
            table: "bot_schedules");

        migrationBuilder.DropColumn(
            name: "call_key",
            table: "bot_schedules");

        migrationBuilder.DropColumn(
            name: "call_secret_hash",
            table: "bot_schedules");

        migrationBuilder.DropColumn(
            name: "calls_day",
            table: "bot_schedules");

        migrationBuilder.DropColumn(
            name: "calls_refused_today",
            table: "bot_schedules");

        migrationBuilder.DropColumn(
            name: "calls_this_hour",
            table: "bot_schedules");

        migrationBuilder.DropColumn(
            name: "calls_today",
            table: "bot_schedules");

        migrationBuilder.DropColumn(
            name: "trigger",
            table: "bot_schedules");

        migrationBuilder.AddCheckConstraint(
            name: "ck_bot_schedules_last_outcome",
            table: "bot_schedules",
            sql: "last_outcome IN ('started', 'waiting_for_reply', 'bot_paused', 'bot_removed', 'owner_left', 'send_failed', 'still_waiting', 'time_zone_unknown', 'no_future_time')");
    }

    #endregion
}
