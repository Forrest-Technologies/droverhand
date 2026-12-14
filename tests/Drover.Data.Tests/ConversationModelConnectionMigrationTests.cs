namespace Drover.Data.Tests;

[Collection(PostgresFixtureDefinition.Name)]
public sealed class ConversationModelConnectionMigrationTests(PostgresFixture postgres)
{
    #region Tests

    [Fact]
    public async Task Adding_the_connection_keeps_legacy_choices_without_rewriting_threads()
    {
        await using var scratch = await postgres.CreateScratchDatabase();
        await using var provider = scratch.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var threadId = await SeedLegacyChoice(provider, world);
        await MigrateTo(scratch, "20261130112057_GitAccounts");
        var before = await ThreadFileNode(scratch);
        await MigrateTo(scratch, "20261130133307_ConversationModelConnections");
        var after = await ThreadFileNode(scratch);

        await using var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        // Only the columns this migration is about: the schema stops here, before later columns exist.
        var thread = await session.Db.Threads.AsNoTracking()
            .Where(row => row.Id == threadId)
            .Select(row => new { row.Model, row.ModelConnectionId })
            .SingleAsync(TestContext.Current.CancellationToken);
        thread.Model.Should().Be("legacy-choice");
        thread.ModelConnectionId.Should().BeNull();
        after.Should().Be(before, "adding a nullable column with no default must not rewrite the threads table");
    }


    [Fact]
    public async Task Conversations_stored_before_the_migration_follow_the_bots_settings()
    {
        await using var scratch = await postgres.CreateScratchDatabase();
        await using var provider = scratch.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var threadId = await SeedLegacyChoice(provider, world);
        await MigrateTo(scratch, "20261202200000_LiveSecretSubmissions");
        var before = await ThreadFileNode(scratch);
        await MigrateTo(scratch, "20261203114545_ModelPickerData");
        var after = await ThreadFileNode(scratch);

        await using var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        // Only the columns this migration is about: the schema stops here, before later columns exist.
        var thread = await session.Db.Threads.AsNoTracking()
            .Where(row => row.Id == threadId)
            .Select(row => new { row.Model, row.ReasoningEffort, row.WebSearch })
            .SingleAsync(TestContext.Current.CancellationToken);
        thread.Model.Should().Be("legacy-choice", "the stored choice is untouched");
        thread.ReasoningEffort.Should().BeNull("null follows the bot's effort, as every conversation did before");
        thread.WebSearch.Should().BeNull("null follows the bot's web search, as every conversation did before");
        after.Should().Be(before, "adding nullable columns with no default must not rewrite the threads table");
    }

    #endregion

    #region Private Methods

    private static async Task<Guid> SeedLegacyChoice(IServiceProvider provider, TenantWorld world)
    {
        await using var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        var connection = new ModelConnection
        {
            Name = "Legacy",
            Kind = ModelConnectionKinds.Compatible,
            BaseUrl = "https://models.example.test/v1",
            Status = ConnectionStatus.Ready,
        };
        var bot = new Bot
        {
            Name = "Legacy bot",
            Handle = "legacy-bot",
            ModelConnectionId = connection.Id,
            Model = "default",
        };
        var thread = new ChatThread
        {
            SpaceId = world.SpaceA,
            AudienceUserId = world.UserA1,
            OwnerUserId = world.UserA1,
            BotId = bot.Id,
            Model = "legacy-choice",
        };
        session.Db.ModelConnections.Add(connection);
        session.Db.Bots.Add(bot);
        session.Db.Threads.Add(thread);
        await session.Commit();
        return thread.Id;
    }

    private static async Task MigrateTo(ScratchDatabase scratch, string? target)
    {
        NpgsqlConnection.ClearAllPools();
        var options = new DbContextOptionsBuilder<DroverDbContext>();
        options.UseDroverNpgsql(scratch.OwnerConnectionString);
        await using var context = new DroverDbContext(options.Options);
        await context.GetService<IMigrator>().MigrateAsync(target, TestContext.Current.CancellationToken);
        NpgsqlConnection.ClearAllPools();
    }

    private static async Task<string> ThreadFileNode(ScratchDatabase scratch)
    {
        await using var connection = new NpgsqlConnection(scratch.OwnerConnectionString);
        await connection.OpenAsync(TestContext.Current.CancellationToken);
        await using var command = new NpgsqlCommand(
            "SELECT pg_relation_filenode('threads'::regclass)::text",
            connection);
        return (string)(await command.ExecuteScalarAsync(TestContext.Current.CancellationToken))!;
    }

    #endregion
}
