#nullable disable

namespace Drover.Data.Migrations;

/// <summary>
/// <c>sys.broker_space_for_sandbox</c>: the egress proxy gets a request from a sandbox, which carries a sandbox id and
/// a token and no space. The token is checked first, outside the database, so only a sandbox that holds a valid token
/// reaches this function. It returns the space of a sandbox that is running or paused, and nothing for any other state
/// or an unknown id, so a retired or destroyed sandbox is refused at once. No schema change: the function reads
/// <c>id</c>, <c>space_id</c> and <c>state</c>, which <c>drover_system</c> can already read.
/// </summary>
[DbContext(typeof(DroverDbContext))]
[Migration("20261208170000_SandboxEgressLookup")]
public partial class _20261208170000_SandboxEgressLookup : Migration
{
    #region Public Methods

    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        // An unknown id writes no sys.audit row, so a caller with a valid token for no sandbox cannot grow it.
        migrationBuilder.CreateSystemFunction(
            "broker_space_for_sandbox",
            [("sandbox_id", "uuid")],
            "TABLE (space_id uuid)",
            """
            #variable_conflict use_column
            BEGIN
              RETURN QUERY
              WITH found AS (
                SELECT s.space_id AS found_space
                FROM public.sandboxes s
                WHERE s.id = sandbox_id AND s.state IN ('running', 'paused')
                LIMIT 1),
              logged AS (
                INSERT INTO sys.audit (function_name, caller, row_count)
                SELECT 'broker_space_for_sandbox', session_user, count(*)::integer FROM found HAVING count(*) > 0)
              SELECT found_space FROM found;
            END;
            """);
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropSystemFunction("broker_space_for_sandbox", "uuid");
    }

    #endregion
}
