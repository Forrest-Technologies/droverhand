namespace Drover.Data.Migrations;

[DbContext(typeof(DroverDbContext))]
[Migration("20261202050000_BotPictures")]
public sealed class BotPictures : Migration
{
    #region Overrides

    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.AddColumn<Guid>(
            name: "bot_id",
            table: "files",
            type: "uuid",
            nullable: true);
        migrationBuilder.DropCheckConstraint(
            name: "ck_files_owner",
            table: "files");
        migrationBuilder.DropCheckConstraint(
            name: "ck_files_project_audience",
            table: "files");
        migrationBuilder.Sql(
            """
            ALTER TABLE files
              ADD CONSTRAINT ck_files_owner
                CHECK (num_nonnulls(thread_id, project_id, bot_id) <= 1),
              ADD CONSTRAINT ck_files_shared_audience
                CHECK ((project_id IS NULL AND bot_id IS NULL)
                    OR (message_id IS NULL AND audience_user_id = sys.everyone()));
            """);
        migrationBuilder.CreateIndex(
            name: "ix_files_space_id_bot_id",
            table: "files",
            columns: ["space_id", "bot_id"]);
        migrationBuilder.AddForeignKey(
            name: "fk_files_bots_space_id_bot_id",
            table: "files",
            columns: ["space_id", "bot_id"],
            principalTable: "bots",
            principalColumns: ["space_id", "id"],
            onDelete: ReferentialAction.Restrict);
        migrationBuilder.Sql(
            """
            DROP TRIGGER trg_files_queue_upload_deletion ON public.files;

            CREATE TRIGGER trg_files_queue_upload_deletion
              AFTER DELETE ON public.files
              FOR EACH ROW
              WHEN (OLD.bot_id IS NOT NULL OR (OLD.project_id IS NULL AND OLD.thread_id IS NOT NULL))
              EXECUTE FUNCTION sys.queue_upload_deletion();
            """);

        migrationBuilder.AlterColumn<Guid>(
            name: "run_id",
            table: "usage_records",
            type: "uuid",
            nullable: true,
            oldClrType: typeof(Guid),
            oldType: "uuid");
        migrationBuilder.AlterColumn<Guid>(
            name: "root_run_id",
            table: "usage_records",
            type: "uuid",
            nullable: true,
            oldClrType: typeof(Guid),
            oldType: "uuid");
        migrationBuilder.AddColumn<Guid>(
            name: "principal_user_id",
            table: "usage_records",
            type: "uuid",
            nullable: true);
        migrationBuilder.CreateIndex(
            name: "ix_usage_records_principal_user_id",
            table: "usage_records",
            column: "principal_user_id");
        migrationBuilder.AddForeignKey(
            name: "fk_usage_records_users_principal_user_id",
            table: "usage_records",
            column: "principal_user_id",
            principalTable: "users",
            principalColumn: "id",
            onDelete: ReferentialAction.Restrict);
    }

    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.Sql(
            "DELETE FROM usage_records WHERE run_id IS NULL OR root_run_id IS NULL;");
        migrationBuilder.DropForeignKey(
            name: "fk_usage_records_users_principal_user_id",
            table: "usage_records");
        migrationBuilder.DropIndex(
            name: "ix_usage_records_principal_user_id",
            table: "usage_records");
        migrationBuilder.DropColumn(
            name: "principal_user_id",
            table: "usage_records");
        migrationBuilder.AlterColumn<Guid>(
            name: "run_id",
            table: "usage_records",
            type: "uuid",
            nullable: false,
            defaultValue: Guid.Empty,
            oldClrType: typeof(Guid),
            oldType: "uuid",
            oldNullable: true);
        migrationBuilder.AlterColumn<Guid>(
            name: "root_run_id",
            table: "usage_records",
            type: "uuid",
            nullable: false,
            defaultValue: Guid.Empty,
            oldClrType: typeof(Guid),
            oldType: "uuid",
            oldNullable: true);
        migrationBuilder.DropForeignKey(
            name: "fk_files_bots_space_id_bot_id",
            table: "files");
        migrationBuilder.DropIndex(
            name: "ix_files_space_id_bot_id",
            table: "files");
        migrationBuilder.DropCheckConstraint(
            name: "ck_files_shared_audience",
            table: "files");
        migrationBuilder.DropCheckConstraint(
            name: "ck_files_owner",
            table: "files");
        migrationBuilder.Sql(
            """
            DROP TRIGGER trg_files_queue_upload_deletion ON public.files;

            CREATE TRIGGER trg_files_queue_upload_deletion
              AFTER DELETE ON public.files
              FOR EACH ROW
              WHEN (OLD.project_id IS NULL AND OLD.thread_id IS NOT NULL)
              EXECUTE FUNCTION sys.queue_upload_deletion();
            """);
        migrationBuilder.DropColumn(
            name: "bot_id",
            table: "files");
        migrationBuilder.Sql(
            """
            ALTER TABLE files
              ADD CONSTRAINT ck_files_owner
                CHECK (thread_id IS NULL OR project_id IS NULL),
              ADD CONSTRAINT ck_files_project_audience
                CHECK (project_id IS NULL OR (message_id IS NULL AND audience_user_id = sys.everyone()));
            """);
    }

    #endregion
}
