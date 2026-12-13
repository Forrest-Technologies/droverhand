namespace Drover.Data.Tests;

/// <summary>
/// The tools a bot used lately, which a run past its direct tool limit lists first: newest first, only that bot's,
/// only in the window, bounded, kept in its space, and served by an index.
/// </summary>
[Collection(PostgresFixtureDefinition.Name)]
public sealed class RecentToolTests(PostgresFixture postgres)
{
    #region Tests

    [Fact]
    public async Task A_bots_tools_come_newest_first_within_the_window_and_bounded()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var seeded = await Seed(provider, world);

        await using var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        var repository = new ToolCallRepository(session.Db);
        var since = DateTimeOffset.UtcNow.AddDays(-30);

        (await repository.ListRecentToolIds(world.SpaceA, seeded.Bot, since, 10, Token))
            .Should().Equal(seeded.Newest, seeded.Older);
        (await repository.ListRecentToolIds(world.SpaceA, seeded.Bot, since, 1, Token))
            .Should().Equal(seeded.Newest);
        (await repository.ListRecentToolIds(world.SpaceA, seeded.OtherBot, since, 10, Token))
            .Should().Equal(seeded.OtherBotsTool);
    }

    [Fact]
    public async Task Another_space_reads_none_of_a_bots_tools()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var seeded = await Seed(provider, world);

        await using var session = await TenantSession.Open(provider, world.SpaceB, world.UserB1);

        (await new ToolCallRepository(session.Db).ListRecentToolIds(world.SpaceA, seeded.Bot, DateTimeOffset.UtcNow.AddDays(-30), 10, Token))
            .Should().BeEmpty();
    }

    [Fact]
    public async Task The_query_is_served_by_the_runs_index_on_space_bot_and_start()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var seeded = await Seed(provider, world, olderRuns: 400);
        await using (var admin = new NpgsqlConnection(postgres.AdminConnectionString))
        {
            await admin.OpenAsync(Token);
            await using var analyze = new NpgsqlCommand("ANALYZE runs; ANALYZE tool_calls;", admin);
            await analyze.ExecuteNonQueryAsync(Token);
        }

        await using var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1);

        var sql = ToolCallRepository.RecentToolIds(session.Db, world.SpaceA, seeded.Bot, DateTimeOffset.UtcNow.AddDays(-30), 10).ToQueryString();

        (await QueryPlan.Explain(session.Db, QueryPlan.WithLiteralParameters(sql)))
            .Should().Contain("ix_runs_space_id_bot_id_started_at");
    }

    #endregion

    #region Private Methods

    private static CancellationToken Token => TestContext.Current.CancellationToken;

    /// <summary>
    /// One bot with a tool used two hours ago, one used yesterday and one used forty days ago, and another bot with a
    /// tool of its own. <paramref name="olderRuns"/> more of the bot's runs, from before the window, give the planner
    /// a history to choose an index by.
    /// </summary>
    private static async Task<Seeded> Seed(IServiceProvider provider, TenantWorld world, int olderRuns = 0)
    {
        await using var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        var model = CoreRows.NewConnection();
        var bot = CoreRows.NewBot(model);
        var otherBot = CoreRows.NewBot(model);
        var tools = Enumerable.Range(0, 4).Select(_ => CoreRows.NewTool()).ToList();
        var thread = CoreRows.NewThread(bot, world.UserA1, world.UserA1);
        session.Db.ModelConnections.Add(model);
        session.Db.Tools.AddRange(tools);
        CoreRows.AddBot(session.Db, bot, []);
        CoreRows.AddBot(session.Db, otherBot, []);
        session.Db.Threads.Add(thread);
        var now = DateTimeOffset.UtcNow;

        (Bot Owner, Tool Tool, DateTimeOffset Started)[] calls =
        [
            (bot, tools[0], now.AddDays(-1)),
            (bot, tools[1], now.AddHours(-2)),
            (bot, tools[0], now.AddDays(-2)),
            (bot, tools[2], now.AddDays(-40)),
            (otherBot, tools[3], now.AddHours(-1)),
            .. Enumerable.Range(0, olderRuns).Select(day => (bot, tools[2], now.AddDays(-41 - day))),
        ];

        foreach (var (owner, tool, started) in calls)
        {
            var run = CoreRows.NewRun(owner, world.UserA1, RunStatus.Completed);
            run.ThreadId = thread.Id;
            run.StartedAt = started;
            session.Db.Runs.Add(run);
            session.Db.ToolCalls.Add(new ToolCall
            {
                RunId = run.Id,
                ThreadId = thread.Id,
                AudienceUserId = thread.AudienceUserId,
                ToolId = tool.Id,
                ToolName = "example",
                Arguments = CoreRows.EmptyJson(),
                Status = ToolCallStatus.Completed,
            });
        }

        await session.Commit();
        return new(bot.Id, otherBot.Id, tools[1].Id, tools[0].Id, tools[3].Id);
    }

    #endregion

    #region Nested Types

    private sealed record Seeded(Guid Bot, Guid OtherBot, Guid Newest, Guid Older, Guid OtherBotsTool);

    #endregion
}
