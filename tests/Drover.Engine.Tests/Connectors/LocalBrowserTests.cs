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

    #endregion

    #region Jobs

    [Fact]
    public async Task The_calling_bot_and_conversation_come_from_the_run_and_the_picture_is_transient()
    {
        var model = new ScriptedModel(
            [new ToolCallOutput("first", "local_browser", """{"action":"read","tab":42,"find":"Sample"}""")],
            [new ToolCallOutput("second", "local_browser", """{"action":"screenshot","tab":42}""")],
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
            Answer = _ => (JsonElement.Parse("""{"text":"Sample page"}"""), false),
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
    [InlineData("""{"action":"tabs","botId":"other"}""")]
    [InlineData("""{"action":"tabs","origin":"https://other.example"}""")]
    [InlineData("""{"action":"open","url":"file:///private"}""")]
    [InlineData("""{"action":"evaluate","tab":1}""")]
    [InlineData("""{"action":"type","tab":1,"text":"No target"}""")]
    [InlineData("""{"action":"click","tab":1,"x":20}""")]
    [InlineData("""{"action":"read","tab":1,"tab":2}""")]
    public void Invalid_commands_cannot_reach_a_browser(string json)
    {
        var parse = () => BrowserCommand.Read(JsonElement.Parse(json));
        parse.Should().Throw<BuiltinToolException>();
    }

    #endregion

    #region Private Methods

    private static Task<Connector> Browser(RunWorld world, string missing = "none") =>
        world.Transact(services =>
        {
            var now = DateTimeOffset.UtcNow;
            var browser = new Connector
            {
                AudienceUserId = world.UserId,
                Platform = Connector.BrowserPlatform,
                Name = "Sample browser",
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
