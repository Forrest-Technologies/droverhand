namespace Drover.Data.Tests;

[Collection(PostgresFixtureDefinition.Name)]
public sealed class CompactionMigrationTests(PostgresFixture postgres)
{
    #region Private Fields

    private const string Before = "20261130181420_GitPersonalAccessTokens";

    private const string Migration = "20261130225335_SimplerCompaction";

    private static readonly (string Stored, string Expected)[] cases =
    [
        ("{\"enabled\":true,\"compaction\":\"none\",\"keep_recent_messages\":3}", "summarization"),
        ("{\"compaction\":\"tool_results\",\"compact_at_tokens\":9000}", "summarization"),
        ("{\"compaction\":\"truncation\",\"compact_at_tokens\":9000,\"keep_recent_messages\":2}", "sliding_window"),
        ("{\"compaction\":\"sliding_window\"}", "sliding_window"),
        ("{\"compaction\":\"summarization\"}", "summarization"),
        ("{\"compaction\":\"a_word_nobody_used\"}", "summarization"),
        ("{\"enabled\":true}", "summarization"),
        ("{}", "summarization"),
    ];

    #endregion

    #region Tests

    [Fact]
    public async Task A_bot_holding_a_legacy_word_loads_whether_or_not_the_migration_ran()
    {
        await using var scratch = await postgres.CreateScratchDatabase();
        await using var provider = scratch.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var bots = await SeedBots(provider, world);
        await Store(scratch, bots);
        await MigrateTo(scratch, Before);

        foreach (var (id, expected, _) in bots)
        {
            (await Load(provider, world, id)).Compaction.Should().Be(Parse(expected), "the code reads a legacy word as the nearest one left");
        }
    }

    [Fact]
    public async Task The_migration_moves_each_bot_to_a_current_word_and_keeps_its_other_settings()
    {
        await using var scratch = await postgres.CreateScratchDatabase();
        await using var provider = scratch.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var bots = await SeedBots(provider, world);
        await Store(scratch, bots);
        await MigrateTo(scratch, Before);
        await MigrateTo(scratch, Migration);

        foreach (var (id, expected, stored) in bots)
        {
            (await Compaction(scratch, id)).Should().Be(expected);
            var loaded = await Load(provider, world, id);
            loaded.Compaction.Should().Be(Parse(expected));
            loaded.CompactAtTokens.Should().Be(Number(stored, "compact_at_tokens"));
            loaded.KeepRecentMessages.Should().Be(Number(stored, "keep_recent_messages"));
        }
    }

    [Fact]
    public async Task Running_the_migration_again_changes_nothing_and_going_back_loses_nothing()
    {
        await using var scratch = await postgres.CreateScratchDatabase();
        await using var provider = scratch.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var bots = await SeedBots(provider, world);
        await Store(scratch, bots);
        await MigrateTo(scratch, Before);
        await MigrateTo(scratch, Migration);
        var first = await Everything(scratch);
        await MigrateTo(scratch, Before);
        await MigrateTo(scratch, Migration);

        (await Everything(scratch)).Should().Equal(first);
    }

    #endregion

    #region Private Methods

    private static async Task<List<(Guid Id, string Expected, string Stored)>> SeedBots(IServiceProvider provider, TenantWorld world)
    {
        await using var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        var connection = CoreRows.NewConnection();
        session.Db.ModelConnections.Add(connection);
        List<(Guid, string, string)> bots = [];

        foreach (var (stored, expected) in cases)
        {
            var bot = CoreRows.NewBot(connection);
            CoreRows.AddBot(session.Db, bot, []);
            bots.Add((bot.Id, expected, stored));
        }

        await session.Commit();
        return bots;
    }

    /// <summary>Writes the stored JSON straight into the column, as an earlier release left it.</summary>
    private static async Task Store(ScratchDatabase scratch, IEnumerable<(Guid Id, string Expected, string Stored)> bots)
    {
        await using var connection = new NpgsqlConnection(scratch.OwnerConnectionString);
        await connection.OpenAsync(TestContext.Current.CancellationToken);
        await using var transaction = await connection.BeginTransactionAsync(TestContext.Current.CancellationToken);
        await Run(connection, transaction, "ALTER TABLE bots NO FORCE ROW LEVEL SECURITY");

        foreach (var (id, _, stored) in bots)
        {
            await using var command = new NpgsqlCommand("UPDATE bots SET memory_settings = @json::jsonb WHERE id = @id", connection, transaction);
            command.Parameters.AddWithValue("json", stored);
            command.Parameters.AddWithValue("id", id);
            await command.ExecuteNonQueryAsync(TestContext.Current.CancellationToken);
        }

        await Run(connection, transaction, "ALTER TABLE bots FORCE ROW LEVEL SECURITY");
        await transaction.CommitAsync(TestContext.Current.CancellationToken);
    }

    private static async Task<string?> Compaction(ScratchDatabase scratch, Guid id)
    {
        var all = await Everything(scratch);
        return all.Single(row => row.StartsWith($"{id}|", StringComparison.Ordinal)).Split('|', 3)[1];
    }

    private static async Task<List<string>> Everything(ScratchDatabase scratch)
    {
        await using var connection = new NpgsqlConnection(scratch.OwnerConnectionString);
        await connection.OpenAsync(TestContext.Current.CancellationToken);
        await using var transaction = await connection.BeginTransactionAsync(TestContext.Current.CancellationToken);
        await Run(connection, transaction, "ALTER TABLE bots NO FORCE ROW LEVEL SECURITY");
        await using var command = new NpgsqlCommand("SELECT id || '|' || (memory_settings ->> 'compaction') || '|' || memory_settings::text FROM bots ORDER BY id", connection, transaction);
        List<string> rows = [];
        await using (var reader = await command.ExecuteReaderAsync(TestContext.Current.CancellationToken))
        {
            while (await reader.ReadAsync(TestContext.Current.CancellationToken))
            {
                rows.Add(reader.GetString(0));
            }
        }

        await Run(connection, transaction, "ALTER TABLE bots FORCE ROW LEVEL SECURITY");
        await transaction.CommitAsync(TestContext.Current.CancellationToken);
        return rows;
    }

    private static async Task Run(NpgsqlConnection connection, NpgsqlTransaction transaction, string sql)
    {
        await using var command = new NpgsqlCommand(sql, connection, transaction);
        await command.ExecuteNonQueryAsync(TestContext.Current.CancellationToken);
    }

    private static async Task<MemorySettings> Load(IServiceProvider provider, TenantWorld world, Guid id)
    {
        await using var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        return await session.Db.Bots.AsNoTracking()
            .Where(found => found.Id == id)
            .Select(found => found.MemorySettings)
            .SingleAsync(TestContext.Current.CancellationToken);
    }

    private static CompactionStrategy Parse(string word) => word is "sliding_window" ? CompactionStrategy.SlidingWindow : CompactionStrategy.Summarization;

    private static int? Number(string json, string key) =>
        JsonElement.Parse(json).TryGetProperty(key, out var value) ? value.GetInt32() : null;

    private static async Task MigrateTo(ScratchDatabase scratch, string target)
    {
        NpgsqlConnection.ClearAllPools();
        var options = new DbContextOptionsBuilder<DroverDbContext>();
        options.UseDroverNpgsql(scratch.OwnerConnectionString);
        await using var context = new DroverDbContext(options.Options);
        await context.GetService<IMigrator>().MigrateAsync(target, TestContext.Current.CancellationToken);
        NpgsqlConnection.ClearAllPools();
    }

    #endregion
}
