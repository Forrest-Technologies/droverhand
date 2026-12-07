#nullable disable

namespace Drover.Data.Migrations;

/// <summary>
/// Planning passes. A person's initiative row remembers what the last change check compared, which read tools they
/// marked as change feeds, and when the last pass started. <c>sys.claim_due_initiative</c> claims the rows whose next
/// check or brief time has come, across spaces, the way <c>sys.claim_due_schedules</c> claims schedules. A pass is a
/// run with its own trigger in a thread with its own origin.
/// </summary>
[DbContext(typeof(DroverDbContext))]
[Migration("20261203090000_InitiativePasses")]
public partial class InitiativePasses : Migration
{
    #region Public Methods

    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.AddColumn<string>(
            name: "change_feeds",
            table: "bot_initiative",
            type: "jsonb",
            nullable: false,
            defaultValueSql: "'[]'::jsonb");

        migrationBuilder.AddColumn<string>(
            name: "fingerprint",
            table: "bot_initiative",
            type: "character varying(64)",
            maxLength: 64,
            nullable: true);

        migrationBuilder.AddColumn<DateTimeOffset>(
            name: "plan_seen_at",
            table: "bot_initiative",
            type: "timestamp with time zone",
            nullable: true);

        migrationBuilder.AddColumn<DateTimeOffset>(
            name: "last_pass_at",
            table: "bot_initiative",
            type: "timestamp with time zone",
            nullable: true);

        migrationBuilder.DropCheckConstraint(name: "ck_runs_trigger", table: "runs");
        migrationBuilder.AddCheckConstraint(
            name: "ck_runs_trigger",
            table: "runs",
            sql: "trigger IN ('message', 'schedule', 'delegation', 'initiative')");

        migrationBuilder.DropCheckConstraint(name: "ck_threads_origin", table: "threads");
        migrationBuilder.AddCheckConstraint(
            name: "ck_threads_origin",
            table: "threads",
            sql: "origin IN ('chat', 'schedule', 'delegation', 'routine_check', 'daily_review', 'initiative')");

        // People who set initiative up before this release have no next check and no brief time, and a row with none is
        // never claimed, so they would get no pass until they saved their settings again. Give each person who has
        // initiative on a first check one interval from now (the same 15 minutes saving settings uses), and a brief time
        // on their next weekday where they chose a time zone. A row still counting its days in UTC with no brief time is
        // the one the first conversation made and the person has not saved over: the settings page shows that row in the
        // person's own zone, and it keeps doing so only while the row has no brief time, so it is left without one.
        migrationBuilder.Sql(
            """
            ALTER TABLE bot_initiative NO FORCE ROW LEVEL SECURITY;
            UPDATE bot_initiative
            SET next_check_at = now() + interval '15 minutes'
            WHERE level <> 'off' AND next_check_at IS NULL;
            UPDATE bot_initiative AS i
            SET next_brief_at = (
                SELECT min((local_day::date + i.brief_time) AT TIME ZONE zone.name)
                FROM (SELECT COALESCE(
                          (SELECT name FROM pg_timezone_names WHERE name = i.quiet_hours ->> 'time_zone'), 'UTC') AS name) AS zone,
                     generate_series(
                         (now() AT TIME ZONE zone.name)::date::timestamp,
                         (now() AT TIME ZONE zone.name)::date::timestamp + interval '7 days',
                         interval '1 day') AS local_day
                WHERE extract(isodow FROM local_day) < 6
                  AND (local_day::date + i.brief_time) AT TIME ZONE zone.name > now())
            WHERE i.level <> 'off' AND i.next_brief_at IS NULL AND i.quiet_hours ->> 'time_zone' <> 'UTC';
            ALTER TABLE bot_initiative FORCE ROW LEVEL SECURITY;
            """);

        migrationBuilder.CreateIndex(
            name: "ix_bot_initiative_next_check_at",
            table: "bot_initiative",
            column: "next_check_at",
            filter: "level <> 'off' AND next_check_at IS NOT NULL");

        migrationBuilder.CreateIndex(
            name: "ix_bot_initiative_next_brief_at",
            table: "bot_initiative",
            column: "next_brief_at",
            filter: "level <> 'off' AND next_brief_at IS NOT NULL");

        // What the function reads and changes, by column, and nothing else: never the plan, the budget, or the topics.
        migrationBuilder.Sql(
            """
            GRANT SELECT (space_id, bot_id, audience_user_id, level, paused_until, next_check_at, next_brief_at)
                ON bot_initiative TO drover_system;
            GRANT UPDATE (next_check_at, next_brief_at) ON bot_initiative TO drover_system;
            """);

        // A person's check or brief time comes due whether or not anyone is signed in, so finding the rows has no
        // tenant. The claim and the move of the due times are one statement, so two servers never claim one row for
        // one due time. The caller writes the real next times inside the person's own tenant scope and starts nothing
        // unless the row still holds its claim. A paused person, or one whose level is off, is never claimed. Both
        // moments are checked against the database's own clock, as for schedules. Ids and one flag only.
        migrationBuilder.CreateSystemFunction(
            "claim_due_initiative",
            [("at_time", "timestamp with time zone"), ("claim_until", "timestamp with time zone"), ("max_rows", "integer")],
            "TABLE (space_id uuid, bot_id uuid, audience_user_id uuid, brief_due boolean)",
            """
            #variable_conflict use_column
            BEGIN
              RETURN QUERY
              WITH picked AS (
                SELECT i.space_id AS picked_space, i.bot_id AS picked_bot, i.audience_user_id AS picked_person,
                       (i.next_brief_at IS NOT NULL AND i.next_brief_at <= at_time) AS picked_brief
                FROM public.bot_initiative i
                WHERE i.level <> 'off'
                  AND (i.paused_until IS NULL OR i.paused_until <= at_time)
                  AND (i.next_check_at <= at_time OR i.next_brief_at <= at_time)
                  AND at_time BETWEEN now() - interval '1 hour' AND now() + interval '1 minute'
                  AND claim_until >= at_time + interval '1 second'
                  AND claim_until <= now() + interval '1 hour'
                ORDER BY least(i.next_check_at, i.next_brief_at), i.space_id, i.bot_id, i.audience_user_id
                LIMIT greatest(max_rows, 0)
                FOR UPDATE OF i SKIP LOCKED),
              claimed AS (
                UPDATE public.bot_initiative
                SET next_check_at = CASE WHEN bot_initiative.next_check_at <= at_time THEN claim_until ELSE bot_initiative.next_check_at END,
                    next_brief_at = CASE WHEN bot_initiative.next_brief_at <= at_time THEN claim_until ELSE bot_initiative.next_brief_at END
                FROM picked
                WHERE bot_initiative.space_id = picked.picked_space
                  AND bot_initiative.bot_id = picked.picked_bot
                  AND bot_initiative.audience_user_id = picked.picked_person
                RETURNING picked.picked_space AS claimed_space, picked.picked_bot AS claimed_bot,
                          picked.picked_person AS claimed_person, picked.picked_brief AS claimed_brief),
              logged AS (
                INSERT INTO sys.audit (function_name, caller, row_count)
                SELECT 'claim_due_initiative', session_user, count(*)::integer FROM claimed)
              SELECT claimed_space, claimed_bot, claimed_person, claimed_brief FROM claimed;
            END;
            """);
    }

    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropSystemFunction(
            "claim_due_initiative",
            "timestamp with time zone, timestamp with time zone, integer");
        migrationBuilder.Sql(
            """
            REVOKE UPDATE (next_check_at, next_brief_at) ON bot_initiative FROM drover_system;
            REVOKE SELECT (space_id, bot_id, audience_user_id, level, paused_until, next_check_at, next_brief_at)
                ON bot_initiative FROM drover_system;
            """);

        migrationBuilder.DropIndex(name: "ix_bot_initiative_next_brief_at", table: "bot_initiative");
        migrationBuilder.DropIndex(name: "ix_bot_initiative_next_check_at", table: "bot_initiative");

        migrationBuilder.Sql(
            """
            ALTER TABLE runs NO FORCE ROW LEVEL SECURITY;
            ALTER TABLE threads NO FORCE ROW LEVEL SECURITY;
            DO $$
            BEGIN
                IF EXISTS (SELECT 1 FROM runs WHERE trigger = 'initiative' AND status IN ('queued', 'running', 'waiting')) THEN
                    RAISE EXCEPTION 'Finish or cancel active planning passes before rolling back the migration.';
                END IF;
            END $$;
            UPDATE runs SET trigger = 'schedule' WHERE trigger = 'initiative';
            UPDATE threads SET origin = 'routine_check' WHERE origin = 'initiative';
            ALTER TABLE threads FORCE ROW LEVEL SECURITY;
            ALTER TABLE runs FORCE ROW LEVEL SECURITY;
            """);
        migrationBuilder.DropCheckConstraint(name: "ck_threads_origin", table: "threads");
        migrationBuilder.AddCheckConstraint(
            name: "ck_threads_origin",
            table: "threads",
            sql: "origin IN ('chat', 'schedule', 'delegation', 'routine_check', 'daily_review')");
        migrationBuilder.DropCheckConstraint(name: "ck_runs_trigger", table: "runs");
        migrationBuilder.AddCheckConstraint(
            name: "ck_runs_trigger",
            table: "runs",
            sql: "trigger IN ('message', 'schedule', 'delegation')");

        migrationBuilder.DropColumn(name: "last_pass_at", table: "bot_initiative");
        migrationBuilder.DropColumn(name: "plan_seen_at", table: "bot_initiative");
        migrationBuilder.DropColumn(name: "fingerprint", table: "bot_initiative");
        migrationBuilder.DropColumn(name: "change_feeds", table: "bot_initiative");
    }

    #endregion
}
