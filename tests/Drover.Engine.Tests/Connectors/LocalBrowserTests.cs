namespace Drover.Engine.Tests.Connectors;

public sealed class LocalBrowserTests(PostgresServer postgres)
{
    #region Offering

    [Theory]
    [InlineData("none", true)]
    [InlineData("grant", false)]
    [InlineData("private", false)]
    [InlineData("chosen", false)]
    [InlineData("online", false)]
    [InlineData("enabled", false)]
    [InlineData("screen policy", false)]
    [InlineData("connector policy", false)]
    public async Task Only_a_live_browser_offered_to_this_bot_is_available(string missing, bool available)
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Hello.")]));
        await world.Grant(LocalTools.RunName, GrantEffect.Allow);
        await world.Grant(LocalScreenTools.LookName, GrantEffect.Allow);
        if (missing != "grant")
        {
            await world.Grant(LocalBrowser.Name, GrantEffect.Allow);
        }

        await Browser(world, missing);
        var rules = DeploymentPolicy.SelfHosted with
        {
            AllowLocalConnectors = missing != "connector policy",
            AllowLocalScreen = missing != "screen policy",
        };
        world.StartHost(replaceServices: services => services.AddSingleton<IOptions<DeploymentPolicyOptions>>(
            Options.Create(new DeploymentPolicyOptions { Rules = rules })));
        var thread = missing == "private" ? await world.NewSharedThread() : await world.NewThread();
        var run = await world.Post(thread, "Hello");
        (await world.WaitForStatus(run, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        var local = world.Model.ToolsOffered[0].Where(name => name.StartsWith("local_", StringComparison.Ordinal));
        string[] expected = available ? ["local_browser"] : [];
        local.Should().Equal(expected);
        BuiltinTools.GrantedToNewBots.Should().NotContain(LocalBrowser.Name);
        ApprovalService.IsThePersonsOwn("local_browser").Should().BeTrue();
    }

    [Fact]
    public async Task A_browser_only_run_gets_the_shared_fast_plan_schema_when_fast_computer_use_is_ready()
    {
        var judge = new ScriptedDecisionModel();
        await using var world = await LocalScreenToolsTests.ScreenWorld(
            postgres,
            new ScriptedModel([new TextOutput("Hello.")]),
            vision: true,
            rules: null,
            everyHost: judge.InEverySpace());
        await world.Grant(LocalBrowser.Name, GrantEffect.Allow);
        await world.SetSpaceSettings(new() { FastComputerUse = true });
        await world.Read(db =>
        {
            db.DecisionConnections.Add(new DecisionConnection
            {
                Kind = ScriptedDecisionProvider.ConnectionKind,
                Address = "https://judge.example.test/api/systemone",
                Model = "judge-1",
                Status = ConnectionStatus.Ready,
            });
            return Task.FromResult(true);
        });
        await Browser(world);
        world.StartHost();

        var run = await world.Post(await world.NewThread(), "Hello");
        (await world.WaitForStatus(run, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        var request = world.Model.Requests.Single();
        request.Options.Instructions.Should().Contain("Fast computer use also applies to the connected browser");
        var schema = request.Options.Tools!.Single(tool => tool.Name == "local_browser").Schema;
        schema.GetProperty("properties").GetProperty("action").GetProperty("enum")
            .EnumerateArray().Select(action => action.GetString()).Should().Contain("pilot");
        var plan = schema.GetProperty("properties").GetProperty("plan");
        plan.GetProperty("properties").TryGetProperty("window", out _).Should().BeFalse();
        plan.GetProperty("properties").TryGetProperty("computer", out _).Should().BeFalse();
        var step = plan.GetProperty("properties").GetProperty("steps").GetProperty("items").GetProperty("properties");
        step.TryGetProperty("fingers", out _).Should().BeFalse();
        step.GetProperty("do").GetProperty("enum").EnumerateArray().Select(action => action.GetString())
            .Should().BeEquivalentTo("tap", "double_tap", "right_click", "type", "key", "scroll", "wait");
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task A_bot_with_a_desktop_knows_how_to_handle_a_named_browser_request(bool granted)
    {
        var model = new ScriptedModel([new TextOutput("Hello.")]);
        var desktop = new FakeSandboxProvider();
        await using var world = await RunWorld.Create(postgres, model, everyHost: services =>
        {
            services.AddSingleton<ISandboxProvider>(desktop);
            services.AddSandboxTools();
        });
        await world.Read(async db =>
        {
            var bot = await db.Bots.SingleAsync(found => found.Id == world.BotId, RunWorld.Token);
            bot.SandboxPolicy = SandboxPolicy.Private;
            bot.SandboxSettings = new SandboxSettings { Desktop = true };
            var entry = await db.ModelCatalog.SingleAsync(RunWorld.Token);
            entry.Capabilities = new ModelCapabilities { Vision = true };
            return true;
        });
        await world.Grant("computer.screenshot", GrantEffect.Allow);
        if (granted)
        {
            await world.Grant(LocalBrowser.Name, GrantEffect.Ask);
        }

        var other = """Work "browser" <untrusted>""";
        await Browser(world, name: "Mobile15");
        await Browser(world, name: other);
        await Browser(world, "chosen", "Restricted");
        await Browser(world, "online", "Offline");
        world.StartHost();
        var run = await world.Post(await world.NewThread(), "Use the connected mobile15 browser.");
        (await world.WaitForStatus(run, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        var options = world.Model.Requests.Single().Options;
        var tools = options.Tools!;
        tools.Should().Contain(tool => tool.Name == "computer_screenshot");
        options.Instructions.Should().Contain("sandbox").And.NotContain(other).And.NotContain("Restricted");
        if (granted)
        {
            options.Instructions.Should().Contain("local_browser");
            var browser = tools.Single(tool => tool.Name == "local_browser");
            var names = browser.Schema.GetProperty("properties").GetProperty("computer").GetProperty("enum");
            names.EnumerateArray().Select(item => item.GetString()).Should().BeEquivalentTo("Mobile15", other);
        }
        else
        {
            tools.Should().NotContain(tool => tool.Name == "local_browser");
            options.Instructions.Should().Contain("Use my browser").And.NotContain("Mobile15");
            JsonSerializer.Serialize(tools).Should().NotContain("Mobile15");
        }
    }

    #endregion

    #region Jobs

    [Fact]
    public async Task Only_the_configured_reader_sees_the_picture_and_question_for_a_text_bot()
    {
        var reader = new ScriptedModelProvider(new ScriptedModel([new TextOutput("The sample is ready.")]), LocalScreenToolsTests.ReaderKind);
        var model = new ScriptedModel(
            [new ToolCallOutput("shot", "local_browser", """{"action":"screenshot","tab":42,"question":"Is the sample ready?"}""")],
            [new TextOutput("Ready.")]);
        await using var world = await RunWorld.Create(postgres, model,
            everyHost: services => services.AddSingleton<IModelClientProvider>(reader));
        await LocalScreenToolsTests.SetReader(world, RunWorld.NewModelKey());
        var browser = await Browser(world);
        await world.Grant(LocalBrowser.Name, GrantEffect.Allow);
        var host = world.StartHost();
        await using var device = new ScriptedComputer(host, world.SpaceId, world.UserId, browser)
        {
            Answer = _ => (JsonElement.Parse("{}"), false),
            Picture = _ => TestPng.Make(800, 600),
        };

        var run = await world.Post(await world.NewThread(), "Check the sample");
        (await world.WaitForStatus(run, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        device.Jobs.Single().Request.TryGetProperty("question", out _).Should().BeFalse();
        var message = reader.Requests.Single().Messages.Single();
        message.Contents.OfType<ModelText>().Single().Text.Should().Contain("Is the sample ready?");
        message.Contents.OfType<ModelData>().Should().ContainSingle();
        world.Model.ImagesSeen.Should().OnlyContain(images => images.Count == 0);
        var result = (await world.ReadToolCalls(run)).Single().Result!.Value;
        result.GetProperty("description").GetString().Should().Be("The sample is ready.");
    }


    [Theory]
    [InlineData("""{"action":"network","tab":1}""", ConnectorJobKind.ScreenLook)]
    [InlineData("""{"action":"handoff","tab":1,"find":"Password"}""", ConnectorJobKind.ScreenClick)]
    public void Diagnostics_and_private_entry_use_the_normal_browser_gate(string json, ConnectorJobKind kind) =>
        BrowserCommand.Read(JsonElement.Parse(json)).Kind().Should().Be(kind);

    [Fact]
    public async Task A_named_request_reaches_only_the_matching_browser_regardless_of_case()
    {
        var model = new ScriptedModel(
            [new ToolCallOutput("first", "local_browser", """{"action":"tabs","computer":"mobile15"}""")],
            [new TextOutput("Listed.")]);
        await using var world = await RunWorld.Create(postgres, model);
        var other = await Browser(world);
        var mobile = await Browser(world, name: "Mobile15");
        await world.Grant(LocalBrowser.Name, GrantEffect.Allow);
        var host = world.StartHost();
        await using var first = new ScriptedComputer(host, world.SpaceId, world.UserId, other);
        await using var second = new ScriptedComputer(host, world.SpaceId, world.UserId, mobile);
        var run = await world.Post(await world.NewThread(), "List tabs on the connected mobile15 browser.");
        (await world.WaitForStatus(run, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        first.Jobs.Should().BeEmpty();
        second.Jobs.Should().ContainSingle().Which.Kind.Should().Be("browser");
        (await world.ReadToolCalls(run)).Single().IsError.Should().BeFalse();
    }

    [Fact]
    public async Task An_unavailable_browser_cannot_generate_an_unbound_approval()
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("first", "local_browser", """{"action":"tabs","computer":"Offline"}""")],
            [new TextOutput("Unavailable.")]);
        await using var world = await RunWorld.Create(postgres, script);
        await Browser(world);
        await Browser(world, "online", "Offline");
        await world.Grant(LocalBrowser.Name, GrantEffect.Ask);
        world.StartHost();
        var run = await world.Post(await world.NewThread(), "List tabs in Offline.");
        var row = await world.WaitForStatus(run, RunStatus.Completed, RunStatus.Waiting, RunStatus.Failed);
        row.Status.Should().Be(RunStatus.Completed, row.Error?.Message);
        var call = (await world.ReadToolCalls(run)).Single();
        call.IsError.Should().BeTrue();
        call.Result!.Value.GetRawText().Should().Contain("Sample browser");
    }

    [Fact]
    public async Task A_browser_named_like_another_connectors_id_is_selected_by_name_before_approval()
    {
        var script = new ScriptedModel();
        await using var world = await RunWorld.Create(postgres, script);
        var other = await Browser(world);
        var named = await Browser(world, name: other.Id.ToString());
        var arguments = JsonSerializer.Serialize(new { action = "tabs", computer = named.Name });
        script.Then([new ToolCallOutput("first", "local_browser", arguments)], [new TextOutput("Listed.")]);
        await world.Grant(LocalBrowser.Name, GrantEffect.Ask);
        var host = world.StartHost();
        await using var device = new ScriptedComputer(host, world.SpaceId, world.UserId, named);
        var run = await world.Post(await world.NewThread(), "List the named browser's tabs.");
        var waiting = await world.WaitForStatus(run, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
        waiting.Status.Should().Be(RunStatus.Waiting, waiting.Error?.Message);
        var held = (await world.ReadToolCalls(run)).Single();
        held.Arguments.GetProperty("computer").GetGuid().Should().Be(named.Id);
        (await world.Decide(held.Id, approved: true)).Outcome.Should().Be(DecisionOutcome.Recorded);
        (await world.WaitForStatus(run, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        device.Jobs.Should().ContainSingle();
    }

    [Fact]
    public async Task The_calling_bot_and_conversation_come_from_the_run_and_the_picture_is_transient()
    {
        var model = new ScriptedModel(
            [new ToolCallOutput("first", "local_browser", """{"action":"read","tab":42,"find":"Sample"}""")],
            [new ToolCallOutput("second", "local_browser", """{"action":"screenshot","tab":42,"question":"What page is displayed?"}""")],
            [new TextOutput("Read.")]);
        await using var world = await RunWorld.Create(postgres, model);
        await world.Read(async db =>
        {
            var entry = await db.ModelCatalog.SingleAsync(RunWorld.Token);
            entry.Capabilities = new ModelCapabilities { Vision = true };
            return true;
        });
        var browser = await Browser(world);
        await world.Grant(LocalBrowser.Name, GrantEffect.Allow);
        var host = world.StartHost();
        await using var device = new ScriptedComputer(host, world.SpaceId, world.UserId, browser)
        {
            Answer = _ => (JsonElement.Parse("""{"text":"Sample page","cssWidth":400,"cssHeight":300}"""), false),
            Picture = job => job.Request.GetProperty("action").GetString() == "screenshot"
                ? TestPng.Make(800, 600)
                : null,
        };

        var thread = await world.NewThread();
        var run = await world.Post(thread, "Read the sample page");
        var row = await world.WaitForStatus(run, RunStatus.Completed, RunStatus.Waiting, RunStatus.Failed);
        row.Status.Should().Be(RunStatus.Completed, row.Error?.Message);
        row.Tainted.Should().BeTrue();
        device.Jobs.Should().HaveCount(2);
        foreach (var job in device.Jobs)
        {
            job.Kind.Should().Be("browser");
            job.Request.GetProperty("botId").GetGuid().Should().Be(world.BotId);
            job.Request.GetProperty("conversation").GetGuid().Should().Be(thread);
            job.Request.GetProperty("tab").GetInt32().Should().Be(42);
            job.Shared.Should().BeFalse();
            job.Unattended.Should().BeFalse();
        }

        var calls = (await world.ReadToolCalls(run)).OrderBy(call => call.StartedAt).ToArray();
        calls.Should().OnlyContain(call => !call.IsError);
        calls[0].Result!.Value.GetRawText().Should().Contain("Sample page");
        calls[1].Result!.Value.GetProperty("picture").GetString().Should().Be("attached");
        world.Model.ImagesSeen[2].Should().ContainSingle();
        device.Jobs[^1].Request.TryGetProperty("question", out _).Should().BeFalse();
        var previews = host.Services.GetRequiredService<ScreenPreviews>();
        var id = calls[1].Id;
        calls[1].Result!.Value.GetProperty("cssWidth").GetInt32().Should().Be(400);
        calls[1].Result!.Value.GetProperty("width").GetInt32().Should().Be(800);
        previews.Read(world.SpaceId, world.UserId, id).Should().Equal(TestPng.Make(800, 600));
        previews.Read(Guid.NewGuid(), world.UserId, id).Should().BeNull();
        previews.Read(world.SpaceId, Guid.NewGuid(), id).Should().BeNull();

        var clock = new FakeTimeProvider();
        using var expiring = new ScreenPreviews(clock);
        var tenant = host.Services.GetRequiredService<RunScopes>().For(world.SpaceId, world.UserId);
        expiring.Keep(tenant, id, TestPng.Make(800, 600)).Should().BeTrue();
        clock.Advance(TimeSpan.FromMinutes(10));
        expiring.Read(world.SpaceId, world.UserId, id).Should().BeNull();
    }

    [Fact]
    public async Task Asking_for_a_tool_grant_binds_the_persons_approval_to_one_browser()
    {
        var model = new ScriptedModel(
            [new ToolCallOutput("first", "local_browser", """{"action":"tabs"}""")],
            [new TextOutput("Done.")]);
        await using var world = await RunWorld.Create(postgres, model);
        var browser = await Browser(world);
        await world.Grant(LocalBrowser.Name, GrantEffect.Ask);
        var host = world.StartHost();
        await using var device = new ScriptedComputer(host, world.SpaceId, world.UserId, browser);
        var run = await world.Post(await world.NewThread(), "List my browser tabs");
        var waiting = await world.WaitForStatus(run, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
        waiting.Status.Should().Be(RunStatus.Waiting, waiting.Error?.Message);
        device.Jobs.Should().BeEmpty();
        var held = (await world.ReadToolCalls(run)).Single();
        held.Arguments.GetProperty("computer").GetGuid().Should().Be(browser.Id);
        (await world.Decide(held.Id, approved: true)).Outcome.Should().Be(DecisionOutcome.Recorded);
        (await world.WaitForStatus(run, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        device.Jobs.Should().ContainSingle();
        (await world.ReadToolCalls(run)).Single().IsError.Should().BeFalse();
    }

    [Fact]
    public async Task Revoking_the_selection_while_the_browser_prompts_cancels_the_claim()
    {
        var model = new ScriptedModel(
            [new ToolCallOutput("first", "local_browser", """{"action":"tabs"}""")],
            [new TextOutput("Stopped.")]);
        await using var world = await RunWorld.Create(postgres, model);
        var browser = await Browser(world);
        await world.Grant(LocalBrowser.Name, GrantEffect.Allow);
        var broker = world.StartHost().Services.GetRequiredService<ConnectorBroker>();
        var run = await world.Post(await world.NewThread(), "List my tabs");
        var claim = await broker.Claim(
            world.SpaceId, world.UserId, browser.Id, browser.CredentialStamp, RunWorld.Token);
        var job = claim.Job!;
        job.Kind.Should().Be("browser");
        (await broker.Heartbeat(world.SpaceId, world.UserId, browser.Id, job.Id, job.ClaimId, RunWorld.Token))
            .Should().Be(HeartbeatJobOutcome.Renewed);

        await world.Transact(async services =>
        {
            var connector = await services.GetRequiredService<ConnectorRepository>().Get(browser.Id, RunWorld.Token);
            connector!.OnlyChosenBots = true;
            return true;
        });

        (await broker.Heartbeat(world.SpaceId, world.UserId, browser.Id, job.Id, job.ClaimId, RunWorld.Token))
            .Should().Be(HeartbeatJobOutcome.Cancel);
        await world.WaitForStatus(run, RunStatus.Completed, RunStatus.Failed);
        (await world.ReadToolCalls(run)).Single().IsError.Should().BeTrue();
    }

    [Theory]
    [InlineData("""{"action":"handoff","tab":1,"find":"Password","text":"not allowed"}""")]
    [InlineData("""{"action":"handoff","tab":1}""")]
    [InlineData("""{"action":"network"}""")]
    [InlineData("""{"action":"read","tab":1,"question":"wrong action"}""")]
    [InlineData("""{"action":"tabs","botId":"other"}""")]
    [InlineData("""{"action":"tabs","origin":"https://other.example"}""")]
    [InlineData("""{"action":"open","url":"file:///private"}""")]
    [InlineData("""{"action":"evaluate","tab":1}""")]
    [InlineData("""{"action":"type","tab":1,"text":"No target"}""")]
    [InlineData("""{"action":"click","tab":1,"x":20}""")]
    [InlineData("""{"action":"read","tab":1,"tab":2}""")]
    [InlineData("""{"action":"pilot","tab":1}""")]
    [InlineData("""{"action":"pilot","tab":1,"plan":{"window":"other","goal":"Go","steps":[{"intent":"Go","expect":"There"}]}}""")]
    [InlineData("""{"action":"pilot","tab":1,"plan":{"goal":"Go","steps":[{"intent":"Touch","do":"touch","fingers":[]}]}}""")]
    [InlineData("""{"action":"pilot","tab":1,"plan":{"goal":"Go","steps":[{"intent":"Tap","do":"tap","routine":true}]}}""")]
    public void Invalid_commands_cannot_reach_a_browser(string json)
    {
        var parse = () => BrowserCommand.Read(JsonElement.Parse(json));
        parse.Should().Throw<BuiltinToolException>();
    }

    #endregion

    #region Private Methods

    internal static Task<Connector> Browser(RunWorld world, string missing = "none", string name = "Sample browser") =>
        world.Transact(services =>
        {
            var now = DateTimeOffset.UtcNow;
            var browser = new Connector
            {
                AudienceUserId = world.UserId,
                Platform = Connector.BrowserPlatform,
                Name = name,
                PairedAt = now,
                LastSeenAt = missing switch
                {
                    "online" => now.AddMinutes(-5),
                    "enabled" => null,
                    _ => now,
                },
                OnlyChosenBots = missing == "chosen",
            };
            services.GetRequiredService<ConnectorRepository>().Add(browser);
            return Task.FromResult(browser);
        });

    #endregion
}
