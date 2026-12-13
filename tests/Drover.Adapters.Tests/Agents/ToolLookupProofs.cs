namespace Drover.Adapters.Tests.Agents;

/// <summary>
/// A run with more tools than its limit lists the built-ins and the lookup tools, and a tool reached through
/// tools_use is decided, approved, recorded and stored as the real tool.
/// </summary>
[Collection(PostgresFixtureDefinition.Name)]
public sealed class ToolLookupProofs(PostgresFixture postgres) : IAsyncLifetime
{
    #region Private Fields

    private ServiceProvider services = null!; // set in InitializeAsync

    private AgentWorld world = null!; // set in InitializeAsync

    #endregion

    #region Interface Implementations

    public async ValueTask InitializeAsync()
    {
        services = postgres.NewServices().BuildServiceProvider();
        world = await AgentWorld.Create(services);
    }

    public ValueTask DisposeAsync() => services.DisposeAsync();

    #endregion

    #region Proofs

    [Fact]
    public async Task A_looked_up_tool_runs_through_the_gate_as_itself_and_the_model_sees_only_its_own_call()
    {
        var run = await NewRun(
            "Update the deal",
            new ToolSpec("note", ToolSensitivity.Write),
            new ToolSpec("crm__find", DefinedByServer: true),
            new ToolSpec("crm__update", ToolSensitivity.Write, DefinedByServer: true));
        var tools = new ScriptedTools().Add("crm__update", """{"updated":true}""");
        var governor = new ScriptedGovernor(tools);
        var model = new ScriptedModel(
            [new ToolCallOutput("c1", ToolLookup.UseName, """{"name":"crm__update","arguments":{"id":"42"}}""")],
            [new TextOutput("Updated.")]);

        var events = await Execute(model, run, governor);

        model.Offered[0].Should().BeEquivalentTo(["note", ToolLookup.FindName, ToolLookup.UseName]);
        governor.Decided.Should().ContainSingle().Which.ToolId.Should().Be(ToolId(run, "crm__update"));
        tools.Count("crm__update").Should().Be(1);
        events.OfType<ToolCallRequested>().Should().ContainSingle(requested => requested.ToolName == "crm__update")
            .Which.Via.Should().Be(ToolLookup.Via);
        model.Requests[1].Should().Contain(new SeenMessage("assistant", $"call c1 {ToolLookup.UseName}"));
        model.Requests[1].Should().Contain(new SeenMessage("tool", """c1 = {"updated":true}"""));

        var stored = await world.Read<IReadOnlyList<Message>>(async db =>
            await db.Messages.Where(message => message.ThreadId == run.ThreadId).ToListAsync());
        stored.SelectMany(message => message.Parts).OfType<ToolCallPart>().Should().ContainSingle(call => call.ToolName == "crm__update");
        var rows = await world.Read<IReadOnlyList<ToolCall>>(async db => await db.ToolCalls.Where(call => call.RunId == run.RunId).ToListAsync());
        rows.Should().ContainSingle(row => row.ToolId == ToolId(run, "crm__update") && row.Status == ToolCallStatus.Completed);
    }

    [Fact]
    public async Task A_looked_up_tool_that_asks_stops_for_approval_as_itself()
    {
        var run = await NewRun(
            "Email the report",
            new ToolSpec("note", ToolSensitivity.Write),
            new ToolSpec("mail__send", ToolSensitivity.Write, RequiresApproval: true, DefinedByServer: true));
        var tools = new ScriptedTools().Add("mail__send", """{"sent":true}""");
        var model = new ScriptedModel(
            [new ToolCallOutput("c1", ToolLookup.UseName, """{"name":"mail__send","arguments":{"to":"team"}}""")],
            [new TextOutput("Sent.")]);

        var asked = await Execute(model, run, new ScriptedGovernor(tools));

        asked.OfType<ApprovalRequested>().Should().ContainSingle(request => request.ToolName == "mail__send" && request.CallId == "c1")
            .Which.Via.Should().Be(ToolLookup.Via);
        asked[^1].Should().Be(new RunFinished(RunOutcome.Waiting));
        tools.Count("mail__send").Should().Be(0);

        var request = asked.OfType<ApprovalRequested>().Single();
        var resumed = await Execute(model, run with { Responses = [new ToolApproval(request.RequestId, request.CallId, Approved: true)] }, new ScriptedGovernor(tools));

        tools.Count("mail__send").Should().Be(1);
        resumed[^1].Should().Be(new RunFinished(RunOutcome.Completed));
    }

    [Fact]
    public async Task A_tools_use_call_for_an_unknown_tool_runs_nothing_and_tells_the_model_to_search()
    {
        var run = await NewRun("Do it", new ToolSpec("note", ToolSensitivity.Write), new ToolSpec("crm__find", DefinedByServer: true));
        var tools = new ScriptedTools().Add("crm__find");
        var governor = new ScriptedGovernor(tools);
        var model = new ScriptedModel(
            [new ToolCallOutput("c1", ToolLookup.UseName, """{"name":"crm__delete_all","arguments":{}}""")],
            [new TextOutput("I could not.")]);

        await Execute(model, run, governor);

        governor.Decided.Should().BeEmpty();
        tools.Count("crm__find").Should().Be(0);
        model.Requests[1].Should().Contain(message => message.Role == "tool" && message.Summary.Contains("No tool is named crm__delete_all"));
    }

    [Fact]
    public async Task A_direct_call_names_no_lookup_and_a_tool_called_by_its_short_name_runs_as_itself()
    {
        var run = await NewRun(
            "Note it and update the deal",
            new ToolSpec("note", ToolSensitivity.Write),
            new ToolSpec("crm__update", ToolSensitivity.Write, DefinedByServer: true));
        var tools = new ScriptedTools().Add("note").Add("crm__update", """{"updated":true}""");
        var governor = new ScriptedGovernor(tools);
        var model = new ScriptedModel(
            [
                new ToolCallOutput("c0", "note", "{}"),
                new ToolCallOutput("c1", ToolLookup.UseName, """{"name":"update","arguments":{"id":"42"}}"""),
            ],
            [new TextOutput("Done.")]);

        var events = await Execute(model, run, governor);

        var requested = events.OfType<ToolCallRequested>().ToList();
        requested.Should().ContainSingle(call => call.ToolName == "note").Which.Via.Should().BeNull();
        requested.Should().ContainSingle(call => call.ToolName == "crm__update").Which.Via.Should().Be(ToolLookup.Via);
        tools.Count("crm__update").Should().Be(1);
    }

    [Fact]
    public async Task The_tools_the_bot_used_lately_and_those_the_message_asks_for_are_listed_without_a_lookup()
    {
        var run = await world.NewRun(
            "Send the invoice to the customer",
            [
                new ToolSpec("note", ToolSensitivity.Write),
                new ToolSpec("crm__find", DefinedByServer: true),
                new ToolSpec("billing__send_invoice", ToolSensitivity.Write, DefinedByServer: true),
                new ToolSpec("files__read", DefinedByServer: true),
                new ToolSpec("mail__archive", DefinedByServer: true),
            ]);
        run = run with
        {
            DirectToolLimit = 1,
            LikelyToolCount = 2,
            RecentToolIds = [ToolId(run, "files__read")],
            ToolQuery = "Send the invoice to the customer",
        };
        var model = new ScriptedModel([new TextOutput("Sent.")]);

        await Execute(model, run, new ScriptedGovernor(new ScriptedTools()));

        model.Offered[0].Should().BeEquivalentTo(["note", "files__read", "billing__send_invoice", ToolLookup.FindName, ToolLookup.UseName]);
    }

    #endregion

    #region Run Setup

    /// <summary>A run that lists one tool by name, so every tool server's tool is looked up.</summary>
    private async Task<RunExecution> NewRun(string text, params ToolSpec[] tools) =>
        await world.NewRun(text, tools) with { DirectToolLimit = 1 };

    private static Guid ToolId(RunExecution run, string name) => run.Tools.Single(tool => tool.Name == name).ToolId;

    private async Task<IReadOnlyList<AgentEvent>> Execute(ScriptedModel model, RunExecution run, ScriptedGovernor governor)
    {
        await using var host = new AgentRuntimeHost(postgres, model);
        List<AgentEvent> events = [];

        await foreach (var agentEvent in host.Runtime.Execute(run, governor, TestContext.Current.CancellationToken))
        {
            events.Add(agentEvent);
        }

        return events;
    }

    #endregion
}
