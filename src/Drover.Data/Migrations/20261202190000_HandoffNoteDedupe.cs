#nullable disable

namespace Drover.Data.Migrations;

/// <summary>
/// One handoff note per child run. The note's first part is the handoff part, so the index reads the child run id from
/// it and covers only notes a conversation shows. A note written before this migration that repeats another is
/// shelved first, keeping one visible note and every row.
/// </summary>
[DbContext(typeof(DroverDbContext))]
[Migration("20261202190000_HandoffNoteDedupe")]
public partial class HandoffNoteDedupe : Migration
{
    #region Public Methods

    protected override void Up(MigrationBuilder migrationBuilder) =>
        migrationBuilder.Sql(
            """
            ALTER TABLE messages NO FORCE ROW LEVEL SECURITY;

            UPDATE messages
            SET shelved_at = now()
            WHERE id IN (
              SELECT id FROM (
                SELECT id, row_number() OVER (
                  PARTITION BY (parts -> 0 ->> 'child_run_id')
                  ORDER BY position NULLS LAST, created_at, id) AS ordinal
                FROM messages
                WHERE parts -> 0 ->> 'type' = 'handoff' AND shelved_at IS NULL) ranked
              WHERE ranked.ordinal > 1);

            ALTER TABLE messages FORCE ROW LEVEL SECURITY;

            CREATE UNIQUE INDEX ix_messages_handoff_child_run_id
            ON messages (((parts -> 0 ->> 'child_run_id')::uuid))
            WHERE parts -> 0 ->> 'type' = 'handoff' AND shelved_at IS NULL;
            """);

    protected override void Down(MigrationBuilder migrationBuilder) =>
        migrationBuilder.Sql("DROP INDEX ix_messages_handoff_child_run_id;");

    #endregion
}
