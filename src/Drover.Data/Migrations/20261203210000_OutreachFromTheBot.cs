#nullable disable

namespace Drover.Data.Migrations;

/// <summary>
/// Outreach: a bot that reaches out first. A person's outreach is kept as a row of their own, held until its time, then
/// posted in their main conversation as a message marked as the bot's own initiative. The message gains the mark and a
/// taint flag, and the person's initiative row gains the moment something is waiting and how the last brief went.
/// <c>sys.claim_due_outreach</c> finds, across spaces, the people whose held outreach has come due, the way
/// <c>sys.claim_due_initiative</c> finds those whose check has.
/// </summary>
[DbContext(typeof(DroverDbContext))]
[Migration("20261203210000_OutreachFromTheBot")]
public sealed class OutreachFromTheBot : Migration
{
    #region Overrides

    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.AddColumn<string>(
            name: "mark",
            table: "messages",
            type: "character varying(32)",
            maxLength: 32,
            nullable: true);

        migrationBuilder.AddColumn<bool>(
            name: "tainted",
            table: "messages",
            type: "boolean",
            nullable: false,
            defaultValue: false);

        migrationBuilder.AddColumn<DateTimeOffset>(
            name: "last_brief_at",
            table: "bot_initiative",
            type: "timestamp with time zone",
            nullable: true);

        migrationBuilder.AddColumn<bool>(
            name: "last_brief_sent",
            table: "bot_initiative",
            type: "boolean",
            nullable: true);

        migrationBuilder.AddColumn<DateTimeOffset>(
            name: "next_outreach_at",
            table: "bot_initiative",
            type: "timestamp with time zone",
            nullable: true);

        migrationBuilder.CreateTable(
            name: "initiative_outreach",
            columns: table => new
            {
                id = table.Column<Guid>(type: "uuid", nullable: false),
                space_id = table.Column<Guid>(type: "uuid", nullable: false),
                bot_id = table.Column<Guid>(type: "uuid", nullable: false),
                audience_user_id = table.Column<Guid>(type: "uuid", nullable: false),
                kind = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false),
                text = table.Column<string>(type: "character varying(4000)", maxLength: 4000, nullable: false),
                @ref = table.Column<string>(name: "ref", type: "character varying(400)", maxLength: 400, nullable: true),
                fingerprint = table.Column<string>(type: "character varying(64)", maxLength: 64, nullable: false),
                state = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: false, defaultValue: "held"),
                send_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: true),
                push_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: true),
                message_id = table.Column<Guid>(type: "uuid", nullable: true),
                draft_thread_id = table.Column<Guid>(type: "uuid", nullable: true),
                run_id = table.Column<Guid>(type: "uuid", nullable: true),
                tainted = table.Column<bool>(type: "boolean", nullable: false, defaultValue: false),
                feedback = table.Column<string>(type: "character varying(32)", maxLength: 32, nullable: true),
                created_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false, defaultValueSql: "now()"),
                sent_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: true),
                dismissed_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: true)
            },
            constraints: table =>
            {
                table.PrimaryKey("pk_initiative_outreach", x => x.id);
                table.CheckConstraint("ck_initiative_outreach_feedback", "feedback IN ('useful', 'less_of_this')");
                table.CheckConstraint("ck_initiative_outreach_kind", "kind IN ('heads_up', 'prep', 'draft_ready', 'open_loop', 'idea', 'morning_brief')");
                table.CheckConstraint("ck_initiative_outreach_state", "state IN ('held', 'sent', 'dismissed')");
                table.ForeignKey(
                    name: "fk_initiative_outreach_bots_space_id_bot_id",
                    columns: x => new { x.space_id, x.bot_id },
                    principalTable: "bots",
                    principalColumns: new[] { "space_id", "id" },
                    onDelete: ReferentialAction.Restrict);
            });

        migrationBuilder.AddCheckConstraint(
            name: "ck_messages_mark",
            table: "messages",
            sql: "mark IN ('initiative')");

        migrationBuilder.CreateIndex(
            name: "ix_initiative_outreach_message_id",
            table: "initiative_outreach",
            column: "message_id",
            filter: "message_id IS NOT NULL");

        migrationBuilder.CreateIndex(
            name: "ix_initiative_outreach_space_id_bot_id_audience_user_id_create",
            table: "initiative_outreach",
            columns: new[] { "space_id", "bot_id", "audience_user_id", "created_at" });

        migrationBuilder.CreateIndex(
            name: "ix_initiative_outreach_space_id_bot_id_audience_user_id_finger",
            table: "initiative_outreach",
            columns: new[] { "space_id", "bot_id", "audience_user_id", "fingerprint" });

        migrationBuilder.IsolateBySpace("initiative_outreach", audience: true);
        migrationBuilder.IsolateToOnePerson("initiative_outreach");

        migrationBuilder.CreateIndex(
            name: "ix_bot_initiative_next_outreach_at",
            table: "bot_initiative",
            column: "next_outreach_at",
            filter: "level <> 'off' AND next_outreach_at IS NOT NULL");

        // What the function reads and moves, by column and nothing else: the moment something is waiting.
        migrationBuilder.Sql(
            """
            GRANT SELECT (next_outreach_at) ON bot_initiative TO drover_system;
            GRANT UPDATE (next_outreach_at) ON bot_initiative TO drover_system;
            """);

        // A held message or push comes due whether or not anyone is signed in, so finding the people it is due for has
        // no tenant. The claim and the move of the due time are one statement, so two servers never claim one person
        // for one due time. The caller reads what is held inside the person's own tenant scope, posts it there, and
        // writes the real next time. A person whose level is off, or who has paused, is never claimed, so nothing is
        // said to them. Both moments are checked against the database's own clock, as for schedules. Ids only.
        migrationBuilder.CreateSystemFunction(
            "claim_due_outreach",
            [("at_time", "timestamp with time zone"), ("claim_until", "timestamp with time zone"), ("max_rows", "integer")],
            "TABLE (space_id uuid, bot_id uuid, audience_user_id uuid)",
            """
            #variable_conflict use_column
            BEGIN
              RETURN QUERY
              WITH picked AS (
                SELECT i.space_id AS picked_space, i.bot_id AS picked_bot, i.audience_user_id AS picked_person
                FROM public.bot_initiative i
                WHERE i.level <> 'off'
                  AND (i.paused_until IS NULL OR i.paused_until <= at_time)
                  AND i.next_outreach_at <= at_time
                  AND at_time BETWEEN now() - interval '1 hour' AND now() + interval '1 minute'
                  AND claim_until >= at_time + interval '1 second'
                  AND claim_until <= now() + interval '1 hour'
                ORDER BY i.next_outreach_at, i.space_id, i.bot_id, i.audience_user_id
                LIMIT greatest(max_rows, 0)
                FOR UPDATE OF i SKIP LOCKED),
              claimed AS (
                UPDATE public.bot_initiative
                SET next_outreach_at = claim_until
                FROM picked
                WHERE bot_initiative.space_id = picked.picked_space
                  AND bot_initiative.bot_id = picked.picked_bot
                  AND bot_initiative.audience_user_id = picked.picked_person
                RETURNING picked.picked_space AS claimed_space, picked.picked_bot AS claimed_bot,
                          picked.picked_person AS claimed_person),
              logged AS (
                INSERT INTO sys.audit (function_name, caller, row_count)
                SELECT 'claim_due_outreach', session_user, count(*)::integer FROM claimed)
              SELECT claimed_space, claimed_bot, claimed_person FROM claimed;
            END;
            """);
    }

    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropSystemFunction(
            "claim_due_outreach",
            "timestamp with time zone, timestamp with time zone, integer");
        migrationBuilder.Sql(
            """
            REVOKE UPDATE (next_outreach_at) ON bot_initiative FROM drover_system;
            REVOKE SELECT (next_outreach_at) ON bot_initiative FROM drover_system;
            """);
        migrationBuilder.DropIndex(name: "ix_bot_initiative_next_outreach_at", table: "bot_initiative");

        migrationBuilder.DropTable(
            name: "initiative_outreach");

        migrationBuilder.DropCheckConstraint(
            name: "ck_messages_mark",
            table: "messages");

        migrationBuilder.DropColumn(
            name: "mark",
            table: "messages");

        migrationBuilder.DropColumn(
            name: "tainted",
            table: "messages");

        migrationBuilder.DropColumn(
            name: "last_brief_at",
            table: "bot_initiative");

        migrationBuilder.DropColumn(
            name: "last_brief_sent",
            table: "bot_initiative");

        migrationBuilder.DropColumn(
            name: "next_outreach_at",
            table: "bot_initiative");
    }

    #endregion
}
