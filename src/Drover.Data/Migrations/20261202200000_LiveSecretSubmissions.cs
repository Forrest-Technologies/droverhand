namespace Drover.Data.Migrations;

/// <summary>Leaves a live secret submission waiting until its final write releases the claim.</summary>
[DbContext(typeof(DroverDbContext))]
[Migration("20261202200000_LiveSecretSubmissions")]
public partial class LiveSecretSubmissions : Migration
{
    #region Constants

    // The session lock in SecretInputLocks. Migration text must keep its key across future code changes.
    private const string LiveSubmissionFence = """
        AND NOT EXISTS (
          SELECT 1
          FROM public.tool_calls tc
          JOIN public.runs tree ON tree.space_id = tc.space_id AND tree.id = tc.run_id
          WHERE tc.space_id = r.space_id AND tree.root_run_id = r.id
            AND tc.status = 'claimed'
            AND NOT pg_try_advisory_xact_lock(hashtextextended(tc.run_id::text, 4923084574618157069)))
        """;

    #endregion

    #region Overrides

    protected override void Up(MigrationBuilder migrationBuilder) =>
        ReplaceClaimRuns(migrationBuilder, LiveSubmissionFence);

    protected override void Down(MigrationBuilder migrationBuilder) =>
        ReplaceClaimRuns(migrationBuilder, "");

    #endregion

    #region Private Methods

    private static void ReplaceClaimRuns(MigrationBuilder migrationBuilder, string liveSubmissionFence)
    {
        migrationBuilder.DropSystemFunction("claim_runs", "text, integer");
        migrationBuilder.CreateSystemFunction(
            "claim_runs",
            [("worker", "text"), ("max_runs", "integer")],
            "TABLE (run_id uuid, space_id uuid, principal_user_id uuid)",
            $"""
            #variable_conflict use_column
            BEGIN
              RETURN QUERY
              WITH picked AS (
                SELECT r.id
                FROM public.runs r
                WHERE r.parent_run_id IS NULL
                  AND (r.status = 'queued'
                    OR (r.status = 'running' AND r.lease_expires_at < now())
                    OR (r.status = 'waiting' AND (r.cancel_requested_at IS NOT NULL OR NOT EXISTS (
                      SELECT 1
                      FROM public.tool_calls tc
                      JOIN public.runs tree ON tree.space_id = tc.space_id AND tree.id = tc.run_id
                      WHERE tc.space_id = r.space_id AND tree.root_run_id = r.id
                        AND tc.status = 'pending_approval'))))
                  {liveSubmissionFence}
                ORDER BY r.id
                LIMIT greatest(max_runs, 0)
                FOR UPDATE OF r SKIP LOCKED),
              claimed AS (
                UPDATE public.runs
                SET attempt = CASE WHEN runs.status = 'running' THEN runs.attempt + 1 ELSE runs.attempt END,
                    status = 'running',
                    status_reason = NULL,
                    lease_owner = worker,
                    lease_expires_at = now() + interval '45 seconds',
                    started_at = coalesce(runs.started_at, now())
                FROM picked
                WHERE runs.id = picked.id
                RETURNING runs.id AS claimed_run, runs.space_id AS claimed_space,
                          runs.principal_user_id AS claimed_user),
              logged AS (
                INSERT INTO sys.audit (function_name, caller, row_count)
                SELECT 'claim_runs', session_user, count(*)::integer FROM claimed)
              SELECT claimed_run, claimed_space, claimed_user FROM claimed;
            END;
            """);
    }

    #endregion
}
