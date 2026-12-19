#nullable disable

namespace Drover.Data.Migrations;

/// <summary>
/// Expo push registrations, separate from Web Push. A row is the person's alone. One token belongs to one person:
/// <c>sys.release_expo_push_token</c> drops another person's row for that token, because row-level security hides it
/// from the person now signing in. Receipts come due with no tenant, so <c>sys.claim_due_expo_push_receipts</c>
/// returns user, registration, and ticket ids only.
/// </summary>
[DbContext(typeof(DroverDbContext))]
[Migration("20261218120000_ExpoPushChannel")]
public partial class _20261218120000_ExpoPushChannel : Migration
{
    #region Public Methods

    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.CreateTable(
            name: "expo_push_registrations",
            columns: table => new
            {
                id = table.Column<Guid>(type: "uuid", nullable: false),
                user_id = table.Column<Guid>(type: "uuid", nullable: false),
                installation_id = table.Column<Guid>(type: "uuid", nullable: false),
                token = table.Column<string>(type: "character varying(256)", maxLength: 256, nullable: false),
                created_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false),
                updated_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: false),
                pending_ticket_id = table.Column<string>(type: "character varying(128)", maxLength: 128, nullable: true),
                ticketed_at = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: true),
            },
            constraints: table =>
            {
                table.PrimaryKey("pk_expo_push_registrations", x => x.id);
                table.ForeignKey(
                    name: "fk_expo_push_registrations_users_user_id",
                    column: x => x.user_id,
                    principalTable: "users",
                    principalColumn: "id",
                    onDelete: ReferentialAction.Cascade);
            });

        migrationBuilder.CreateIndex(
            name: "ix_expo_push_registrations_user_id_installation_id",
            table: "expo_push_registrations",
            columns: ["user_id", "installation_id"],
            unique: true);

        migrationBuilder.CreateIndex(
            name: "ix_expo_push_registrations_token",
            table: "expo_push_registrations",
            column: "token",
            unique: true);

        migrationBuilder.IsolateByUser("expo_push_registrations");

        migrationBuilder.Sql(
            """
            GRANT SELECT (id, user_id, token, pending_ticket_id, ticketed_at) ON expo_push_registrations TO drover_system;
            GRANT DELETE ON expo_push_registrations TO drover_system;
            GRANT UPDATE (ticketed_at) ON expo_push_registrations TO drover_system;
            """);

        migrationBuilder.CreateSystemFunction(
            "release_expo_push_token",
            [("push_token", "text")],
            "TABLE (id uuid)",
            """
            #variable_conflict use_column
            BEGIN
              RETURN QUERY
              WITH released AS (
                DELETE FROM public.expo_push_registrations
                WHERE token = push_token
                  AND user_id IS DISTINCT FROM sys.current_user_id()
                RETURNING id),
              logged AS (
                INSERT INTO sys.audit (function_name, caller, row_count)
                SELECT 'release_expo_push_token', session_user, count(*)::integer FROM released HAVING count(*) > 0)
              SELECT released.id FROM released;
            END;
            """);

        migrationBuilder.CreateSystemFunction(
            "claim_due_expo_push_receipts",
            [("at_time", "timestamp with time zone"), ("claim_until", "timestamp with time zone"), ("max_rows", "integer")],
            "TABLE (user_id uuid, registration_id uuid, ticket_id text)",
            """
            #variable_conflict use_column
            BEGIN
              RETURN QUERY
              WITH picked AS (
                SELECT r.id AS picked_id, r.user_id AS picked_user, r.pending_ticket_id AS picked_ticket
                FROM public.expo_push_registrations r
                WHERE r.pending_ticket_id IS NOT NULL
                  AND r.ticketed_at IS NOT NULL
                  AND r.ticketed_at <= at_time - interval '15 minutes'
                  AND at_time BETWEEN now() - interval '1 hour' AND now() + interval '1 minute'
                  AND claim_until >= at_time + interval '1 second'
                  AND claim_until <= now() + interval '1 hour'
                ORDER BY r.ticketed_at, r.id
                LIMIT greatest(max_rows, 0)
                FOR UPDATE OF r SKIP LOCKED),
              claimed AS (
                UPDATE public.expo_push_registrations
                SET ticketed_at = claim_until
                FROM picked
                WHERE expo_push_registrations.id = picked.picked_id
                RETURNING picked.picked_user AS claimed_user, picked.picked_id AS claimed_id,
                  picked.picked_ticket AS claimed_ticket),
              logged AS (
                INSERT INTO sys.audit (function_name, caller, row_count)
                SELECT 'claim_due_expo_push_receipts', session_user, count(*)::integer FROM claimed HAVING count(*) > 0)
              SELECT claimed_user, claimed_id, claimed_ticket FROM claimed;
            END;
            """);
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropSystemFunction("claim_due_expo_push_receipts", "timestamp with time zone, timestamp with time zone, integer");
        migrationBuilder.DropSystemFunction("release_expo_push_token", "text");
        migrationBuilder.DropTable(name: "expo_push_registrations");
    }

    #endregion
}
