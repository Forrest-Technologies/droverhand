#nullable disable

namespace Drover.Data.Migrations;

/// <summary>
/// <c>sys.sandboxes_to_sweep</c> gains <c>pause_expired</c>. When true it also returns running sandboxes whose
/// <c>expires_at</c> has passed, so the sweep can pause them at a provider that has no idle timer of its own. When
/// false the answer is the one it gave before. No schema change: the function already reads <c>state</c> and
/// <c>expires_at</c>. A function cannot change its argument list in place, so the old one is dropped and the new one
/// created.
/// </summary>
public partial class _20261208150000_SandboxPauseExpired : Migration
{
    private const string OldTypes = "timestamp with time zone, timestamp with time zone, integer";

    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropSystemFunction("sandboxes_to_sweep", OldTypes);
        migrationBuilder.CreateSystemFunction(
            "sandboxes_to_sweep",
            [
                ("at_time", "timestamp with time zone"),
                ("stuck_before", "timestamp with time zone"),
                ("max_rows", "integer"),
                ("pause_expired", "boolean"),
            ],
            "TABLE (space_id uuid, sandbox_id uuid)",
            """
            #variable_conflict use_column
            BEGIN
              RETURN QUERY
              WITH found AS (
                SELECT s.space_id AS found_space, s.id AS found_sandbox
                FROM public.sandboxes s
                WHERE (s.state = 'retiring' AND (s.retire_after <= at_time OR s.expires_at > at_time))
                   OR (pause_expired AND s.state = 'running' AND s.expires_at <= at_time)
                   OR (s.state = 'creating'
                       AND substr(s.id::text, 15, 1) = '7'
                       AND ('x' || translate(left(s.id::text, 13), '-', ''))::bit(48)::bigint
                           < (extract(epoch FROM stuck_before) * 1000)::bigint)
                ORDER BY s.id
                LIMIT greatest(max_rows, 0)),
              logged AS (
                INSERT INTO sys.audit (function_name, caller, row_count)
                SELECT 'sandboxes_to_sweep', session_user, count(*)::integer FROM found)
              SELECT found_space, found_sandbox FROM found;
            END;
            """);
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropSystemFunction("sandboxes_to_sweep", $"{OldTypes}, boolean");
        migrationBuilder.CreateSystemFunction(
            "sandboxes_to_sweep",
            [("at_time", "timestamp with time zone"), ("stuck_before", "timestamp with time zone"), ("max_rows", "integer")],
            "TABLE (space_id uuid, sandbox_id uuid)",
            """
            #variable_conflict use_column
            BEGIN
              RETURN QUERY
              WITH found AS (
                SELECT s.space_id AS found_space, s.id AS found_sandbox
                FROM public.sandboxes s
                WHERE (s.state = 'retiring' AND (s.retire_after <= at_time OR s.expires_at > at_time))
                   OR (s.state = 'creating'
                       AND substr(s.id::text, 15, 1) = '7'
                       AND ('x' || translate(left(s.id::text, 13), '-', ''))::bit(48)::bigint
                           < (extract(epoch FROM stuck_before) * 1000)::bigint)
                ORDER BY s.id
                LIMIT greatest(max_rows, 0)),
              logged AS (
                INSERT INTO sys.audit (function_name, caller, row_count)
                SELECT 'sandboxes_to_sweep', session_user, count(*)::integer FROM found)
              SELECT found_space, found_sandbox FROM found;
            END;
            """);
    }
}
