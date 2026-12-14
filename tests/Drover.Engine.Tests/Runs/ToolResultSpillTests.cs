namespace Drover.Engine.Tests.Runs;

/// <summary>
/// A long result of a run's own tool is shown by its opening and end, the same way on every model call of the run, and
/// <c>tool_result_read</c> reads the rest from the stored row: on real PostgreSQL with a scripted model.
/// </summary>
public sealed class ToolResultSpillTests(PostgresServer postgres)
{
    #region Private Fields

    private static readonly string dump = string.Join('\n', Enumerable.Range(1, 3_000).Select(line => line == 1_500 ? "line 1500 the needle is here" : $"line {line:0000} plain"));

    #endregion

    #region Acceptance

    [Fact]
    public async Task A_long_result_is_shown_the_same_way_on_every_call_and_the_reader_returns_the_rest()
    {
        var tools = new TestTools().Add("test.dump", ToolSensitivity.Read, JsonSerializer.Serialize(dump));
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "test_dump")],
            [new ToolCallOutput("r1", "tool_result_read", """{"id":"c1","offset":6000,"length":100}""")],
            [new ToolCallOutput("r2", "tool_result_read", """{"id":"c1","find":"NEEDLE"}""")],
            [new ToolCallOutput("r3", "tool_result_read", """{"id":"elsewhere"}""")],
            [new TextOutput("Done.")]);
        await using var world = await RunWorld.Create(postgres, script, tools);
        world.StartHost(options => options.ToolResultSpillCharacters = 24_000);

        var thread = await world.NewThread();
        var run = await world.WaitForStatus(await world.Post(thread, "Dump it."), RunStatus.Completed, RunStatus.Failed);
        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);

        var requests = world.Model.Requests;
        requests.Should().HaveCount(5);
        var shown = requests.Skip(1).Select(request => Result(request, "c1")).ToList();
        shown[0].Should().StartWith($"[This result is {dump.Length:N0} characters long.")
            .And.Contain("tool_result_read and id \"c1\"")
            .And.Contain("line 0001 plain").And.Contain("line 3000 plain").And.NotContain("line 1500");
        shown[0].Length.Should().BeLessThan(9_000);
        shown.Should().OnlyContain(text => text == shown[0], "the model sees one version of the result on every call");

        using var slice = JsonDocument.Parse(Result(requests[2], "r1"));
        slice.RootElement.GetProperty("offset").GetInt32().Should().Be(6_000);
        slice.RootElement.GetProperty("text").GetString().Should().Be(dump.Substring(6_000, 100));
        slice.RootElement.GetProperty("next_offset").GetInt32().Should().Be(6_100);
        using var found = JsonDocument.Parse(Result(requests[3], "r2"));
        found.RootElement.GetProperty("found").GetInt32().Should().Be(1);
        found.RootElement.GetProperty("matches")[0].GetProperty("line").GetInt32().Should().Be(1_500);
        Result(requests[4], "r3").Should().Contain("No result with id");

        (await world.ReadMessages(thread)).SelectMany(message => message.Parts).OfType<ToolResultPart>()
            .First().Result.GetString().Should().Be(dump, "the stored result stays whole");
        (await world.ReadEvents(run.Id)).Where(stored => stored.Type == RunEventTypes.ToolRequested).Select(RunWorld.Data<ToolRequested>)
            .Where(requested => requested.ToolName == "tool_result_read").Should().HaveCount(3).And.OnlyContain(requested => requested.Effect == "allow");
    }

    [Fact]
    public async Task Zero_gives_the_result_whole_and_offers_no_reader()
    {
        var tools = new TestTools().Add("test.dump", ToolSensitivity.Read, JsonSerializer.Serialize(dump));
        var script = new ScriptedModel([new ToolCallOutput("c1", "test_dump")], [new TextOutput("Done.")]);
        await using var world = await RunWorld.Create(postgres, script, tools);
        world.StartHost(options => options.ToolResultSpillCharacters = 0);

        var run = await world.WaitForStatus(await world.Post(await world.NewThread(), "Dump it."), RunStatus.Completed, RunStatus.Failed);
        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);

        Result(world.Model.Requests[1], "c1").Should().Contain("line 1500 the needle is here");
        world.Model.ToolsOffered.Should().OnlyContain(offered => !offered.Contains("tool_result_read"));
    }

    #endregion

    #region Private Methods

    private static string Result(ModelChatRequest request, string callId) =>
        request.Messages.SelectMany(message => message.Contents).OfType<ModelToolResult>().Single(result => result.CallId == callId) is { Result: var result }
            ? result.ValueKind is JsonValueKind.String ? result.GetString()! : result.GetRawText()
            : string.Empty;

    #endregion
}
