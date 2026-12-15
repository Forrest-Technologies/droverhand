namespace Drover.Engine.Tests.Runs;

public sealed class UsageCostTests(PostgresServer postgres)
{
    #region Public Methods

    [Theory]
    [InlineData(800, 1, 800, 1220)]
    [InlineData(800, null, 800, 2020)]
    [InlineData(800, 0, 800, 420)]
    [InlineData(1200, 1, 1000, 1020)]
    [InlineData(-10, 1, 0, 2020)]
    public async Task Computes_discounted_cost_for_cached_input_tokens_and_records_in_usage(
        int reported, int? rate, int cached, int cost)
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Hello.")]));
        world.Model.UsagePerCall = new ModelTokenUsage(1000, 5, 1005) { CachedInputTokens = reported };
        await world.Read(async db =>
        {
            var entry = await db.ModelCatalog.SingleAsync(
                found => found.ModelConnectionId == world.ConnectionId && found.Model == "scripted", RunWorld.Token);
            entry.OperatorPricing = new ModelPricing
            {
                InputPerMillion = 2_000_000m,
                CachedInputPerMillion = rate * 1_000_000m,
                OutputPerMillion = 4_000_000m,
            };
            return true;
        });
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Hi.");
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed);
        var row = (await world.ReadUsage(runId)).Should().ContainSingle().Subject;
        row.CachedTokens.Should().Be(cached);
        row.InputTokens.Should().Be(1000);
        row.Cost.Should().Be(cost);
        run.Usage.CachedTokens.Should().Be(cached);
        run.Usage.Cost.Should().Be(cost);
        var recorded = (await world.ReadEvents(runId))
            .Where(stored => stored.Type == RunEventTypes.UsageRecorded)
            .Select(RunWorld.Data<UsageRecorded>)
            .Should().ContainSingle().Subject;
        recorded.Cached.Should().Be(cached);
        recorded.Input.Should().Be(1000);
        recorded.Cost.Should().Be(cost);

        var detail = await world.Transact(services => services.GetRequiredService<UsageService>()
            .GetRunUsage(runId, world.UserId, true, RunWorld.Token));
        detail!.Own.CachedTokens.Should().Be(cached);
        detail.OutputTokensPerSecond.Should().BePositive();
        var crew = await world.Transact(services => services.GetRequiredService<UsageService>()
            .GetCrewUsage(UsagePeriods.Week, TimeZoneInfo.Utc, world.UserId, true, RunWorld.Token));
        crew.Crew.Should().ContainSingle().Which.Own.CachedTokens.Should().Be(cached);
        var runs = await world.Transact(services => services.GetRequiredService<UsageService>()
            .ListCostliestRuns(world.BotId, UsagePeriods.Week, TimeZoneInfo.Utc, world.UserId, true, RunWorld.Token));
        runs.Runs.Should().ContainSingle().Which.Usage.CachedTokens.Should().Be(cached);
    }

    [Fact]
    public void A_cache_price_does_not_mask_unknown_input_or_output_prices()
    {
        var pricing = new ModelPricing { CachedInputPerMillion = 1 };
        var call = new ToolModelUsage(null, "scripted", pricing, 100, 0) { CachedInputTokens = 100 };
        RunGovernor.Cost(call).Should().BeNull();
        RunGovernor.Cost(call with { OutputTokens = 1, Pricing = pricing with { InputPerMillion = 2 } })
            .Should().BeNull();
    }

    #endregion
}
