namespace Drover.Data.Migrations;

[DbContext(typeof(DroverDbContext))]
[Migration("20261130131000_ConversationFileDeletionReceipts")]
public sealed class ConversationFileDeletionReceipts : Migration
{
    #region Overrides

    protected override void Up(MigrationBuilder migrationBuilder) =>
        migrationBuilder.Sql(
            """
            DROP TRIGGER trg_files_queue_upload_deletion ON public.files;

            CREATE TRIGGER trg_files_queue_upload_deletion
              AFTER DELETE ON public.files
              FOR EACH ROW
              WHEN (OLD.project_id IS NULL AND OLD.thread_id IS NOT NULL)
              EXECUTE FUNCTION sys.queue_upload_deletion();
            """);

    protected override void Down(MigrationBuilder migrationBuilder) =>
        migrationBuilder.Sql(
            """
            DROP TRIGGER trg_files_queue_upload_deletion ON public.files;

            CREATE TRIGGER trg_files_queue_upload_deletion
              AFTER DELETE ON public.files
              FOR EACH ROW
              WHEN (OLD.project_id IS NULL
                AND OLD.message_id IS NULL
                AND OLD.thread_id IS NOT NULL
                AND OLD.created_by_user_id IS NOT NULL
                AND OLD.created_by_user_id <> '00000000-0000-0000-0000-000000000000'::uuid
                AND OLD.created_by_bot_id IS NULL)
              EXECUTE FUNCTION sys.queue_upload_deletion();
            """);

    #endregion
}
