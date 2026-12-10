#nullable disable

namespace Drover.Data.Migrations;

/// <summary>
/// A routine can be started by an email to its own address. An email routine has the hash of its address local part,
/// the sender rule that decides who may write to it, and the addresses or domains it lists. A message arrives with an
/// address and no space, so finding the routine crosses spaces through <c>sys.find_email_routine</c>, which takes the
/// hash and returns ids only. A dropped delivery joins the existing delivery log as one more outcome.
/// </summary>
public partial class EmailTrigger : Migration
{
    #region Public Methods

    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropIndex(
            name: "ix_routine_deliveries_log",
            table: "routine_deliveries");

        migrationBuilder.DropCheckConstraint(
            name: "ck_routine_deliveries_outcome",
            table: "routine_deliveries");

        migrationBuilder.DropCheckConstraint(
            name: "ck_bot_schedules_call",
            table: "bot_schedules");

        migrationBuilder.DropCheckConstraint(
            name: "ck_bot_schedules_trigger",
            table: "bot_schedules");

        migrationBuilder.AddColumn<byte[]>(
            name: "email_key_hash",
            table: "bot_schedules",
            type: "bytea",
            nullable: true);

        migrationBuilder.AddColumn<string>(
            name: "email_sender_rule",
            table: "bot_schedules",
            type: "character varying(32)",
            maxLength: 32,
            nullable: false,
            defaultValue: "listed_senders");

        migrationBuilder.AddColumn<string[]>(
            name: "email_senders",
            table: "bot_schedules",
            type: "text[]",
            nullable: false,
            defaultValueSql: "'{}'::text[]");

        migrationBuilder.CreateIndex(
            name: "ix_routine_deliveries_log",
            table: "routine_deliveries",
            columns: ["space_id", "schedule_id", "received_at", "id"],
            filter: "outcome IN ('refused', 'capped', 'rate_limited', 'dropped')");

        migrationBuilder.AddCheckConstraint(
            name: "ck_routine_deliveries_outcome",
            table: "routine_deliveries",
            sql: "outcome IN ('started', 'filtered', 'rate_limited', 'capped', 'refused', 'dropped')");

        migrationBuilder.CreateIndex(
            name: "ix_bot_schedules_email_key_hash",
            table: "bot_schedules",
            column: "email_key_hash",
            unique: true,
            filter: "email_key_hash IS NOT NULL");

        migrationBuilder.AddCheckConstraint(
            name: "ck_bot_schedules_call",
            table: "bot_schedules",
            sql: "(trigger = 'call' AND call_key IS NOT NULL AND cron = '' AND next_run_at IS NULL AND email_key_hash IS NULL AND ((call_secret_hash IS NOT NULL AND call_signing_secret_id IS NULL AND call_auth IS NULL) OR (call_secret_hash IS NULL AND call_signing_secret_id IS NOT NULL AND call_auth IS NOT NULL))) OR (trigger = 'email' AND email_key_hash IS NOT NULL AND cron = '' AND next_run_at IS NULL AND call_key IS NULL AND call_secret_hash IS NULL AND call_signing_secret_id IS NULL AND call_auth IS NULL AND event_filter IS NULL) OR (trigger = 'time' AND call_key IS NULL AND call_secret_hash IS NULL AND call_signing_secret_id IS NULL AND call_auth IS NULL AND event_filter IS NULL AND email_key_hash IS NULL)");

        migrationBuilder.AddCheckConstraint(
            name: "ck_bot_schedules_email_sender_rule",
            table: "bot_schedules",
            sql: "email_sender_rule IN ('listed_senders', 'anyone')");

        migrationBuilder.AddCheckConstraint(
            name: "ck_bot_schedules_trigger",
            table: "bot_schedules",
            sql: "trigger IN ('time', 'call', 'email')");

        // What the function reads, by column, and nothing else: never the prompt, the sender list, or the counts.
        migrationBuilder.Sql("GRANT SELECT (email_key_hash) ON bot_schedules TO drover_system;");

        // An email carries an address and no space, so finding the routine has no tenant. Only an enabled email
        // routine matches, and only through the hash of its local part; the plain address never reaches SQL. A call
        // routine's key is in another column and matches another function, so the two can never find each other. An
        // unknown hash returns no row, and the malformed hash the server would never send returns one too, rather than
        // an error another answer could be told apart by. Ids only. The audit row is written only when a routine was
        // found, so a stranger writing to a mailbox cannot grow sys.audit without limit.
        migrationBuilder.CreateSystemFunction(
            "find_email_routine",
            [("address_hash", "text")],
            "TABLE (space_id uuid, schedule_id uuid, owner_user_id uuid)",
            """
            #variable_conflict use_column
            BEGIN
              RETURN QUERY
              WITH asked AS (
                SELECT CASE WHEN address_hash ~ '^[0-9a-f]{64}$'
                  THEN decode(address_hash, 'hex')
                  ELSE NULL
                END AS key_at),
              found AS (
                SELECT s.space_id AS found_space, s.id AS found_schedule, s.owner_user_id AS found_owner
                FROM public.bot_schedules s, asked
                WHERE s.trigger = 'email'
                  AND s.enabled
                  AND s.email_key_hash = asked.key_at
                LIMIT 1),
              logged AS (
                INSERT INTO sys.audit (function_name, caller, row_count)
                SELECT 'find_email_routine', session_user, count(*)::integer FROM found HAVING count(*) > 0)
              SELECT found_space, found_schedule, found_owner FROM found;
            END;
            """);
    }

    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropSystemFunction("find_email_routine", "text");
        migrationBuilder.Sql("REVOKE SELECT (email_key_hash) ON bot_schedules FROM drover_system;");

        migrationBuilder.DropIndex(
            name: "ix_routine_deliveries_log",
            table: "routine_deliveries");

        migrationBuilder.DropCheckConstraint(
            name: "ck_routine_deliveries_outcome",
            table: "routine_deliveries");

        migrationBuilder.DropIndex(
            name: "ix_bot_schedules_email_key_hash",
            table: "bot_schedules");

        migrationBuilder.DropCheckConstraint(
            name: "ck_bot_schedules_call",
            table: "bot_schedules");

        migrationBuilder.DropCheckConstraint(
            name: "ck_bot_schedules_email_sender_rule",
            table: "bot_schedules");

        migrationBuilder.DropCheckConstraint(
            name: "ck_bot_schedules_trigger",
            table: "bot_schedules");

        // The old shape cannot hold an email routine or a dropped delivery, so both go before the columns that name
        // them. Deleting a routine takes its delivery rows with it.
        migrationBuilder.Sql(
            """
            ALTER TABLE bot_schedules NO FORCE ROW LEVEL SECURITY;
            ALTER TABLE routine_deliveries NO FORCE ROW LEVEL SECURITY;

            DELETE FROM bot_schedules WHERE trigger = 'email';
            DELETE FROM routine_deliveries WHERE outcome = 'dropped';

            ALTER TABLE routine_deliveries FORCE ROW LEVEL SECURITY;
            ALTER TABLE bot_schedules FORCE ROW LEVEL SECURITY;
            """);

        migrationBuilder.DropColumn(
            name: "email_key_hash",
            table: "bot_schedules");

        migrationBuilder.DropColumn(
            name: "email_sender_rule",
            table: "bot_schedules");

        migrationBuilder.DropColumn(
            name: "email_senders",
            table: "bot_schedules");

        migrationBuilder.CreateIndex(
            name: "ix_routine_deliveries_log",
            table: "routine_deliveries",
            columns: ["space_id", "schedule_id", "received_at", "id"],
            filter: "outcome IN ('refused', 'capped', 'rate_limited')");

        migrationBuilder.AddCheckConstraint(
            name: "ck_routine_deliveries_outcome",
            table: "routine_deliveries",
            sql: "outcome IN ('started', 'filtered', 'rate_limited', 'capped', 'refused')");

        migrationBuilder.AddCheckConstraint(
            name: "ck_bot_schedules_call",
            table: "bot_schedules",
            sql: "(trigger = 'call' AND call_key IS NOT NULL AND cron = '' AND next_run_at IS NULL AND ((call_secret_hash IS NOT NULL AND call_signing_secret_id IS NULL AND call_auth IS NULL) OR (call_secret_hash IS NULL AND call_signing_secret_id IS NOT NULL AND call_auth IS NOT NULL))) OR (trigger = 'time' AND call_key IS NULL AND call_secret_hash IS NULL AND call_signing_secret_id IS NULL AND call_auth IS NULL AND event_filter IS NULL)");

        migrationBuilder.AddCheckConstraint(
            name: "ck_bot_schedules_trigger",
            table: "bot_schedules",
            sql: "trigger IN ('time', 'call')");
    }

    #endregion
}
