namespace Drover.Engine.Tests.Connectors;

/// <summary>
/// <c>local.pilot</c> through the real run engine and real PostgreSQL: who is offered it, that every action it takes
/// passes the tool gate as the screen tool that would have made it, what it records, and that no tenant scope is open
/// while the decision model or the computer is asked. The loop's own rules are <see cref="ScreenPilotTests"/>'s.
/// </summary>
public sealed class LocalPilotTests(PostgresServer postgres)
{
    #region Private Fields

    private const string Before = "Name an element by the number in its brackets: [12] is element 12.\n- [3] button Save\n- [7] textfield Title";

    private const string After = "Name an element by the number in its brackets: [12] is element 12.\n- [5] text Saved";

    private const string Plan =
        """{"window":"w1","goal":"Save the note","steps":[{"intent":"Press Save","expect":"The window says Saved"}]}""";

    #endregion

    #region Offering

    [Theory]
    [InlineData("nothing", true)]
    [InlineData("a decision model", false)]
    [InlineData("a decision model that passed its test", false)]
    [InlineData("the fast lane's rule", false)]
    [InlineData("fast mode", false)]
    [InlineData("the look grant", false)]
    [InlineData("nothing, with an old pilot deny", true)]
    public async Task Offered_only_with_fast_mode_a_ready_model_the_rule_and_the_screen_grant(string missing, bool offered)
    {
        var rules = DeploymentPolicy.SelfHosted with { AllowScreenPilot = missing != "the fast lane's rule" };
        await using var world = await World(new ScriptedModel([new TextOutput("Hi.")]), new ScriptedDecisionModel(), rules);
        await Grant(world, GrantEffect.Allow);

        if (missing == "fast mode")
        {
            await world.SetSpaceSettings(new());
        }

        if (missing == "the look grant")
        {
            await world.Revoke(LocalScreenTools.LookName);
            await world.Grant(LocalScreenTools.PilotName, GrantEffect.Allow);
        }

        if (missing == "nothing, with an old pilot deny")
        {
            await world.Grant(LocalScreenTools.PilotName, GrantEffect.Deny);
        }

        if (missing != "a decision model")
        {
            await Connect(world, missing == "a decision model that passed its test" ? ConnectionStatus.Failed : ConnectionStatus.Ready);
        }

        await LocalScreenToolsTests.SeedConnector(world);
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Hello");
        (await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        world.Model.ToolsOffered[0].Contains("local_pilot").Should().Be(offered, $"{missing} is missing");
        world.Model.ToolsOffered[0].Contains("local_look").Should().Be(missing != "the look grant");
        var tools = await world.Transact(services =>
            services.GetRequiredService<GrantService>().ListTools(world.BotId, RunWorld.Token));
        tools.Should().NotContain(tool => tool.Tool.Name == LocalScreenTools.PilotName);
        (world.Model.Requests[0].Options.Instructions ?? string.Empty).Contains(LocalScreenTools.PilotRunGuidance, StringComparison.Ordinal)
            .Should().Be(offered, "only runs with fast computer use are told to use it for routine screen work");
    }

    #endregion

    #region Browser Plans

    [Theory]
    [InlineData("e42")]
    [InlineData("m4294967296")]
    public async Task Browser_decisions_use_the_current_tab_and_reuse_the_queue_result(string reference)
    {
        var judge = Judge();
        var script = BrowserScript("""
            {"goal":"Open the sample","steps":[{"intent":"Open the sample","expect":"The sample says Saved"}]}
            """);
        var vision = reference.StartsWith('e');
        var model = new SpaceDecisionModel(judge, "browser-judge", null) { ReadsPictures = vision };
        await using var world = await LocalScreenToolsTests.ScreenWorld(
            postgres, script, true, null,
            services => services.AddSingleton<FindDecisionModel>(
                _ => (_, _, _) => Task.FromResult<SpaceDecisionModel?>(model)));
        var browser = await ReadyBrowser(world);
        var host = world.StartHost();
        await using var device = new ScriptedComputer(host, world.SpaceId, world.UserId, browser)
        {
            Answer = job =>
            {
                var count = job.Request.GetProperty("steps").GetArrayLength();
                var tree = count == 0
                    ? $"[3] fake\n[{reference}] button \"Open\"\npage text [e4]"
                    : $"[{reference}] text Saved";
                var answer = new { ran = count, stop = ScreenQueueStops.Done, tree, cssWidth = 400, cssHeight = 300 };
                return (JsonSerializer.SerializeToElement(answer), false);
            },
            Picture = job => job.Request.GetProperty("picture").GetBoolean() ? TestPng.Make(800, 600) : null,
        };

        var thread = await world.NewThread();
        var run = await world.Post(thread, "Open the sample.");
        var row = await world.WaitForStatus(run, RunStatus.Completed, RunStatus.Waiting, RunStatus.Failed);
        row.Status.Should().Be(RunStatus.Completed, row.Error?.Message);
        row.Tainted.Should().BeTrue();
        var result = (await world.ReadToolCalls(run)).Single().Result!.Value;
        result.GetProperty("reason").GetString().Should().Be("done");
        result.GetProperty("decisionCalls").GetInt32().Should().Be(2);
        judge.ScopeOpen.Should().OnlyContain(open => !open);
        judge.Requests.Count(request => request.Pictures.Count > 0).Should().Be(vision ? 2 : 0);
        device.Jobs.Should().HaveCount(2);
        foreach (var job in device.Jobs)
        {
            job.Kind.Should().Be("browser");
            job.Request.GetProperty("action").GetString().Should().Be("pilot");
            job.Request.GetProperty("tab").GetInt32().Should().Be(42);
            job.Request.GetProperty("botId").GetGuid().Should().Be(world.BotId);
            job.Request.GetProperty("conversation").GetGuid().Should().Be(thread);
            job.Request.TryGetProperty("plan", out _).Should().BeFalse();
        }

        var click = device.Jobs[1].Request.GetProperty("steps")[0];
        click.GetProperty("do").GetString().Should().Be("click");
        click.GetProperty("element").GetString().Should().Be(reference);
    }

    [Theory]
    [InlineData(true, "needs_planner")]
    [InlineData(false, "device_gone")]
    public async Task Browser_routine_moves_share_one_job_and_stop_before_submit_or_uncertain_delivery(
        bool confirmed, string reason)
    {
        var script = BrowserScript("""
            {"goal":"Review the form","steps":[
                {"intent":"Open details","do":"tap","on":"Details","routine":true},
                {"intent":"Scroll down","do":"scroll","direction":"down","amount":2,"routine":true},
                {"intent":"Submit","do":"tap","on":"Submit","commit":true}]}
            """);
        var judge = Judge();
        await using var world = await World(script, judge);
        var browser = await ReadyBrowser(world);
        var host = world.StartHost();
        await using var device = new ScriptedComputer(host, world.SpaceId, world.UserId, browser)
        {
            Answer = _ => (JsonElement.Parse(confirmed ? """{"ran":2,"stop":"done"}""" : "{}"), false),
        };
        var run = await world.Post(await world.NewThread(), "Review the form.");
        var row = await world.WaitForStatus(run, RunStatus.Completed, RunStatus.Waiting, RunStatus.Failed);
        row.Status.Should().Be(RunStatus.Completed, row.Error?.Message);
        var result = (await world.ReadToolCalls(run)).Single().Result!.Value;
        result.GetProperty("reason").GetString().Should().Be(reason);
        result.GetProperty("decisionCalls").GetInt32().Should().Be(0);
        var steps = device.Jobs.Should().ContainSingle().Subject.Request.GetProperty("steps");
        steps.GetArrayLength().Should().Be(2);
        steps[1].GetProperty("amount").GetInt32().Should().Be(200);
    }

    [Fact]
    public async Task A_browser_plan_sent_despite_the_space_setting_cannot_start_a_job()
    {
        var script = BrowserScript("""
            {"goal":"Open details","steps":[{"intent":"Expand","do":"tap","on":"Details","routine":true}]}
            """);
        var judge = Judge();
        await using var world = await World(script, judge);
        var browser = await ReadyBrowser(world);
        await world.SetSpaceSettings(new());
        var host = world.StartHost();
        await using var device = new ScriptedComputer(host, world.SpaceId, world.UserId, browser);
        var run = await world.Post(await world.NewThread(), "Read the details.");
        var row = await world.WaitForStatus(run, RunStatus.Completed, RunStatus.Waiting, RunStatus.Failed);
        row.Status.Should().Be(RunStatus.Completed, row.Error?.Message);
        (await world.ReadToolCalls(run)).Single().IsError.Should().BeTrue();
        device.Jobs.Should().BeEmpty();
        judge.Requests.Should().NotContain(request => request.State.ContainsKey("goal"));
    }

    private static ScriptedModel BrowserScript(string plan) =>
        new([new ToolCallOutput("browser", "local_browser", $$"""{"action":"pilot","tab":42,"plan":{{plan}}}""")],
            [new TextOutput("Reviewed.")]);

    private static async Task<Connector> ReadyBrowser(RunWorld world)
    {
        await world.Grant(LocalBrowser.Name, GrantEffect.Allow);
        await world.SetSpaceSettings(new() { FastComputerUse = true });
        await Connect(world, ConnectionStatus.Ready);
        return await LocalBrowserTests.Browser(world);
    }

    #endregion

    #region A Plan

    [Fact]
    public async Task A_plan_is_worked_through_by_the_decision_model_and_every_action_is_the_gates_to_allow()
    {
        var judge = Judge();
        await using var world = await World(Script(), judge);
        await Grant(world, GrantEffect.Allow);
        await Connect(world, ConnectionStatus.Ready);
        var connector = await LocalScreenToolsTests.SeedConnector(world);
        var host = world.StartHost();
        await using var computer = Computer(host, world, connector);

        var runId = await world.Post(await LocalScreenToolsTests.NewAllowedThread(world, connector), "Save the note");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        run.Tainted.Should().BeTrue("what a screen shows is text from anywhere");
        var click = computer.Jobs.Should().ContainSingle(job => job.Kind == ConnectorJobKinds.ScreenClick).Subject;
        click.Request.Deserialize<LocalScreenClickJob>()!.Element.Should().Be("3", "the computer is told its own id, never the label the model picked");
        var result = Result(await world.ReadToolCalls(runId));
        result.GetProperty("reason").GetString().Should().Be("done");
        result.GetProperty("stepsDone").GetInt32().Should().Be(1);
        result.GetProperty("actions").GetInt32().Should().Be(1);
        result.GetProperty("decisionCalls").GetInt32().Should().BeGreaterThan(0);
        result.GetProperty("decisionMs").GetInt64().Should().BeGreaterThanOrEqualTo(0);
        judge.Requests.Should().NotBeEmpty();
        judge.ScopeOpen.Should().OnlyContain(open => !open, "no tenant scope is held while the decision model is asked");
        judge.Requests.Should().OnlyContain(request => !request.State.Values.Any(value => value.Contains("[3]", StringComparison.Ordinal)), "the model sees labels, not the computer's ids");
        var usage = await world.ReadUsage(runId);
        usage.Should().Contain(record => record.Model == "scripted-judge" && record.InputTokens > 0, "each decision is recorded on the run");
    }

    [Fact]
    public async Task A_computer_that_knows_batches_gets_the_action_and_sends_the_screen_back_in_one_job()
    {
        var judge = Judge();
        await using var world = await World(Script(), judge);
        await Grant(world, GrantEffect.Allow);
        await Connect(world, ConnectionStatus.Ready);
        var connector = await LocalScreenToolsTests.SeedConnector(world);
        var host = world.StartHost();
        await using var computer = Computer(host, world, connector, batches: true);

        var runId = await world.Post(await LocalScreenToolsTests.NewAllowedThread(world, connector), "Save the note");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        var batch = computer.Jobs.Should().ContainSingle(job => job.Kind == ConnectorJobKinds.ScreenQueue).Subject.Request.Deserialize<LocalScreenQueueJob>()!;
        batch.Steps.Single().Should().BeEquivalentTo(new LocalScreenQueueStep(ScreenQueueActions.Click) { Element = "3", Button = "left" });
        batch.Window.Should().Be("w1");
        computer.Jobs.Should().NotContain(job => job.Kind == ConnectorJobKinds.ScreenClick);
        computer.Jobs.Count(job => job.Kind == ConnectorJobKinds.ScreenTree).Should().Be(1, "the screen after the action came back with the batch");
        var result = Result(await world.ReadToolCalls(runId));
        result.GetProperty("reason").GetString().Should().Be("done");
        result.GetProperty("actions").GetInt32().Should().Be(1);
        result.GetProperty("screen").GetString().Should().Contain("Saved", "the bot goes on from the screen without another look");
    }

    [Theory]
    [InlineData(GrantEffect.Ask, "needs_planner")]
    [InlineData(null, "stuck")]
    public async Task An_action_the_gate_does_not_allow_outright_is_never_taken(GrantEffect? click, string reason)
    {
        var judge = Judge();
        await using var world = await World(Script(), judge);
        await Grant(world, GrantEffect.Allow, click: click);
        await Connect(world, ConnectionStatus.Ready);
        var connector = await LocalScreenToolsTests.SeedConnector(world);
        var host = world.StartHost();
        await using var computer = Computer(host, world, connector);

        var runId = await world.Post(await LocalScreenToolsTests.NewAllowedThread(world, connector), "Save the note");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        computer.Jobs.Should().NotContain(job => job.Kind == ConnectorJobKinds.ScreenClick, "a pick is not a permission");
        var result = Result(await world.ReadToolCalls(runId));
        result.GetProperty("reason").GetString().Should().Be(reason, "a click that asks goes to the bot, and a click the bot lacks is not a choice at all");
        result.GetProperty("actions").GetInt32().Should().Be(0);
    }

    [Fact]
    public async Task A_plan_is_refused_where_the_server_turned_the_fast_lane_off()
    {
        await using var world = await World(Script(), Judge(), DeploymentPolicy.SelfHosted with { AllowScreenPilot = false });
        await Connect(world, ConnectionStatus.Ready);
        var connector = await LocalScreenToolsTests.SeedConnector(world);
        var host = world.StartHost();
        await using var computer = Computer(host, world, connector);
        var call = new BuiltinToolCall(
            JsonElement.Parse(Plan),
            world.BotId,
            Guid.CreateVersion7(),
            Guid.CreateVersion7(),
            host.Services.GetRequiredService<RunScopes>().For(world.SpaceId, world.UserId),
            _ => Task.CompletedTask,
            () => Task.CompletedTask,
            _ => { });
        var tool = host.Services.GetServices<BuiltinTool>().Single(tool => tool.Name == LocalScreenTools.PilotName);

        var refused = await FluentActions.Awaiting(() => tool.Run(call, RunWorld.Token)).Should().ThrowAsync<BuiltinToolException>();

        refused.Which.Message.Should().Be(LocalPilot.TurnedOff);
        computer.Jobs.Should().BeEmpty();
    }

    #endregion

    #region Private Methods

    private Task<RunWorld> World(ScriptedModel script, ScriptedDecisionModel judge, DeploymentPolicy? rules = null) =>
        LocalScreenToolsTests.ScreenWorld(postgres, script, vision: true, rules, judge.InEverySpace());

    private static ScriptedModel Script() =>
        new([new ToolCallOutput("c1", "local_pilot", Plan)], [new TextOutput("Saved.")]);

    private static async Task Grant(RunWorld world, GrantEffect effect, GrantEffect? click = GrantEffect.Allow)
    {
        foreach (var tool in LocalScreenTools.Names.Where(name => name != LocalScreenTools.ClickName))
        {
            await world.Grant(tool, effect);
        }

        if (click is { } clicking)
        {
            await world.Grant(LocalScreenTools.ClickName, clicking);
        }

        await world.SetSpaceSettings(new() { FastComputerUse = true });
    }

    private static Task<bool> Connect(RunWorld world, ConnectionStatus status) =>
        world.Read(db =>
        {
            db.DecisionConnections.Add(new DecisionConnection
            {
                Kind = ScriptedDecisionProvider.ConnectionKind,
                Address = "https://judge.example.test/api/systemone",
                Model = "judge-1",
                Status = status,
            });
            return Task.FromResult(true);
        });

    /// <summary>A decision model that presses Save while the tree offers it, and says the step is done once it reads Saved.</summary>
    private static ScriptedDecisionModel Judge()
    {
        var judge = new ScriptedDecisionModel();
        judge.Answer = (request, _) =>
        {
            var saved = request.State.Values.Any(value => value.Contains("text Saved", StringComparison.Ordinal));
            var answers = new Dictionary<string, DecisionResult>(StringComparer.Ordinal);

            foreach (var question in request.Questions)
            {
                answers[question.Name] = question.Name switch
                {
                    "done" => new DecisionResult { Yes = saved ? 0.97 : 0.02 },
                    "target" => Pick(question, question.Choices.First(choice => choice != "none")),
                    "verb" => Pick(question, "click"),
                    _ when question.Choices.Count > 0 => Pick(question, question.Choices[0]),
                    _ => new DecisionResult { Yes = 0.01 },
                };
            }

            return Task.FromResult(new DecisionAnswer(answers, 100));
        };
        return judge;
    }

    private static DecisionResult Pick(DecisionQuestion question, string choice) =>
        new() { Choices = question.Choices.ToDictionary(name => name, name => name == choice ? 0.94 : 0.06 / question.Choices.Count) };

    /// <summary>A computer whose window says Saved once Save was pressed.</summary>
    private static ScriptedComputer Computer(EngineHost host, RunWorld world, Connector connector, bool batches = false)
    {
        var pressed = false;
        return new(host, world.SpaceId, world.UserId, connector)
        {
            Answer = job =>
            {
                if (job.Kind == ConnectorJobKinds.ScreenClick)
                {
                    pressed = true;
                }

                if (job.Kind == ConnectorJobKinds.ScreenQueue && batches)
                {
                    pressed = true;
                    return (JsonSerializer.SerializeToElement(new LocalScreenQueueResult(1, ScreenQueueStops.Done, Tree: After)), false);
                }

                return job.Kind == ConnectorJobKinds.ScreenTree
                    ? (JsonSerializer.SerializeToElement(new LocalScreenTreeResult(pressed ? After : Before, false)), false)
                    : (JsonSerializer.SerializeToElement(new LocalScreenActionResult(true)), false);
            },
        };
    }

    private static JsonElement Result(List<ToolCall> calls) =>
        calls.Single(call => call.ToolName is "local.pilot" or "local_pilot").Result!.Value;

    #endregion
}
