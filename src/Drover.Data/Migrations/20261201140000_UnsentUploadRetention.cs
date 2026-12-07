using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace Drover.Data.Migrations;

/// <inheritdoc />
[DbContext(typeof(DroverDbContext))]
[Migration("20261201140000_UnsentUploadRetention")]
public partial class UnsentUploadRetention : Migration
{
    #region Overrides

    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        // The age an unsent upload may reach before it is swept is the operator's setting now (Files:UnsentUploadDays),
        // so the function takes the interval instead of fixing one day. The interval must be at least one day,
        // so no caller can pull fresh uploads of any space into the sweep however small a cutoff they pass.
        migrationBuilder.DropSystemFunction("expired_uploads", "integer");
        migrationBuilder.CreateSystemFunction(
            "expired_uploads",
            [("max_rows", "integer"), ("older_than", "interval")],
            "TABLE (space_id uuid, audience_user_id uuid, file_id uuid, thread_id uuid)",
            """
            #variable_conflict use_column
            BEGIN
              IF older_than IS NULL OR older_than < interval '1 day' THEN
                RAISE EXCEPTION 'sys.expired_uploads requires an age limit of at least 1 day, got %', older_than
                  USING ERRCODE = '22023';
              END IF;
              RETURN QUERY
              WITH found AS (
                SELECT f.space_id AS found_space,
                       f.audience_user_id AS found_audience,
                       f.id AS found_file,
                       f.thread_id AS found_thread
                FROM public.files f
                WHERE f.project_id IS NULL
                  AND f.message_id IS NULL
                  AND f.thread_id IS NOT NULL
                  AND f.created_by_user_id IS NOT NULL
                  AND f.created_by_user_id <> '00000000-0000-0000-0000-000000000000'::uuid
                  AND f.created_by_bot_id IS NULL
                  AND f.created_at < now() - older_than
                ORDER BY f.created_at, f.id
                LIMIT least(greatest(max_rows, 0), 50)),
              logged AS (
                INSERT INTO sys.audit (function_name, caller, row_count)
                SELECT 'expired_uploads', session_user, count(*)::integer FROM found)
              SELECT found_space, found_audience, found_file, found_thread FROM found;
            END;
            """);
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropSystemFunction("expired_uploads", "integer, interval");
        migrationBuilder.CreateSystemFunction(
            "expired_uploads",
            [("max_rows", "integer")],
            "TABLE (space_id uuid, audience_user_id uuid, file_id uuid, thread_id uuid)",
            """
            #variable_conflict use_column
            BEGIN
              RETURN QUERY
              WITH found AS (
                SELECT f.space_id AS found_space,
                       f.audience_user_id AS found_audience,
                       f.id AS found_file,
                       f.thread_id AS found_thread
                FROM public.files f
                WHERE f.project_id IS NULL
                  AND f.message_id IS NULL
                  AND f.thread_id IS NOT NULL
                  AND f.created_by_user_id IS NOT NULL
                  AND f.created_by_user_id <> '00000000-0000-0000-0000-000000000000'::uuid
                  AND f.created_by_bot_id IS NULL
                  AND f.created_at < now() - interval '1 day'
                ORDER BY f.created_at, f.id
                LIMIT least(greatest(max_rows, 0), 50)),
              logged AS (
                INSERT INTO sys.audit (function_name, caller, row_count)
                SELECT 'expired_uploads', session_user, count(*)::integer FROM found)
              SELECT found_space, found_audience, found_file, found_thread FROM found;
            END;
            """);
    }

    #endregion
}
