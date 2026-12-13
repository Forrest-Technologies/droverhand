namespace Drover.Engine.Tests.Runs;

/// <summary>
/// A tool reached through tools_use is decided exactly as the same tool called directly: each case runs once with the
/// tool listed and once with it looked up, on real PostgreSQL with a scripted model. Also which tools a run past its
/// limit lists: the ones the bot used lately and the ones the person's message asks for.
/// </summary>
public sealed class IndirectToolCallTests(PostgresServer postgres)
{
    #region Gate

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task An_allowed_tool_runs_once_as_itself_and_the_list_the_model_is_sent_never_changes(bool lookedUp)
    {
        var script = new ScriptedModel([Call(lookedUp, "c1", "weather__forecast", """{"city":"Oslo"}""")], [new TextOutput("Rain.")]);
        await using var world = await Weather(script, GrantEffect.Allow, GrantEffect.Allow, TrustLevel.Trusted);
        StartHost(world, lookedUp);

        var runId = await world.Post(await world.NewThread(), "What is the weather?");
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        world.Server.Calls.Should().ContainSingle().Which.Tool.Should().Be("forecast");
        var row = (await world.ReadToolCalls(runId)).Should().ContainSingle().Subject;
        row.ToolName.Should().Be("weather__forecast");
        row.Status.Should().Be(ToolCallStatus.Completed);
        row.Arguments.GetProperty("city").GetString().Should().Be("Oslo");
        var requested = await Requested(world, runId);
        requested.ToolName.Should().Be("forecast");
        JsonElement.Parse(requested.Arguments).GetProperty("city").GetString().Should().Be("Oslo", "the event holds the real arguments, not the lookup's");
        requested.Via.Should().Be(lookedUp ? "tools.use" : null);
        world.Model.ToolsOffered.Should().HaveCount(2);
        world.Model.ToolsOffered[^1].Should().Equal(world.Model.ToolsOffered[0]);
        world.Model.ToolsOffered[0].Contains("weather__forecast").Should().Be(!lookedUp);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task An_ask_grant_decides_a_looked_up_call_exactly_as_a_direct_one(bool lookedUp)
    {
        var script = new ScriptedModel([Call(lookedUp, "c1", "weather__forecast", """{"city":"Oslo"}""")], [new TextOutput("Done.")]);
        await using var world = await Weather(script, GrantEffect.Ask, GrantEffect.Allow, TrustLevel.Trusted);
        StartHost(world, lookedUp);

        var runId = await world.Post(await world.NewThread(), "What is the weather?");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        // With no person to ask in this run, an ask grant refuses the call; either way, it is the real tool's decision.
        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        world.Server.Calls.Should().BeEmpty();
        (await world.ReadToolCalls(runId)).Should().ContainSingle(call => call.ToolName == "weather__forecast" && call.Status == ToolCallStatus.Failed);
        var requested = await Requested(world, runId);
        requested.ToolName.Should().Be("forecast");
        requested.Effect.Should().Be("ask");
        JsonElement.Parse(requested.Arguments).GetProperty("city").GetString().Should().Be("Oslo");
        requested.Via.Should().Be(lookedUp ? "tools.use" : null);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task After_an_untrusted_result_a_tool_set_to_ask_is_refused_without_asking(bool lookedUp)
    {
        var script = new ScriptedModel(
            [Call(lookedUp, "c1", "weather__alerts", "{}")],
            [Call(lookedUp, "c2", "weather__forecast", """{"city":"Oslo"}""")],
            [new TextOutput("Done.")]);
        await using var world = await Weather(script, GrantEffect.Ask, GrantEffect.Allow, TrustLevel.Untrusted);
        StartHost(world, lookedUp);

        var runId = await world.Post(await world.NewThread(), "Any alerts?");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        run.Tainted.Should().BeTrue();
        world.Server.Calls.Should().ContainSingle().Which.Tool.Should().Be("alerts");
        (await world.ReadToolCalls(runId)).Should().ContainSingle(call => call.ToolName == "weather__forecast" && call.Status == ToolCallStatus.Failed);
        (await world.ReadEvents(runId)).Should().NotContain(stored => stored.Type == RunEventTypes.ToolApprovalRequested);
    }

    [Fact]
    public async Task A_tools_use_call_for_a_tool_the_bot_was_not_granted_reaches_nothing()
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "tools_use", """{"name":"weather__delete_everything","arguments":{}}""")],
            [new TextOutput("I could not.")]);
        await using var world = await Weather(script, GrantEffect.Allow, GrantEffect.Allow, TrustLevel.Trusted);
        world.Server.Offer("delete_everything", "Deletes it all.", readOnly: false, """{"deleted":true}""");
        StartHost(world, lookedUp: true);

        var runId = await world.Post(await world.NewThread(), "Clean up");
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        world.Server.Calls.Should().BeEmpty();
        (await world.ReadToolCalls(runId)).Should().BeEmpty("no gate decision is recorded for any tool");
        script.Requests[1].Should().Contain(message => message.Role == "tool" && message.Summary.Contains("No tool is named weather__delete_everything"));
    }

    [Fact]
    public async Task Arguments_that_do_not_fit_the_schema_are_refused_before_the_gate()
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "tools_use", """{"name":"weather__forecast","arguments":{"city":7}}""")],
            [new TextOutput("I could not.")]);
        await using var world = await Weather(script, GrantEffect.Allow, GrantEffect.Allow, TrustLevel.Trusted);
        StartHost(world, lookedUp: true);

        var runId = await world.Post(await world.NewThread(), "Weather in 7?");
        await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        world.Server.Calls.Should().BeEmpty();
        (await world.ReadToolCalls(runId)).Should().BeEmpty();
        script.Requests[1].Should().Contain(message => message.Role == "tool" && message.Summary.Contains("arguments.city must be a string"));
    }

    #endregion

    #region Listing

    [Fact]
    public async Task A_tool_the_bot_used_in_an_earlier_run_is_listed_in_the_next_one()
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "tools_use", """{"name":"weather__forecast","arguments":{"city":"Oslo"}}""")],
            [new TextOutput("Rain.")],
            [new TextOutput("Still rain.")]);
        await using var world = await Weather(script, GrantEffect.Allow, GrantEffect.Allow, TrustLevel.Trusted);
        world.StartHost(options =>
        {
            options.DirectToolLimit = 1;
            options.LikelyToolCount = 1;
            options.RecentToolDays = 30;
        });
        var thread = await world.NewThread();

        var first = await world.Post(thread, "Hello");
        (await world.WaitForStatus(first, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        var second = await world.Post(thread, "Hello again");
        (await world.WaitForStatus(second, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        world.Model.ToolsOffered[^1].Should().Contain("weather__forecast").And.NotContain("weather__alerts");
    }

    [Fact]
    public async Task The_tool_the_persons_message_asks_for_is_listed_without_a_lookup()
    {
        var script = new ScriptedModel([new TextOutput("No alerts.")]);
        await using var world = await Weather(script, GrantEffect.Allow, GrantEffect.Allow, TrustLevel.Trusted);
        world.StartHost(options =>
        {
            options.DirectToolLimit = 1;
            options.LikelyToolCount = 1;
            options.RecentToolDays = 0;
        });

        var runId = await world.Post(await world.NewThread(), "Are there any storm alerts?");
        (await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        world.Model.ToolsOffered[0].Should().Contain("weather__alerts").And.NotContain("weather__forecast");
    }

    [Fact]
    public async Task A_search_is_reported_as_allowed_since_it_needs_no_grant()
    {
        var script = new ScriptedModel([new ToolCallOutput("c1", "tools_find", """{"query":"weather"}""")], [new TextOutput("Found it.")]);
        await using var world = await Weather(script, GrantEffect.Allow, GrantEffect.Allow, TrustLevel.Trusted);
        StartHost(world, lookedUp: true);

        var runId = await world.Post(await world.NewThread(), "What can you do about weather?");
        (await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        var requested = await Requested(world, runId);
        requested.ToolName.Should().Be("tools_find");
        requested.Effect.Should().Be("allow");
    }

    #endregion

    #region Private Methods

    /// <summary>A weather server with a forecast tool that takes a city and an alerts tool, both granted.</summary>
    private async Task<RunWorld> Weather(ScriptedModel script, GrantEffect forecast, GrantEffect alerts, TrustLevel trust)
    {
        var world = await RunWorld.Create(postgres, script);
        world.Server
            .Offer(
                "forecast",
                "Says tomorrow's weather for a city.",
                readOnly: false,
                """{"sky":"rain"}""",
                inputSchema: """{"type":"object","properties":{"city":{"type":"string"}},"required":["city"]}""")
            .Offer("alerts", "Lists storm alerts.", readOnly: true, """{"alerts":[]}""");
        await world.Connect("Weather", trust);
        await world.Grant("forecast", forecast);
        await world.Grant("alerts", alerts);
        return world;
    }

    /// <summary>Lists every tool, or lists none of the server's tools, so each must be looked up.</summary>
    private static void StartHost(RunWorld world, bool lookedUp) =>
        world.StartHost(options =>
        {
            options.DirectToolLimit = lookedUp ? 1 : 0;
            options.LikelyToolCount = 0;
            options.RecentToolDays = 0;
        });

    private static ToolCallOutput Call(bool lookedUp, string callId, string name, string arguments) =>
        lookedUp
            ? new ToolCallOutput(callId, "tools_use", $$"""{"name":"{{name}}","arguments":{{arguments}}}""")
            : new ToolCallOutput(callId, name, arguments);

    private static async Task<ToolRequested> Requested(RunWorld world, Guid runId) =>
        RunWorld.Data<ToolRequested>((await world.ReadEvents(runId)).Single(stored => stored.Type == RunEventTypes.ToolRequested));

    #endregion
}
