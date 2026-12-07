using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace Drover.Data.Migrations;

/// <inheritdoc />
public partial class _20261130225335_SimplerCompaction : Migration
{
    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        // Compaction has two strategies left. A bot that kept every message or shortened tool results now summarizes;
        // a bot that cut its oldest messages drops them, as a sliding window does. Only the compaction key changes, so
        // each bot keeps its own start point and keep count. A row that holds no object is left alone, and the code
        // reads a missing or unknown word as summarization, so a bot loads whether or not this ran. The statement is
        // idempotent: a bot already on a current value is not touched. The owner lifts forced row-level security to
        // reach every space's bots and puts it back before the transaction ends.
        migrationBuilder.Sql(
            """
            ALTER TABLE bots NO FORCE ROW LEVEL SECURITY;

            UPDATE bots
            SET memory_settings = jsonb_set(
                memory_settings,
                '{compaction}',
                to_jsonb(CASE memory_settings ->> 'compaction'
                    WHEN 'sliding_window' THEN 'sliding_window'
                    WHEN 'truncation' THEN 'sliding_window'
                    ELSE 'summarization'
                END),
                true)
            WHERE jsonb_typeof(memory_settings) = 'object'
              AND (memory_settings ->> 'compaction') IS DISTINCT FROM CASE memory_settings ->> 'compaction'
                    WHEN 'sliding_window' THEN 'sliding_window'
                    WHEN 'truncation' THEN 'sliding_window'
                    ELSE 'summarization'
                END;

            ALTER TABLE bots FORCE ROW LEVEL SECURITY;
            """);
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        // Nothing to undo. The previous release reads both values written here, ignores the new percent key, and
        // treats a bot that has neither as it always did, so rolling back leaves every bot working.
    }
}
