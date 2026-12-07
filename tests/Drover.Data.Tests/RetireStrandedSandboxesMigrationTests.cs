namespace Drover.Data.Tests;

/// <summary>
/// Before a change of a bot's sandbox policy retired what it took away, a sandbox whose owner no longer owned it stayed
/// live with nobody to use it or clean it up. The migration retires every such row, in every space, and leaves a
/// correctly owned one alone.
/// </summary>
[Collection(PostgresFixtureDefinition.Name)]
public sealed class RetireStrandedSandboxesMigrationTests(PostgresFixture postgres)
{
    #region Private Fields

    private const string Before = "20261206210653_SuggestionForAllBots";

    private const string Migration = "20261207120000_RetireStrandedSandboxes";

    #endregion

    #region Tests

    [Fact]
    public async Task A_stranded_sandbox_of_each_shape_is_retired_in_every_space_and_a_correctly_owned_one_is_left_alone()
    {
        await using var scratch = await postgres.CreateScratchDatabase();
        await using var provider = scratch.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var inA = await SeedShapes(provider, world.SpaceA, world.UserA1);
        var inB = await SeedShapes(provider, world.SpaceB, world.UserB1);
        await MigrateTo(scratch, Before);
        var migratedAt = DateTimeOffset.UtcNow;
        await MigrateTo(scratch, Migration);

        foreach (var shapes in new[] { inA, inB })
        {
            foreach (var stranded in new[] { shapes.NoSandbox, shapes.Removed, shapes.BeneathSubtree, shapes.SubtreeBeneathSubtree })
            {
                var (state, retireAfter) = await Read(scratch, stranded);
                state.Should().Be("retiring");
                retireAfter.Should().BeCloseTo(migratedAt + TimeSpan.FromDays(7), TimeSpan.FromMinutes(1), "kept for the default retention");
            }

            foreach (var owned in new[] { shapes.Private, shapes.SubtreeOwner, shapes.BeneathRemovedSubtree })
            {
                (await Read(scratch, owned)).State.Should().Be("running", "its owner still owns it");
            }
        }
    }

    #endregion

    #region Private Methods

    /// <summary>
    /// One space's sandboxes, each owned by a bot of one shape: a bot with no sandbox, a removed bot, a private bot
    /// beneath a subtree share, a subtree bot beneath another, a private bot alone, the subtree owner itself, and a
    /// private bot beneath a removed subtree bot. Returns each sandbox's id.
    /// </summary>
    private static async Task<Shapes> SeedShapes(IServiceProvider provider, Guid spaceId, Guid userId)
    {
        await using var session = await TenantSession.Open(provider, spaceId, userId);
        var connection = CoreRows.NewConnection();
        session.Db.ModelConnections.Add(connection);

        Bot NewBot(SandboxPolicy policy, Bot? parent = null, BotStatus status = BotStatus.Active)
        {
            var bot = CoreRows.NewBot(connection, parent);
            bot.SandboxPolicy = policy;
            bot.Status = status;
            return bot;
        }

        var noSandbox = NewBot(SandboxPolicy.None);
        var removed = NewBot(SandboxPolicy.Private, status: BotStatus.Removed);
        var sharing = NewBot(SandboxPolicy.Subtree);
        var beneath = NewBot(SandboxPolicy.Private, sharing);
        var nested = NewBot(SandboxPolicy.Subtree, sharing);
        var alone = NewBot(SandboxPolicy.Private);
        var gone = NewBot(SandboxPolicy.Subtree, status: BotStatus.Removed);
        var beneathGone = NewBot(SandboxPolicy.Private, gone);
        CoreRows.AddBot(session.Db, noSandbox, []);
        CoreRows.AddBot(session.Db, removed, []);
        CoreRows.AddBot(session.Db, sharing, []);
        CoreRows.AddBot(session.Db, beneath, [sharing]);
        CoreRows.AddBot(session.Db, nested, [sharing]);
        CoreRows.AddBot(session.Db, alone, []);
        CoreRows.AddBot(session.Db, gone, []);
        CoreRows.AddBot(session.Db, beneathGone, [gone]);

        Guid Live(Bot owner)
        {
            var sandbox = new Sandbox { OwnerBotId = owner.Id, Provider = "test", ProviderSandboxId = $"sbx{Guid.NewGuid():N}", State = SandboxState.Running };
            new SandboxRepository(session.Db).Add(sandbox);
            return sandbox.Id;
        }

        var shapes = new Shapes(Live(noSandbox), Live(removed), Live(beneath), Live(nested), Live(alone), Live(sharing), Live(beneathGone));
        await session.Commit();
        return shapes;
    }

    private static async Task<(string State, DateTimeOffset? RetireAfter)> Read(ScratchDatabase scratch, Guid sandboxId)
    {
        await using var connection = new NpgsqlConnection(scratch.OwnerConnectionString);
        await connection.OpenAsync(TestContext.Current.CancellationToken);
        await using var transaction = await connection.BeginTransactionAsync(TestContext.Current.CancellationToken);
        await Execute(connection, transaction, "ALTER TABLE sandboxes NO FORCE ROW LEVEL SECURITY");
        await using var command = new NpgsqlCommand("SELECT state, retire_after FROM sandboxes WHERE id = @id", connection, transaction);
        command.Parameters.AddWithValue("id", sandboxId);
        (string State, DateTimeOffset? RetireAfter) row;

        await using (var reader = await command.ExecuteReaderAsync(TestContext.Current.CancellationToken))
        {
            (await reader.ReadAsync(TestContext.Current.CancellationToken)).Should().BeTrue();
            row = (reader.GetString(0), await reader.IsDBNullAsync(1, TestContext.Current.CancellationToken) ? null : new DateTimeOffset(reader.GetDateTime(1)));
        }

        await Execute(connection, transaction, "ALTER TABLE sandboxes FORCE ROW LEVEL SECURITY");
        await transaction.CommitAsync(TestContext.Current.CancellationToken);
        return row;
    }

    private static async Task Execute(NpgsqlConnection connection, NpgsqlTransaction transaction, string sql)
    {
        await using var command = new NpgsqlCommand(sql, connection, transaction);
        await command.ExecuteNonQueryAsync(TestContext.Current.CancellationToken);
    }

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

    #region Nested Types

    private sealed record Shapes(
        Guid NoSandbox,
        Guid Removed,
        Guid BeneathSubtree,
        Guid SubtreeBeneathSubtree,
        Guid Private,
        Guid SubtreeOwner,
        Guid BeneathRemovedSubtree);

    #endregion
}
