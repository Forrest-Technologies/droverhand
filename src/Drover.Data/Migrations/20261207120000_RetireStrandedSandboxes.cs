#nullable disable

namespace Drover.Data.Migrations;

/// <summary>
/// Retires the live sandboxes whose owner no longer owns them. Before a change of a bot's sandbox policy retired what
/// it took away, such a sandbox stayed live: no use would find it again and the sweep never looked at it, so it was
/// kept at the provider with no end. Data only.
/// </summary>
[DbContext(typeof(DroverDbContext))]
[Migration("20261207120000_RetireStrandedSandboxes")]
public partial class RetireStrandedSandboxes : Migration
{
    #region Public Methods

    protected override void Up(MigrationBuilder migrationBuilder)
    {
        // A sandbox is stranded when its owner has no sandbox (policy none), was removed, or sits beneath a bot of its own
        // space that shares one with its whole subtree. Each such row becomes retiring and is kept for the default
        // retention of seven days, as a removed bot's is, so the sweep pauses it on its next pass and destroys it after.
        // The policies apply to the tables' owner too, and a migration runs with no tenant, so it would see no row: the
        // owner reads past them for this one statement, and they are forced again before the migration's transaction
        // commits. Every row the statement joins carries the sandbox's own space.
        migrationBuilder.Sql(
            """
            ALTER TABLE sandboxes NO FORCE ROW LEVEL SECURITY;
            ALTER TABLE bots NO FORCE ROW LEVEL SECURITY;
            ALTER TABLE bot_ancestors NO FORCE ROW LEVEL SECURITY;

            UPDATE sandboxes AS s
            SET state = 'retiring', retire_after = now() + interval '7 days'
            WHERE s.state IN ('creating', 'running', 'paused')
              AND (
                EXISTS (
                  SELECT 1 FROM bots AS owner
                  WHERE owner.space_id = s.space_id AND owner.id = s.owner_bot_id
                    AND (owner.sandbox_policy = 'none' OR owner.status = 'removed'))
                OR EXISTS (
                  SELECT 1
                  FROM bot_ancestors AS link
                  JOIN bots AS above ON above.space_id = link.space_id AND above.id = link.ancestor_bot_id
                  WHERE link.space_id = s.space_id
                    AND link.descendant_bot_id = s.owner_bot_id
                    AND link.distance > 0
                    AND above.status <> 'removed'
                    AND above.sandbox_policy = 'subtree'));

            ALTER TABLE bot_ancestors FORCE ROW LEVEL SECURITY;
            ALTER TABLE bots FORCE ROW LEVEL SECURITY;
            ALTER TABLE sandboxes FORCE ROW LEVEL SECURITY;
            """);
    }

    protected override void Down(MigrationBuilder migrationBuilder)
    {
        // Nothing to undo: a retirement is not taken back, and by now the sweep may have destroyed the sandbox.
    }

    #endregion
}
