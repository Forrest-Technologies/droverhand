namespace Drover.Data.Migrations;

/// <inheritdoc />
public partial class _20261208130000_RoutineTriggerControls : Migration
{
    #region Overrides

    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropIndex(
            name: "ix_routine_deliveries_space_id_schedule_id_signed_body_hash",
            table: "routine_deliveries");

        migrationBuilder.DropIndex(
            name: "ix_routine_deliveries_space_id_schedule_id_delivery_id",
            table: "routine_deliveries");

        migrationBuilder.DropIndex(
            name: "ix_routine_deliveries_space_id_schedule_id_received_at",
            table: "routine_deliveries");

        migrationBuilder.DropCheckConstraint(
            name: "ck_routine_deliveries_outcome",
            table: "routine_deliveries");

        migrationBuilder.AddColumn<bool>(
            name: "requires_call_approval",
            table: "runs",
            type: "boolean",
            nullable: false,
            defaultValue: false);

        migrationBuilder.Sql(
            """
            ALTER TABLE runs NO FORCE ROW LEVEL SECURITY;
            ALTER TABLE messages NO FORCE ROW LEVEL SECURITY;

            UPDATE runs AS target
            SET requires_call_approval = true, tainted = true
            FROM runs AS root
            JOIN messages AS message ON message.space_id = root.space_id AND message.id = root.trigger_message_id
            WHERE target.space_id = root.space_id AND target.root_run_id = root.id
                AND target.status IN ('queued', 'running', 'waiting') AND root.trigger = 'schedule'
                AND message.parts @> '[{"type":"call_body"}]'::jsonb;

            ALTER TABLE messages FORCE ROW LEVEL SECURITY;
            ALTER TABLE runs FORCE ROW LEVEL SECURITY;
            """);

        migrationBuilder.AlterColumn<string>(
            name: "delivery_id",
            table: "routine_deliveries",
            type: "text",
            nullable: true,
            oldClrType: typeof(string),
            oldType: "text");

        migrationBuilder.AddColumn<long>(
            name: "body_bytes",
            table: "routine_deliveries",
            type: "bigint",
            nullable: false,
            defaultValue: 0L);

        migrationBuilder.AddColumn<string>(
            name: "event_kind",
            table: "routine_deliveries",
            type: "character varying(128)",
            maxLength: 128,
            nullable: true);

        migrationBuilder.AddColumn<string>(
            name: "reason",
            table: "routine_deliveries",
            type: "text",
            nullable: true);

        migrationBuilder.AddColumn<Guid>(
            name: "run_id",
            table: "routine_deliveries",
            type: "uuid",
            nullable: true);

        migrationBuilder.AddColumn<bool>(
            name: "accepting_calls",
            table: "bot_schedules",
            type: "boolean",
            nullable: false,
            defaultValue: true);

        migrationBuilder.AddColumn<int>(
            name: "max_calls_per_day",
            table: "bot_schedules",
            type: "integer",
            nullable: true);

        migrationBuilder.CreateIndex(
            name: "ix_routine_deliveries_space_id_schedule_id_signed_body_hash",
            table: "routine_deliveries",
            columns: ["space_id", "schedule_id", "signed_body_hash"],
            unique: true,
            filter: "signed_body_hash IS NOT NULL AND outcome <> 'repeated'");

        migrationBuilder.CreateIndex(
            name: "ix_routine_deliveries_space_id_schedule_id_delivery_id",
            table: "routine_deliveries",
            columns: ["space_id", "schedule_id", "delivery_id"],
            unique: true,
            filter: "delivery_id IS NOT NULL AND outcome NOT IN ('repeated', 'refused')");

        migrationBuilder.CreateIndex(
            name: "ix_routine_deliveries_space_id_schedule_id_received_at_id",
            table: "routine_deliveries",
            columns: ["space_id", "schedule_id", "received_at", "id"]);

        migrationBuilder.Sql(
            """
            ALTER TABLE routine_deliveries NO FORCE ROW LEVEL SECURITY;

            DELETE FROM routine_deliveries AS delivery
            USING (
                SELECT id, row_number() OVER (PARTITION BY space_id, schedule_id ORDER BY received_at DESC, id DESC) AS position
                FROM routine_deliveries
            ) AS ranked
            WHERE delivery.id = ranked.id AND ranked.position > 1000;

            ALTER TABLE routine_deliveries FORCE ROW LEVEL SECURITY;
            """);

        migrationBuilder.AddCheckConstraint(
            name: "ck_routine_deliveries_outcome",
            table: "routine_deliveries",
            sql: "outcome IN ('started', 'filtered', 'rate_limited', 'capped', 'repeated', 'refused')");
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropIndex(
            name: "ix_routine_deliveries_space_id_schedule_id_signed_body_hash",
            table: "routine_deliveries");

        migrationBuilder.DropIndex(
            name: "ix_routine_deliveries_space_id_schedule_id_delivery_id",
            table: "routine_deliveries");

        migrationBuilder.DropIndex(
            name: "ix_routine_deliveries_space_id_schedule_id_received_at_id",
            table: "routine_deliveries");

        migrationBuilder.DropCheckConstraint(
            name: "ck_routine_deliveries_outcome",
            table: "routine_deliveries");

        // The old schema cannot represent these outcomes or unsigned deliveries. Preserve replay keys for capped
        // deliveries, and keep routines that were stopped disabled when the stop column is removed.
        migrationBuilder.Sql(
            """
            ALTER TABLE routine_deliveries NO FORCE ROW LEVEL SECURITY;
            ALTER TABLE bot_schedules NO FORCE ROW LEVEL SECURITY;

            DELETE FROM routine_deliveries WHERE outcome IN ('repeated', 'refused') OR delivery_id IS NULL;
            UPDATE routine_deliveries SET outcome = 'rate_limited' WHERE outcome = 'capped';
            UPDATE bot_schedules SET enabled = false WHERE trigger = 'call' AND NOT accepting_calls;

            ALTER TABLE bot_schedules FORCE ROW LEVEL SECURITY;
            ALTER TABLE routine_deliveries FORCE ROW LEVEL SECURITY;
            """);

        migrationBuilder.DropColumn(
            name: "requires_call_approval",
            table: "runs");

        migrationBuilder.DropColumn(
            name: "body_bytes",
            table: "routine_deliveries");

        migrationBuilder.DropColumn(
            name: "event_kind",
            table: "routine_deliveries");

        migrationBuilder.DropColumn(
            name: "reason",
            table: "routine_deliveries");

        migrationBuilder.DropColumn(
            name: "run_id",
            table: "routine_deliveries");

        migrationBuilder.DropColumn(
            name: "accepting_calls",
            table: "bot_schedules");

        migrationBuilder.DropColumn(
            name: "max_calls_per_day",
            table: "bot_schedules");

        migrationBuilder.AlterColumn<string>(
            name: "delivery_id",
            table: "routine_deliveries",
            type: "text",
            nullable: false,
            defaultValue: "",
            oldClrType: typeof(string),
            oldType: "text",
            oldNullable: true);

        migrationBuilder.CreateIndex(
            name: "ix_routine_deliveries_space_id_schedule_id_signed_body_hash",
            table: "routine_deliveries",
            columns: ["space_id", "schedule_id", "signed_body_hash"],
            unique: true,
            filter: "signed_body_hash IS NOT NULL");

        migrationBuilder.CreateIndex(
            name: "ix_routine_deliveries_space_id_schedule_id_delivery_id",
            table: "routine_deliveries",
            columns: ["space_id", "schedule_id", "delivery_id"],
            unique: true);

        migrationBuilder.CreateIndex(
            name: "ix_routine_deliveries_space_id_schedule_id_received_at",
            table: "routine_deliveries",
            columns: ["space_id", "schedule_id", "received_at"]);

        migrationBuilder.AddCheckConstraint(
            name: "ck_routine_deliveries_outcome",
            table: "routine_deliveries",
            sql: "outcome IN ('started', 'filtered', 'rate_limited')");
    }

    #endregion
}
