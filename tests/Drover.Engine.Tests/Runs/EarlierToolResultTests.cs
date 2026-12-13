namespace Drover.Engine.Tests.Runs;

/// <summary>
/// A long tool result is read whole by the run that called the tool, and only its opening is sent again in later
/// runs of the thread: on real PostgreSQL with a scripted model.
/// </summary>
public sealed class EarlierToolResultTests(PostgresServer postgres)
{
    #region Private Fields

    private static readonly string longList = string.Concat(Enumerable.Range(1, 400).Select(row => $"workflow {row:000}; "));

    #endregion

    #region Acceptance

    [Fact]
    public async Task A_long_result_is_read_whole_by_its_run_and_cut_to_its_opening_in_the_next()
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "n8n__search_workflows", "{}")],
            [new TextOutput("Here are your workflows.")],
            [new TextOutput("Still here.")]);
        await using var world = await World(script);
        world.StartHost(options => options.EarlierToolResultCharacters = 2_000);
        var thread = await world.NewThread();

        var first = await world.Post(thread, "List my workflows");
        (await world.WaitForStatus(first, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        var second = await world.Post(thread, "Thanks");
        (await world.WaitForStatus(second, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        var ownRun = script.Requests[1].Single(message => message.Role == "tool");
        ownRun.Summary.Should().Contain("workflow 400").And.NotContain("earlier turn");
        var laterRun = script.Requests[2].Single(message => message.Role == "tool");
        laterRun.Summary.Should().Contain("This result is from an earlier turn").And.Contain("workflow 001").And.NotContain("workflow 400");
        laterRun.Summary.Length.Should().BeLessThan(1_000);
        (await world.ReadToolCalls(first)).Should().ContainSingle()
            .Which.Result.ToString().Should().Contain("workflow 400", "the stored result stays whole");
    }

    [Fact]
    public async Task Zero_sends_every_earlier_result_whole()
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "n8n__search_workflows", "{}")],
            [new TextOutput("Here are your workflows.")],
            [new TextOutput("Still here.")]);
        await using var world = await World(script);
        world.StartHost(options => options.EarlierToolResultCharacters = 0);
        var thread = await world.NewThread();

        var first = await world.Post(thread, "List my workflows");
        (await world.WaitForStatus(first, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        var second = await world.Post(thread, "Thanks");
        (await world.WaitForStatus(second, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        script.Requests[2].Single(message => message.Role == "tool").Summary.Should().Contain("workflow 400");
    }

    [Fact]
    public async Task A_short_result_is_sent_again_whole()
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "n8n__count_workflows", "{}")],
            [new TextOutput("You have 400.")],
            [new TextOutput("Still 400.")]);
        await using var world = await World(script);
        world.StartHost(options => options.EarlierToolResultCharacters = 2_000);
        var thread = await world.NewThread();

        var first = await world.Post(thread, "How many workflows?");
        (await world.WaitForStatus(first, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        var second = await world.Post(thread, "Thanks");
        (await world.WaitForStatus(second, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        script.Requests[2].Single(message => message.Role == "tool").Summary.Should().Contain("\"count\":400").And.NotContain("earlier turn");
    }

    #endregion

    #region Private Methods

    private async Task<RunWorld> World(ScriptedModel script)
    {
        var world = await RunWorld.Create(postgres, script);
        world.Server
            .Offer("search_workflows", "Lists workflows.", readOnly: true, JsonSerializer.Serialize(new { rows = longList }))
            .Offer("count_workflows", "Counts workflows.", readOnly: true, """{"count":400}""");
        await world.Connect("n8n", TrustLevel.Trusted);
        await world.Grant("search_workflows", GrantEffect.Allow);
        await world.Grant("count_workflows", GrantEffect.Allow);
        return world;
    }

    #endregion
}
