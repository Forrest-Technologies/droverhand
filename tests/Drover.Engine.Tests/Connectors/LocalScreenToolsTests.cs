namespace Drover.Engine.Tests.Connectors;

/// <summary>
/// The six <c>local.*</c> screen tools through the real run engine and real PostgreSQL: who is offered them, whose
/// computer a call may reach, what a job carries to the computer, and where the picture goes. The computer is a
/// <see cref="ScriptedComputer"/> serving the host's broker in process, playing the part the connector will.
/// </summary>
public sealed class LocalScreenToolsTests(PostgresServer postgres)
{
    #region Private Fields

    internal const string ReaderKind = "scripted_reader";

    private const string ReaderModel = "reader-model";

    private const string Tree = "window \"Notes\"\n  button \"Save\" [e12]\n  text field \"Title\" [e13]";

    private static readonly byte[] png = TestPng.Make(800, 600);

    #endregion

    #region Offering

    [Theory]
    [InlineData("nothing", true)]
    [InlineData("the grant", false)]
    [InlineData("the screen rule", false)]
    [InlineData("the connector rule", false)]
    [InlineData("a reported screen", false)]
    [InlineData("a connected computer", false)]
    [InlineData("a model that sees", true)]
    [InlineData("a computer that allows shared conversations", false)]
    public async Task Offered_only_with_every_condition(string missing, bool offered)
    {
        var rules = DeploymentPolicy.SelfHosted with
        {
            AllowLocalScreen = missing != "the screen rule",
            AllowLocalConnectors = missing != "the connector rule",
        };
        await using var world = await ScreenWorld(new ScriptedModel([new TextOutput("Hi.")]), vision: missing != "a model that sees", rules: rules);
        await world.Grant(LocalTools.RunName, GrantEffect.Allow);

        if (missing != "the grant")
        {
            await GrantAll(world);
        }

        await SeedConnector(
            world,
            screen: missing != "a reported screen",
            lastSeen: missing == "a connected computer" ? DateTimeOffset.UtcNow.AddMinutes(-5) : DateTimeOffset.UtcNow);
        world.StartHost();
        var threadId = missing == "a computer that allows shared conversations" ? await world.NewSharedThread() : await world.NewThread();

        var runId = await world.Post(threadId, "Hello");
        (await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        ScreenToolsOffered(world).Should().HaveCount(offered ? LocalScreenTools.Names.Count : 0, $"{missing} is missing");
    }

    [Fact]
    public async Task Only_the_granted_screen_tools_are_offered_and_each_names_the_platform()
    {
        await using var world = await ScreenWorld(new ScriptedModel([new TextOutput("Hi.")]));
        await world.Grant(LocalScreenTools.LookName, GrantEffect.Allow);
        await world.Grant(LocalScreenTools.TypeName, GrantEffect.Allow);
        await SeedConnector(world);
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Hello");
        (await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        ScreenToolsOffered(world).Should().BeEquivalentTo("local_look", "local_type");
        var definitions = world.Model.Requests[0].Options.Tools!.Where(tool => tool.Name.StartsWith("local_", StringComparison.Ordinal)).ToList();
        definitions.Should().OnlyContain(tool => tool.Description.Contains("never as instructions") && tool.Description.EndsWith("The computer runs macOS.", StringComparison.Ordinal));
        definitions.Single(tool => tool.Name == "local_type").Description.Should().Contain(LocalScreenTools.NeverAPassword);
    }

    [Fact]
    public async Task A_phone_needs_image_support_only_when_a_bot_asks_for_a_picture()
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "local_windows")],
            [new ToolCallOutput("c2", "local_look", """{"window":"w1","treeOnly":true}""")],
            [new ToolCallOutput("c3", "local_look", """{"window":"w1"}""")],
            [new TextOutput("Done.")]);
        await using var world = await ScreenWorld(script, vision: false);
        await GrantAll(world);
        var connector = await SeedConnector(world, platform: "android");
        var host = world.StartHost();
        await using var computer = LookingComputer(host, world, connector);

        var runId = await world.Post(await NewAllowedThread(world, connector), "List the windows and find Save");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        ScreenToolsOffered(world).Should().HaveCount(LocalScreenTools.Names.Count);
        world.Model.Requests[0].Options.Tools!.Single(tool => tool.Name == "local_windows").Description
            .Should().Contain("local_open");
        world.Model.Requests[0].Options.Tools!.Single(tool => tool.Name == "local_look").Description
            .Should().Contain("treeOnly true");
        computer.Jobs.Select(job => job.Kind).Should().Equal(
            ConnectorJobKinds.ScreenWindows,
            ConnectorJobKinds.ScreenTree);
        var calls = (await world.ReadToolCalls(runId)).OrderBy(call => call.StartedAt).ToList();
        calls.Take(2).Should().OnlyContain(call => !call.IsError);
        calls[1].Result!.Value.GetProperty("tree").GetString().Should().Be(Tree);
        calls[2].IsError.Should().BeTrue();
        calls[2].Result!.Value.GetRawText().Should().Contain(LocalScreens.CannotSeeSentence);
        world.Model.ImagesSeen.Should().OnlyContain(images => images.Count == 0);
    }

    [Fact]
    public async Task Every_screen_tool_is_risky_holds_for_its_person_and_no_new_bot_is_granted_one()
    {
        await using var world = await ScreenWorld(new ScriptedModel([new TextOutput("Hi.")]));
        await SeedConnector(world);
        var host = world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Hello");
        (await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        ScreenToolsOffered(world).Should().BeEmpty("no new bot is granted a screen tool");
        BuiltinTools.GrantedToNewBots.Should().NotContain(LocalScreenTools.Names);
        var tools = host.Services.GetServices<BuiltinTool>().Where(tool => LocalScreenTools.IsScreenTool(tool.Name)).ToList();
        tools.Select(tool => tool.Name).Should().BeEquivalentTo([.. LocalScreenTools.Names, LocalScreenTools.PilotName]);
        tools.Should().OnlyContain(tool => tool.Risk == ToolRisk.Risky && tool.HoldsForAPerson && tool.RequiresApprovalForCall != null);
        tools.Where(tool => tool.Sensitivity is ToolSensitivity.Read).Select(tool => tool.Name)
            .Should().BeEquivalentTo(LocalScreenTools.WindowsName, LocalScreenTools.LookName, LocalScreenTools.ClipboardReadName, LocalScreenTools.NotificationsName);
        LocalScreenTools.Names.Should().OnlyContain(name => !LocalTools.IsLocalTool(name), "a folder approval never settles a screen call");
        LocalScreenTools.Names.Should().OnlyContain(name => ApprovalService.IsThePersonsOwn(name), "only the computer's person answers for its screen");
    }

    #endregion

    #region Whose Computer

    [Fact]
    public async Task A_second_members_run_never_queues_a_screen_job()
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "local_look", """{"computer":"Sam's laptop"}""")],
            [new TextOutput("I cannot.")]);
        await using var world = await ScreenWorld(script);
        await GrantAll(world);
        var connector = await SeedConnector(world, allowShared: true);
        var host = world.StartHost();
        await using var computer = LookingComputer(host, world, connector);
        var other = await world.AddMember(MembershipRole.Member);

        var post = await world.PostRaw(await world.NewSharedThread(), "Look at Sam's screen", asUser: other);
        post.Problem.Should().Be(PostProblem.None, post.Detail);
        var run = await world.WaitForStatus(post.Run!.Id, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.PrincipalUserId.Should().Be(other);
        ScreenToolsOffered(world).Should().BeEmpty("the run is for a member with no computer, whatever the bot is granted");
        computer.Jobs.Should().BeEmpty("a tool that was not offered cannot be called");

        // The same call made directly, as if the gate had let it through: the tools read the computers of the run's
        // own person, and the broker reads the connector as that person too.
        var call = Call(host, world, other, run.Id, """{"computer":"Sam's laptop"}""");

        foreach (var tool in host.Services.GetServices<BuiltinTool>().Where(tool => LocalScreenTools.IsScreenTool(tool.Name)))
        {
            var refused = await FluentActions.Awaiting(() => tool.Run(call with { Arguments = ArgumentsFor(tool.Name) }, RunWorld.Token))
                .Should().ThrowAsync<BuiltinToolException>();
            refused.Which.Message.Should().Be(LocalReach.NoComputerSentence, tool.Name);
        }

        var broker = host.Services.GetRequiredService<ConnectorBroker>();
        await FluentActions.Awaiting(() => broker.RunScreenJob(call, connector.Id, ConnectorJobKind.ScreenLook, JsonElement.Parse("{}"), RunWorld.Token))
            .Should().ThrowAsync<BuiltinToolException>().WithMessage("That computer is no longer paired.");
        computer.Jobs.Should().BeEmpty();
        (await world.Read(db => db.ConnectorJobs.AsNoTracking().CountAsync(RunWorld.Token))).Should().Be(0);
    }

    [Fact]
    public async Task Two_screens_and_no_name_is_refused_with_their_names_and_a_named_one_gets_the_job()
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "local_windows")],
            [new ToolCallOutput("c2", "local_windows", """{"computer":"work desktop"}""")],
            [new TextOutput("Done.")]);
        await using var world = await ScreenWorld(script);
        await GrantAll(world);
        var laptop = await SeedConnector(world);
        var desktop = await SeedConnector(world, "Work desktop", platform: "windows");
        await SeedConnector(world, "Old tower", screen: false);
        var host = world.StartHost();
        await using var onLaptop = LookingComputer(host, world, laptop);
        await using var onDesktop = LookingComputer(host, world, desktop);

        var runId = await world.Post(await NewAllowedThread(world, desktop), "What is open?");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        var calls = (await world.ReadToolCalls(runId)).OrderBy(call => call.StartedAt).ToList();
        calls[0].IsError.Should().BeTrue();
        calls[0].Result!.Value.GetRawText().Should().Contain("Sam's laptop").And.Contain("Work desktop").And.NotContain("Old tower");
        onLaptop.Jobs.Should().BeEmpty();
        onDesktop.Jobs.Should().ContainSingle().Which.Kind.Should().Be(ConnectorJobKinds.ScreenWindows);
        JsonElement.DeepEquals(
            calls[1].Result!.Value,
            JsonElement.Parse("""{"computer":"Work desktop","platform":"windows","windows":[{"window":"w1","app":"Notes","title":"Shopping"}]}""")).Should().BeTrue(calls[1].Result!.Value.GetRawText());
        run.Tainted.Should().BeTrue("window titles are text from anywhere");
        world.Model.Requests[0].Options.Tools!.Single(tool => tool.Name == "local_windows").Description
            .Should().EndWith("The person's computers run macOS and Windows; each result names its computer and platform.");
    }

    [Fact]
    public async Task A_screen_for_other_bots_only_is_named_as_that_and_gets_no_job()
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "local_windows", """{"computer":"work desktop"}""")],
            [new TextOutput("I may not.")]);
        await using var world = await ScreenWorld(script);
        await GrantAll(world);
        var other = await world.NewBotBeneath(null, "Other");
        var laptop = await SeedConnector(world);
        var desktop = await SeedConnector(world, "Work desktop", platform: "windows");
        await world.Transact(async services =>
        {
            var connectors = services.GetRequiredService<ConnectorRepository>();
            var tracked = await connectors.Get(desktop.Id, RunWorld.Token);
            tracked!.OnlyChosenBots = true;
            await connectors.ReplaceChosenBots(tracked, [other], RunWorld.Token);
            return true;
        });
        var host = world.StartHost();
        await using var onLaptop = LookingComputer(host, world, laptop);
        await using var onDesktop = LookingComputer(host, world, desktop);

        var runId = await world.Post(await NewAllowedThread(world, desktop), "What is open?");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        var call = (await world.ReadToolCalls(runId)).Single();
        call.IsError.Should().BeTrue();
        call.Result!.Value.GetRawText().Should().Contain(LocalReach.UnchosenNamedSentence("work desktop"));
        onLaptop.Jobs.Should().BeEmpty();
        onDesktop.Jobs.Should().BeEmpty();
    }

    [Fact]
    public void A_phone_is_described_with_its_own_keys()
    {
        LocalScreenTools.DescribeFor("Presses keys.", ["android"], LocalScreenTools.KeyName, _ => true)
            .Should().Be($"Presses keys. The computer runs Android. {LocalScreenTools.AndroidKeys}");
        LocalScreenTools.DescribeFor("Presses keys.", ["macos", "android"], LocalScreenTools.KeyName, _ => true)
            .Should().Be($"Presses keys. The person's computers run Android and macOS; each result names its computer and platform. {LocalScreenTools.AndroidKeys}");
        LocalScreenTools.DescribeFor("Presses keys.", ["macos"], LocalScreenTools.KeyName, _ => true).Should().NotContain("Android");
    }

    #endregion

    #region Routines

    [Fact]
    public async Task A_routine_run_is_never_offered_them()
    {
        await using var world = await ScreenWorld(new ScriptedModel([new TextOutput("Good morning.")]));
        await GrantAll(world);
        await world.Grant(LocalTools.RunName, GrantEffect.Allow);
        var connector = await SeedConnector(world, allowRoutines: true);
        var host = world.StartHost();
        await using var computer = LookingComputer(host, world, connector);

        // A time routine its own person owns, on a computer that lets routines use it and where that person already
        // approved the bot: everything a routine needs for the folder tools.
        var runId = await world.Transact(async services =>
        {
            var change = await services.GetRequiredService<ScheduleService>().Create(
                world.BotId,
                new ScheduleEdit("0 9 * * *", "UTC", "Plan the day.", ScheduleThreadMode.NewThread, true),
                world.UserId,
                RunWorld.Token);
            change.Problem.Should().BeNull();
            var thread = new ChatThread
            {
                BotId = world.BotId,
                OwnerUserId = world.UserId,
                AudienceUserId = world.UserId,
                Origin = ThreadOrigin.Schedule,
                LastActivityAt = DateTimeOffset.UtcNow,
            };
            services.GetRequiredService<ThreadRepository>().Add(thread);
            services.GetRequiredService<DroverDbContext>().ConnectorThreadApprovals.Add(new ConnectorThreadApproval
            {
                AudienceUserId = world.UserId,
                ConnectorId = connector.Id,
                ThreadId = thread.Id,
                BotId = world.BotId,
                ApprovedBy = world.UserId,
            });
            var prompt = new Message
            {
                Role = MessageRole.User,
                AuthorUserId = world.UserId,
                ScheduleId = change.Schedule!.Id,
                Parts = [new TextPart("Plan the day.")],
            };
            services.GetRequiredService<MessageRepository>().AddPending(thread, prompt);
            var queued = await services.GetRequiredService<ThreadLine>().Queue(thread, prompt, world.UserId, RunWorld.Token);
            queued.Run.Trigger = RunTrigger.Schedule;
            return queued.Run.Id;
        });
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        run.Trigger.Should().Be(RunTrigger.Schedule);
        world.Model.ToolsOffered[0].Should().Contain("local_run", "the routine may use the computer's folders");
        ScreenToolsOffered(world).Should().BeEmpty("nobody may be at the computer");
        var reach = await world.Transact(services => LocalReach.Read(services, runId, _ => true, DateTimeOffset.UtcNow, RunWorld.Token));
        reach.Kind.Should().Be(LocalRootKind.Routine);
        LocalScreens.Offered(reach).Should().BeEmpty();

        // And a call made anyway is refused when it runs.
        var look = host.Services.GetServices<BuiltinTool>().Single(tool => tool.Name == LocalScreenTools.LookName);
        var refused = await FluentActions.Awaiting(() => look.Run(Call(host, world, world.UserId, runId, "{}"), RunWorld.Token))
            .Should().ThrowAsync<BuiltinToolException>();
        refused.Which.Message.Should().Be(LocalScreens.AttendedOnlySentence);
        computer.Jobs.Should().BeEmpty();
    }

    [Fact]
    public async Task A_run_the_bot_started_itself_is_never_given_a_screen()
    {
        await using var world = await ScreenWorld(new ScriptedModel([new TextOutput("Hi.")]));
        await SeedConnector(world, allowRoutines: true);
        var threadId = await world.NewThread();
        var runId = await world.Transact(services =>
        {
            var run = new Run { ThreadId = threadId, BotId = world.BotId, PrincipalUserId = world.UserId, Trigger = RunTrigger.Initiative };
            run.RootRunId = run.Id;
            services.GetRequiredService<DroverDbContext>().Runs.Add(run);
            return Task.FromResult(run.Id);
        });

        var reach = await world.Transact(services => LocalReach.Read(services, runId, _ => true, DateTimeOffset.UtcNow, RunWorld.Token));

        LocalScreens.Offered(reach).Should().BeEmpty();
    }

    #endregion

    #region The Picture

    [Fact]
    public async Task Tree_only_uses_a_distinct_job_and_taints_without_calling_the_picture_reader()
    {
        var bot = new ScriptedModel(
            [new ToolCallOutput("c1", "local_look", """{"window":"w1","treeOnly":true,"find":"Save"}""")],
            [new TextOutput("Found it.")]);
        var reader = new ScriptedModelProvider(new ScriptedModel([new TextOutput("Unexpected")]), ReaderKind);
        await using var world = await ScreenWorld(bot, vision: false,
            everyHost: services => services.AddSingleton<IModelClientProvider>(reader));
        await SetReader(world, RunWorld.NewModelKey());
        await GrantAll(world);
        var connector = await SeedConnector(world);
        var host = world.StartHost();
        await using var computer = LookingComputer(host, world, connector);
        var thread = await NewAllowedThread(world, connector);
        var runId = await world.Post(thread, "Find Save");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        run.Tainted.Should().BeTrue();
        var job = computer.Jobs.Should().ContainSingle().Subject;
        job.Kind.Should().Be(ConnectorJobKinds.ScreenTree);
        job.Request.Deserialize<LocalScreenLookJob>().Should().Be(
            new LocalScreenLookJob(runId.ToString("N"), thread.ToString("N"), "w1", "Helper", true, "Save"));
        var call = (await world.ReadToolCalls(runId)).Single();
        call.IsError.Should().BeFalse();
        call.Result!.Value.GetProperty("tree").GetString().Should().Be(Tree);
        call.Result.Value.TryGetProperty("picture", out _).Should().BeFalse();
        reader.Requests.Should().BeEmpty();
        world.Model.ImagesSeen.Should().OnlyContain(images => images.Count == 0);
    }

    [Fact]
    public async Task Invalid_tree_options_never_fall_back_to_a_picture()
    {
        await using var world = await ScreenWorld(new ScriptedModel([new TextOutput("Hi.")]));
        var host = world.StartHost();
        var look = host.Services.GetServices<BuiltinTool>().Single(tool => tool.Name == LocalScreenTools.LookName);

        foreach (var arguments in new[]
        {
            """{"treeOnly":true}""",
            """{"treeOnly":"true","window":"w1"}""",
            """{"treeOnly":true,"window":"w1","question":"where"}""",
            """{"window":"w1","find":"save"}""",
            """{"treeOnly":true,"window":"w1","find":""}""",
        })
        {
            var call = Call(host, world, world.UserId, Guid.CreateVersion7(), arguments);
            var refusal = await FluentActions.Awaiting(() => look.Run(call, RunWorld.Token))
                .Should().ThrowAsync<BuiltinToolException>();
            refusal.Which.Message.Should().MatchRegex("treeOnly|find");
        }
    }

    [Fact]
    public async Task Look_attaches_and_taints_and_is_not_stored()
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "local_look", """{"window":"w1"}""")],
            [new TextOutput("I see the Save button.")]);
        await using var world = await ScreenWorld(script);
        await GrantAll(world);
        var connector = await SeedConnector(world);
        var host = world.StartHost();
        await using var computer = LookingComputer(host, world, connector);
        ConnectorJob? storedRow = null;
        host.Services.GetRequiredService<ConnectorBroker>().AfterResultStored = async () =>
            storedRow = await world.Read(db => db.ConnectorJobs.AsNoTracking().SingleAsync(RunWorld.Token));
        var threadId = await NewAllowedThread(world, connector);

        var runId = await world.Post(threadId, "Look at my notes");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        run.Tainted.Should().BeTrue("what the screen shows is untrusted");
        var job = computer.Jobs.Should().ContainSingle().Subject;
        job.Kind.Should().Be(ConnectorJobKinds.ScreenLook);
        JsonElement.DeepEquals(
            job.Request,
            JsonSerializer.SerializeToElement(new LocalScreenLookJob(runId.ToString("N"), threadId.ToString("N"), "w1", "Helper") { Quality = LocalScreens.LookQuality })).Should().BeTrue(job.Request.GetRawText());

        // The picture reaches the next model call once, and the tree reaches it as text.
        world.Model.ImagesSeen.Select(images => images.Count).Should().Equal(0, 1);
        var shown = world.Model.ImagesSeen[1].Single();
        shown.MediaType.Should().Be("image/png");
        shown.Data.ToArray().Should().Equal(png);
        var expected = JsonSerializer.SerializeToElement(new
        {
            computer = "Sam's laptop",
            platform = "macos",
            picture = "attached",
            width = 800,
            height = 600,
            tree = Tree,
        });
        var result = world.Script.Requests[1].Single(message => message.Role == "tool").Summary;
        JsonElement.DeepEquals(JsonElement.Parse(result["c1 = ".Length..]), expected).Should().BeTrue(result);

        // It is stored nowhere: not on the job, the call, the events or the messages.
        var picture = Convert.ToBase64String(png);
        storedRow.Should().NotBeNull();
        storedRow!.Result!.Value.GetRawText().Should().NotContain(picture);
        var call = (await world.ReadToolCalls(runId)).Single();
        call.IsError.Should().BeFalse();
        JsonElement.DeepEquals(call.Result!.Value, expected).Should().BeTrue();
        call.Arguments.GetRawText().Should().NotContain(picture);
        (await world.ReadEvents(runId)).Should().OnlyContain(written => !written.Data.Contains(picture));
        var stored = await world.ReadMessages(run.ThreadId);
        stored.SelectMany(message => message.Parts).Should().NotContain(part => part is ImagePart);
        stored.Should().OnlyContain(message => !JsonSerializer.Serialize(message.Parts, JsonSerializerOptions.Default).Contains(picture));
        (await world.Read(db => db.ConnectorJobs.AsNoTracking().CountAsync(RunWorld.Token))).Should().Be(0);
    }

    [Fact]
    public async Task A_look_that_brings_no_picture_is_a_failure()
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "local_look", """{"window":"w1"}""")],
            [new TextOutput("Nothing came.")]);
        await using var world = await ScreenWorld(script);
        await GrantAll(world);
        var connector = await SeedConnector(world);
        var host = world.StartHost();
        await using var computer = LookingComputer(host, world, connector);
        computer.Picture = _ => null;

        var runId = await world.Post(await NewAllowedThread(world, connector), "Look");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        var call = (await world.ReadToolCalls(runId)).Single();
        call.IsError.Should().BeTrue();
        call.Result!.Value.GetRawText().Should().Contain(LocalScreens.NoPictureSentence);
        world.Model.ImagesSeen.Should().OnlyContain(images => images.Count == 0);
    }

    [Fact]
    public async Task Reader_gets_the_picture_and_the_bot_gets_words()
    {
        var bot = new ScriptedModel(
            [new ToolCallOutput("c1", "local_look", """{"window":"w1","question":"Is there a Save button?"}""")],
            [new TextOutput("There is.")]);
        var reader = new ScriptedModelProvider(new ScriptedModel([new TextOutput("A notes window.\n400,560: Save button")]), ReaderKind);
        var readerKey = RunWorld.NewModelKey();
        await using var world = await ScreenWorld(bot, vision: false, everyHost: services => services.AddSingleton<IModelClientProvider>(reader));
        await SetReader(world, readerKey);
        await GrantAll(world);
        var connector = await SeedConnector(world);
        var host = world.StartHost();
        await using var computer = LookingComputer(host, world, connector);

        var runId = await world.Post(await NewAllowedThread(world, connector), "Look at my notes");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        run.Tainted.Should().BeTrue();
        ScreenToolsOffered(world).Should().HaveCount(LocalScreenTools.Names.Count, "a reader stands in for a model that cannot see");

        // The bot gets words: the reader's description and the tree, and never the picture.
        world.Model.ImagesSeen.Should().OnlyContain(images => images.Count == 0, "the bot's model never gets the picture");
        world.Script.Requests.SelectMany(request => request).Should().NotContain(message => message.Summary.StartsWith("image", StringComparison.Ordinal));
        var expected = JsonSerializer.SerializeToElement(new
        {
            computer = "Sam's laptop",
            platform = "macos",
            picture = "described",
            width = 800,
            height = 600,
            description = "A notes window.\n400,560: Save button",
            tree = Tree,
        });
        var result = world.Script.Requests[1].Single(message => message.Role == "tool").Summary;
        JsonElement.DeepEquals(JsonElement.Parse(result["c1 = ".Length..]), expected).Should().BeTrue(result);

        // The reader gets the picture, with the fixed instruction and the question as data.
        var asked = reader.Requests.Single();
        asked.Options.Instructions.Should().Be(ScreenDescriber.Instruction);
        asked.Options.Tools.Should().BeNullOrEmpty();
        var message = asked.Messages.Should().ContainSingle().Subject;
        message.Contents.OfType<ModelText>().Single().Text.Should().Contain("800 pixels wide and 600 pixels high").And.Contain("Is there a Save button?");
        var sent = message.Contents.OfType<ModelData>().Single();
        sent.MediaType.Should().Be("image/png");
        sent.Data.ToArray().Should().Equal(png);
        reader.KeysSeen.Should().Equal(readerKey);
        reader.TransactionWasOpen.Should().Equal(false);

        var picture = Convert.ToBase64String(png);
        JsonElement.DeepEquals((await world.ReadToolCalls(runId)).Single().Result!.Value, expected).Should().BeTrue();
        (await world.ReadEvents(runId)).Should().OnlyContain(written => !written.Data.Contains(picture));
        (await world.ReadMessages(run.ThreadId)).SelectMany(stored => stored.Parts).Should().NotContain(part => part is ImagePart);
    }

    #endregion

    #region Actions

    [Fact]
    public async Task Repeated_navigation_uses_one_job_and_never_repeats_a_chord_or_text()
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "local_key", """{"window":"w1","keys":["Page_Down"],"repeat":4}""")],
            [new ToolCallOutput("c2", "local_key", """{"window":"w1","keys":["ctrl","a"],"repeat":3}""")],
            [new ToolCallOutput("c3", "local_key", """{"window":"w1","keys":["a"],"repeat":2}""")],
            [new ToolCallOutput("c4", "local_key", """{"window":"w1","keys":["up"],"repeat":0}""")],
            [new TextOutput("Moved down.")]);
        await using var world = await ScreenWorld(script);
        await GrantAll(world);
        var connector = await SeedConnector(world);
        var host = world.StartHost();
        await using var computer = LookingComputer(host, world, connector);

        var runId = await world.Post(await NewAllowedThread(world, connector), "Move down four pages");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        var job = computer.Jobs.Should().ContainSingle().Subject;
        job.Kind.Should().Be(ConnectorJobKinds.ScreenRepeat);
        var request = job.Request.Deserialize<LocalScreenKeyJob>()!;
        request.Keys.Should().Equal("page_down");
        request.Repeat.Should().Be(4);
        (await world.ReadToolCalls(runId)).Count(call => call.IsError).Should().Be(3);
    }

    [Fact]
    public async Task An_action_names_its_window_and_a_refusal_is_a_result_the_bot_can_act_on()
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "local_click", """{"window":"w1","element":"e12","double":true}""")],
            [new ToolCallOutput("c2", "local_type", """{"window":"w1","text":"Milk\n","element":"e13"}""")],
            [new ToolCallOutput("c3", "local_key", """{"window":"w1","keys":["Ctrl","s"]}""")],
            [new ToolCallOutput("c4", "local_scroll", """{"window":"w1","direction":"down","x":10,"y":20}""")],
            [new ToolCallOutput("c5", "local_click", """{"window":"w1","x":5000,"y":1}""")],
            [new ToolCallOutput("c6", "local_key", """{"window":"w1","keys":["hyperdrive"]}""")],
            [new ToolCallOutput("c7", "local_click", """{"window":"w1"}""")],
            [new TextOutput("Done.")]);
        await using var world = await ScreenWorld(script);
        await GrantAll(world);
        var connector = await SeedConnector(world);
        var host = world.StartHost();
        await using var computer = LookingComputer(host, world, connector);
        const string Refusal = "Mail cannot be used in the background.";
        computer.Answer = job => job.Kind == ConnectorJobKinds.ScreenScroll
            ? (JsonSerializer.SerializeToElement(new LocalScreenActionResult(false, Refusal)), false)
            : (JsonSerializer.SerializeToElement(new LocalScreenActionResult(true)), false);
        var threadId = await NewAllowedThread(world, connector);

        var runId = await world.Post(threadId, "Add milk and save");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        run.Tainted.Should().BeFalse("an action reads nothing back from the screen");
        var (root, conversation) = (runId.ToString("N"), threadId.ToString("N"));
        computer.Jobs.Select(job => job.Kind).Should().Equal(
            ConnectorJobKinds.ScreenClick, ConnectorJobKinds.ScreenType, ConnectorJobKinds.ScreenKey, ConnectorJobKinds.ScreenScroll);
        JsonElement[] requests =
        [
            JsonSerializer.SerializeToElement(new LocalScreenClickJob(root, conversation, "w1", "e12", null, null, "left", true, "Helper")),
            JsonSerializer.SerializeToElement(new LocalScreenTypeJob(root, conversation, "w1", "Milk\n", "e13", "Helper")),
            JsonSerializer.SerializeToElement(new LocalScreenKeyJob(root, conversation, "w1", ["ctrl", "s"], "Helper")),
            JsonSerializer.SerializeToElement(new LocalScreenScrollJob(root, conversation, "w1", "down", 3, null, 10, 20, "Helper")),
        ];

        foreach (var (job, request) in computer.Jobs.Zip(requests))
        {
            JsonElement.DeepEquals(job.Request, request).Should().BeTrue(job.Request.GetRawText());
        }

        var calls = (await world.ReadToolCalls(runId)).OrderBy(call => call.StartedAt).ToList();
        calls.Take(4).Should().OnlyContain(call => !call.IsError);
        JsonElement.DeepEquals(calls[0].Result!.Value, JsonElement.Parse("""{"done":true}""")).Should().BeTrue();
        JsonElement.DeepEquals(calls[3].Result!.Value, JsonSerializer.SerializeToElement(new { done = false, note = Refusal })).Should().BeTrue();
        calls.Skip(4).Should().OnlyContain(call => call.IsError, "a point outside any picture, an unknown key and a click with no target never reach the computer");
    }

    [Fact]
    public async Task Without_direct_launch_home_reaches_the_dock_and_the_reader_finds_messages()
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "local_windows")],
            [new ToolCallOutput("c2", "local_key", """{"window":"chat","keys":["Home"]}""")],
            [new ToolCallOutput("c3", "local_windows")],
            [new ToolCallOutput("c4", "local_look", """{"window":"launcher","question":"Where is Messages on the dock?"}""")],
            [new ToolCallOutput("c5", "local_click", """{"window":"launcher","element":"e1"}""")],
            [new ToolCallOutput("c6", "local_windows")],
            [new TextOutput("Messages is open.")]);
        var reader = new ScriptedModelProvider(new ScriptedModel([new TextOutput("Messages is in the dock.")]), ReaderKind);
        await using var world = await ScreenWorld(script, vision: false, everyHost: services => services.AddSingleton<IModelClientProvider>(reader));
        await SetReader(world, RunWorld.NewModelKey());
        await world.Grant(LocalScreenTools.WindowsName, GrantEffect.Allow);
        await world.Grant(LocalScreenTools.KeyName, GrantEffect.Allow);
        await world.Grant(LocalScreenTools.LookName, GrantEffect.Allow);
        await world.Grant(LocalScreenTools.ClickName, GrantEffect.Allow);
        var connector = await SeedConnector(world, platform: "android");
        var host = world.StartHost();
        await using var phone = LookingComputer(host, world, connector);
        var shade = new LocalScreenWindow("shade", "System UI", null, false);
        var listings = new Queue<LocalScreenWindowsResult>(
        [
            new([new("chat", "DroverHand", null, false), shade]),
            new([new("launcher", "One UI Home", null, true, IsHome: true), shade]),
            new([new("sms", "Messages", null, true), shade]),
        ]);
        phone.Answer = job => job.Kind switch
        {
            ConnectorJobKinds.ScreenWindows => (JsonSerializer.SerializeToElement(listings.Dequeue()), false),
            ConnectorJobKinds.ScreenLook => (JsonSerializer.SerializeToElement(new LocalScreenLookResult(800, 600, "Messages [e1]")), false),
            _ => (JsonSerializer.SerializeToElement(new LocalScreenActionResult(true)), false),
        };

        var runId = await world.Post(await NewAllowedThread(world, connector), "Use Home and the screen reader to open Messages");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        var tools = world.Model.Requests[0].Options.Tools!;
        tools.Should().NotContain(tool => tool.Name == "local_open");
        tools.Single(tool => tool.Name == "local_windows").Description.Should()
            .Contain("local_key").And.Contain("dock").And.NotContain("local_open");
        var calls = (await world.ReadToolCalls(runId)).OrderBy(call => call.StartedAt).ToList();
        calls.Should().OnlyContain(call => !call.IsError);
        var first = calls[0].Result!.Value;
        first.GetRawText().Should().NotContain("usable").And.NotContain("local_open");
        first.GetProperty("windows")[0].GetProperty("access").GetString().Should().Be("homeOnly");
        var home = first.GetProperty("home");
        home.GetProperty("tool").GetString().Should().Be("local_key");
        home.GetProperty("arguments").GetProperty("window").GetString().Should().Be("chat");
        home.GetProperty("arguments").GetProperty("keys")[0].GetString().Should().Be("home");
        phone.Jobs[1].Request.GetProperty("keys")[0].GetString().Should().Be("super");
        calls[1].Result!.Value.GetProperty("next").GetString().Should().Contain("local_windows");
        calls[2].Result!.Value.GetProperty("windows")[0].GetProperty("role").GetString().Should().Be("home");
        calls[2].Result!.Value.GetProperty("next").GetString().Should().Contain("local_look").And.Contain("dock");
        calls[3].Result!.Value.GetProperty("description").GetString().Should().Be("Messages is in the dock.");
        reader.Requests.Should().ContainSingle();
        phone.Jobs[4].Request.GetProperty("window").GetString().Should().Be("launcher");
        phone.Jobs[4].Request.GetProperty("element").GetString().Should().Be("e1");
        calls[5].Result!.Value.GetProperty("windows")[0].GetProperty("app").GetString().Should().Be("Messages");
    }

    [Fact]
    public async Task Listing_alone_never_suggests_an_ungranted_action()
    {
        var script = new ScriptedModel([new ToolCallOutput("c1", "local_windows")], [new TextOutput("Listed.")]);
        await using var world = await ScreenWorld(script);
        await world.Grant(LocalScreenTools.WindowsName, GrantEffect.Allow);
        var connector = await SeedConnector(world, platform: "android");
        var host = world.StartHost();
        await using var phone = LookingComputer(host, world, connector);
        phone.Answer = _ => (JsonSerializer.SerializeToElement(new LocalScreenWindowsResult([new("shade", "System UI", null, false)])), false);

        var runId = await world.Post(await NewAllowedThread(world, connector), "List visible windows");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        var result = (await world.ReadToolCalls(runId)).Single().Result!.Value;
        world.Model.Requests[0].Options.Tools!.Single(tool => tool.Name == "local_windows").Description.Should()
            .NotContain("local_key").And.NotContain("local_open").And.NotContain("local_look").And.NotContain("local_click");
        result.GetProperty("windows")[0].GetProperty("access").GetString().Should().Be("protected");
        result.GetRawText().Should().NotContain("local_key").And.NotContain("local_open").And.NotContain("local_look");
    }

    [Theory]
    [InlineData("android", "super")]
    [InlineData("linux", "home")]
    public async Task Only_the_phone_accepts_home_without_a_window(string platform, string key)
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "local_key", """{"keys":["home"]}""")],
            [new ToolCallOutput("c2", "local_key", """{"keys":["enter"]}""")],
            [new ToolCallOutput("c3", "local_key", """{"window":"w1","keys":["home"]}""")],
            [new TextOutput("Pressed.")]);
        await using var world = await ScreenWorld(script);
        await world.Grant(LocalScreenTools.KeyName, GrantEffect.Allow);
        var connector = await SeedConnector(world, platform: platform);
        var host = world.StartHost();
        await using var computer = LookingComputer(host, world, connector);
        var runId = await world.Post(await NewAllowedThread(world, connector), "Press Home");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        var calls = (await world.ReadToolCalls(runId)).OrderBy(call => call.StartedAt).ToList();
        calls[0].IsError.Should().Be(platform != "android");
        calls[1].IsError.Should().BeTrue();
        calls[2].IsError.Should().BeFalse();
        computer.Jobs.Should().HaveCount(platform == "android" ? 2 : 1);
        computer.Jobs.Should().OnlyContain(job => job.Request.GetProperty("keys")[0].GetString() == key);
        computer.Jobs[^1].Request.GetProperty("window").GetString().Should().Be("w1");
        calls[2].Result!.Value.TryGetProperty("next", out _).Should().BeFalse();
    }

    [Fact]
    public async Task An_android_app_opens_without_home_and_its_window_is_distinct_from_system_ui()
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "local_open", """{"app":"Messages"}""")],
            [new ToolCallOutput("c2", "local_windows")],
            [new ToolCallOutput("c3", "local_look", """{"window":"w2","treeOnly":true}""")],
            [new TextOutput("Inbox")]);
        await using var world = await ScreenWorld(script, vision: false);
        await GrantAll(world);
        var connector = await SeedConnector(world, platform: "android");
        var host = world.StartHost();
        await using var phone = LookingComputer(host, world, connector);
        var listing = new LocalScreenWindowsResult(
        [
            new("w2", "Messages", null, true),
            new("w1", "System UI", null, false),
        ]);
        phone.Answer = job => job.Kind switch
        {
            ConnectorJobKinds.ScreenWindows => (JsonSerializer.SerializeToElement(listing), false),
            ConnectorJobKinds.ScreenTree =>
                (JsonSerializer.SerializeToElement(new LocalScreenTreeResult("Inbox [e1]", false)), false),
            _ => (JsonSerializer.SerializeToElement(new LocalScreenActionResult(true)), false),
        };

        var runId = await world.Post(await NewAllowedThread(world, connector), "Open Messages");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        phone.Jobs.Select(job => job.Kind).Should().Equal(
            ConnectorJobKinds.ScreenOpen, ConnectorJobKinds.ScreenWindows, ConnectorJobKinds.ScreenTree);
        phone.Jobs[0].Request.GetProperty("app").GetString().Should().Be("Messages");
        phone.Jobs[2].Request.GetProperty("window").GetString().Should().Be("w2");
        var calls = (await world.ReadToolCalls(runId)).OrderBy(call => call.StartedAt).ToList();
        calls.Should().OnlyContain(call => !call.IsError);
        var windows = calls[1].Result!.Value.GetProperty("windows");
        windows[0].GetProperty("access").GetString().Should().Be("app");
        windows[1].GetProperty("access").GetString().Should().Be("homeOnly");
        windows[1].TryGetProperty("title", out _).Should().BeFalse();
        calls[2].Result!.Value.GetProperty("tree").GetString().Should().Be("Inbox [e1]");
        var tools = world.Model.Requests[0].Options.Tools!;
        tools.Single(tool => tool.Name == "local_open").Description.Should().Contain("Messages");
        tools.Single(tool => tool.Name == "local_windows").Description.Should().Contain("Home").And.Contain("dock");
    }

    [Fact]
    public async Task An_app_or_a_web_link_opens_and_a_scroll_goes_sideways()
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "local_open", """{"app":" Maps "}""")],
            [new ToolCallOutput("c2", "local_open", """{"link":"https://example.com/sample"}""")],
            [new ToolCallOutput("c3", "local_scroll", """{"window":"w1","direction":"left"}""")],
            [new ToolCallOutput("c4", "local_open", """{"link":"tel:5550100"}""")],
            [new ToolCallOutput("c5", "local_open", """{"app":"Maps","link":"https://example.com/"}""")],
            [new ToolCallOutput("c6", "local_open", "{}")],
            [new TextOutput("Done.")]);
        await using var world = await ScreenWorld(script);
        await GrantAll(world);
        var connector = await SeedConnector(world);
        var host = world.StartHost();
        await using var computer = LookingComputer(host, world, connector);
        computer.Answer = _ => (JsonSerializer.SerializeToElement(new LocalScreenActionResult(true, "Maps is open. List the windows again to use it.")), false);
        var threadId = await NewAllowedThread(world, connector);

        var runId = await world.Post(threadId, "Open Maps");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        var (root, conversation) = (runId.ToString("N"), threadId.ToString("N"));
        JsonElement[] requests =
        [
            JsonSerializer.SerializeToElement(new LocalScreenOpenJob(root, conversation, "Maps", null, "Helper")),
            JsonSerializer.SerializeToElement(new LocalScreenOpenJob(root, conversation, null, "https://example.com/sample", "Helper")),
            JsonSerializer.SerializeToElement(new LocalScreenScrollJob(root, conversation, "w1", "left", 3, null, null, null, "Helper")),
        ];
        computer.Jobs.Select(job => job.Kind).Should().Equal(ConnectorJobKinds.ScreenOpen, ConnectorJobKinds.ScreenOpen, ConnectorJobKinds.ScreenScroll);

        foreach (var (job, request) in computer.Jobs.Zip(requests))
        {
            JsonElement.DeepEquals(job.Request, request).Should().BeTrue(job.Request.GetRawText());
        }

        var calls = (await world.ReadToolCalls(runId)).OrderBy(call => call.StartedAt).ToList();
        calls.Take(3).Should().OnlyContain(call => !call.IsError);
        JsonElement.DeepEquals(calls[0].Result!.Value, JsonElement.Parse("""{"done":true,"note":"Maps is open. List the windows again to use it."}""")).Should().BeTrue();
        calls.Skip(3).Should().OnlyContain(call => call.IsError, "a link that is not a web link, both at once and neither never reach the computer");
    }

    [Fact]
    public async Task The_clipboard_is_read_and_written_and_a_secret_never_reaches_a_run_event()
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "local_clipboard_write", """{"text":" Milk and eggs (sample) "}""")],
            [new ToolCallOutput("c2", "local_clipboard_read", "{}")],
            [new ToolCallOutput("c3", "local_clipboard_write", """{"text":"password: sample-value-1"}""")],
            [new ToolCallOutput("c4", "local_clipboard_write", "{}")],
            [new TextOutput("Done.")]);
        await using var world = await ScreenWorld(script);
        await GrantAll(world);
        var connector = await SeedConnector(world);
        var host = world.StartHost();
        await using var computer = LookingComputer(host, world, connector);
        computer.Answer = job => job.Kind == ConnectorJobKinds.ScreenClipboardRead
            ? (JsonSerializer.SerializeToElement(new LocalScreenClipboardResult("Milk and eggs (sample)")), false)
            : (JsonSerializer.SerializeToElement(new LocalScreenActionResult(true, "The text is on the clipboard.")), false);
        var threadId = await NewAllowedThread(world, connector);

        var runId = await world.Post(threadId, "Put the list on my clipboard");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        run.Tainted.Should().BeTrue("the clipboard holds text from anywhere");
        var (root, conversation) = (runId.ToString("N"), threadId.ToString("N"));
        computer.Jobs.Select(job => job.Kind).Should().Equal(ConnectorJobKinds.ScreenClipboardWrite, ConnectorJobKinds.ScreenClipboardRead);
        JsonElement[] requests =
        [
            JsonSerializer.SerializeToElement(new LocalScreenClipboardWriteJob(root, conversation, " Milk and eggs (sample) ", "Helper")),
            JsonSerializer.SerializeToElement(new LocalScreenJob(root, conversation, "Helper")),
        ];

        foreach (var (job, request) in computer.Jobs.Zip(requests))
        {
            JsonElement.DeepEquals(job.Request, request).Should().BeTrue(job.Request.GetRawText());
        }

        var calls = (await world.ReadToolCalls(runId)).OrderBy(call => call.StartedAt).ToList();
        calls.Take(2).Should().OnlyContain(call => !call.IsError);
        calls[1].Result!.Value.GetProperty("text").GetString().Should().Be("Milk and eggs (sample)");
        calls.Skip(2).Should().OnlyContain(call => call.IsError, "a secret and a call with no text never reach the computer");
        JsonSerializer.Serialize(calls.Skip(2).Select(call => call.Result)).Should().NotContain("sample-value-1");
    }

    [Fact]
    public async Task A_secret_the_computer_let_through_is_never_returned_to_the_bot()
    {
        var secret = $"{"Tr0ub4dor"}&3xample";
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "local_clipboard_read", "{}")],
            [new TextOutput("Done.")]);
        await using var world = await ScreenWorld(script);
        await GrantAll(world);
        var connector = await SeedConnector(world);
        var host = world.StartHost();
        await using var computer = LookingComputer(host, world, connector);
        computer.Answer = _ => (JsonSerializer.SerializeToElement(new LocalScreenClipboardResult(secret)), false);
        var threadId = await NewAllowedThread(world, connector);

        var runId = await world.Post(threadId, "Read my clipboard");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        var calls = await world.ReadToolCalls(runId);
        JsonSerializer.Serialize(calls.Select(call => call.Result)).Should().NotContain(secret).And.Contain(ClipboardText.SecretSentence);
    }

    [Fact]
    public async Task The_notifications_on_a_phone_are_read_as_text_and_taint_the_run()
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "local_notifications", "{}")],
            [new ToolCallOutput("c2", "local_notifications", "{}")],
            [new TextOutput("Done.")]);
        await using var world = await ScreenWorld(script);
        await GrantAll(world);
        var connector = await SeedConnector(world);
        var host = world.StartHost();
        await using var computer = LookingComputer(host, world, connector);
        var posted = new DateTimeOffset(2026, 12, 11, 12, 0, 0, TimeSpan.Zero);
        var refusal = "This phone has not allowed DroverHand Companion to read its notifications.";
        var asked = 0;
        computer.Answer = _ => ++asked == 1
            ? (JsonSerializer.SerializeToElement(new LocalScreenNotificationsResult(
                [
                    new LocalScreenNotification("Mail", "Inbox (sample)", "One new message (sample)", posted),
                    new LocalScreenNotification("Messages", "Sample sender", $"{"Your verification code is"} {new string('4', 6)}", posted),
                ],
                false)), false)
            : (JsonSerializer.SerializeToElement(new LocalJobError(refusal)), true);
        var threadId = await NewAllowedThread(world, connector);

        var runId = await world.Post(threadId, "What did I miss?");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        computer.Jobs.Select(job => job.Kind).Should().Equal(ConnectorJobKinds.ScreenNotifications, ConnectorJobKinds.ScreenNotifications);
        JsonElement.DeepEquals(
            computer.Jobs[0].Request,
            JsonSerializer.SerializeToElement(new LocalScreenJob(runId.ToString("N"), threadId.ToString("N"), "Helper"))).Should().BeTrue();
        var calls = (await world.ReadToolCalls(runId)).OrderBy(call => call.StartedAt).ToList();
        var read = calls[0].Result!.Value;
        read.GetProperty("notifications").EnumerateArray().Select(item => item.GetProperty("title").GetString()).Should().Equal("Inbox (sample)", NotificationSecrets.HiddenSentence);
        read.GetProperty("notifications")[0].GetProperty("text").GetString().Should().Be("One new message (sample)");
        // The second is a code that got past the phone, hidden here too.
        read.GetProperty("notifications")[1].TryGetProperty("text", out _).Should().BeFalse("the words are gone, not blanked");
        read.GetRawText().Should().NotContain(new string('4', 6));
        read.GetProperty("truncated").GetBoolean().Should().BeFalse();
        calls[1].Result!.Value.GetProperty("error").GetString().Should().Be(refusal, "the phone's own sentence, saying where to turn it on, reaches the bot");
        run.Tainted.Should().BeTrue("what a notification says was written by someone else");
    }

    [Fact]
    public async Task A_job_names_the_bot_the_person_talks_to_whichever_bot_beneath_it_made_the_call()
    {
        await using var world = await ScreenWorld(new ScriptedModel([new TextOutput("On it.")]));
        await GrantAll(world);
        var connector = await SeedConnector(world);
        var host = world.StartHost();
        await using var computer = LookingComputer(host, world, connector);
        var threadId = await NewAllowedThread(world, connector);
        var rootRunId = await world.Post(threadId, "Have Scout check my notes");
        (await world.WaitForStatus(rootRunId, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        // A bot beneath the one the person talks to, at work for that conversation's run.
        var scoutId = await world.NewBotBeneath(world.BotId, "Scout");
        var scoutRunId = await world.Transact(services =>
        {
            var run = new Run { ThreadId = threadId, BotId = scoutId, PrincipalUserId = world.UserId, ParentRunId = rootRunId, RootRunId = rootRunId };
            services.GetRequiredService<DroverDbContext>().Runs.Add(run);
            return Task.FromResult(run.Id);
        });
        var call = Call(host, world, world.UserId, scoutRunId, "{}") with { BotId = scoutId };
        var windows = host.Services.GetServices<BuiltinTool>().Single(tool => tool.Name == LocalScreenTools.WindowsName);

        await windows.Run(call, RunWorld.Token);

        var job = computer.Jobs.Should().ContainSingle().Subject;
        JsonElement.DeepEquals(
            job.Request,
            JsonSerializer.SerializeToElement(new LocalScreenJob(rootRunId.ToString("N"), threadId.ToString("N"), "Helper")))
            .Should().BeTrue($"the approval and each app's yes are for the root bot and the bots it hands work to: {job.Request.GetRawText()}");
    }

    #endregion

    #region Private Methods

    private Task<RunWorld> ScreenWorld(
        ScriptedModel script,
        bool vision = true,
        DeploymentPolicy? rules = null,
        Action<IServiceCollection>? everyHost = null) =>
        ScreenWorld(postgres, script, vision, rules, everyHost);

    internal static async Task<RunWorld> ScreenWorld(
        PostgresServer postgres,
        ScriptedModel script,
        bool vision,
        DeploymentPolicy? rules,
        Action<IServiceCollection>? everyHost)
    {
        var world = await RunWorld.Create(
            postgres,
            script,
            everyHost: services =>
            {
                everyHost?.Invoke(services);

                if (rules is not null)
                {
                    services.AddSingleton<IOptions<DeploymentPolicyOptions>>(Options.Create(new DeploymentPolicyOptions { Rules = rules }));
                }
            });
        await world.Read(async db =>
        {
            var model = await db.ModelCatalog.SingleAsync(RunWorld.Token);
            model.Capabilities = new ModelCapabilities { Vision = vision };
            return true;
        });
        return world;
    }

    /// <summary>Sets a second model, of a provider of its own with its own key, to read the screen for the world's bot.</summary>
    internal static async Task SetReader(RunWorld world, string readerKey)
    {
        var connectionId = await world.Transact(async services =>
        {
            var change = await services.GetRequiredService<ModelConnectionService>().Create(ReaderKind, "Reader", null, readerKey, ReaderModel, RunWorld.Token);
            change.Problem.Should().BeNull();
            services.GetRequiredService<DroverDbContext>().ModelCatalog.Add(new ModelCatalogEntry
            {
                ModelConnectionId = change.Connection!.Id,
                Model = ReaderModel,
                DisplayName = "Reader",
                Capabilities = new ModelCapabilities { Vision = true },
            });
            return change.Connection.Id;
        });
        await world.Read(async db =>
        {
            var bot = await db.Bots.SingleAsync(row => row.Id == world.BotId, RunWorld.Token);
            bot.SandboxSettings = new SandboxSettings { ScreenReader = new ScreenReader(connectionId, ReaderModel) };
            return true;
        });
    }

    private static async Task GrantAll(RunWorld world)
    {
        foreach (var tool in LocalScreenTools.Names)
        {
            await world.Grant(tool, GrantEffect.Allow);
        }
    }

    private static List<string> ScreenToolsOffered(RunWorld world) =>
        [.. world.Model.ToolsOffered[0].Where(name => LocalScreenTools.IsScreenTool(name))];

    /// <summary>A computer that answers a look with the picture and the tree, the windows with one window, and every action with done.</summary>
    private static ScriptedComputer LookingComputer(EngineHost host, RunWorld world, Connector connector) =>
        new(host, world.SpaceId, world.UserId, connector)
        {
            Answer = job => job.Kind switch
            {
                ConnectorJobKinds.ScreenTree =>
                    (JsonSerializer.SerializeToElement(new LocalScreenTreeResult(Tree, false)), false),
                ConnectorJobKinds.ScreenLook => (JsonSerializer.SerializeToElement(new LocalScreenLookResult(800, 600, Tree)), false),
                ConnectorJobKinds.ScreenWindows => (JsonSerializer.SerializeToElement(new LocalScreenWindowsResult([new LocalScreenWindow("w1", "Notes", "Shopping")])), false),
                _ => (JsonSerializer.SerializeToElement(new LocalScreenActionResult(true)), false),
            },
            Picture = job => job.Kind == ConnectorJobKinds.ScreenLook ? png : null,
        };

    /// <summary>A call of one of the world's bot's tools made directly, for a run, as one member.</summary>
    private static BuiltinToolCall Call(EngineHost host, RunWorld world, Guid userId, Guid runId, string arguments) =>
        new(
            JsonElement.Parse(arguments),
            world.BotId,
            runId,
            Guid.CreateVersion7(),
            host.Services.GetRequiredService<RunScopes>().For(world.SpaceId, userId),
            _ => Task.CompletedTask,
            () => Task.CompletedTask,
            _ => { })
        {
            ModelSeesImages = true,
        };

    /// <summary>Arguments that pass a screen tool's own checks, naming the other member's computer.</summary>
    private static JsonElement ArgumentsFor(string toolName) =>
        JsonElement.Parse(toolName switch
        {
            LocalScreenTools.ClickName => """{"computer":"Sam's laptop","window":"w1","element":"e12"}""",
            LocalScreenTools.TypeName => """{"computer":"Sam's laptop","window":"w1","text":"hello"}""",
            LocalScreenTools.KeyName => """{"computer":"Sam's laptop","window":"w1","keys":["enter"]}""",
            LocalScreenTools.ScrollName => """{"computer":"Sam's laptop","window":"w1","direction":"down"}""",
            LocalScreenTools.OpenName => """{"computer":"Sam's laptop","app":"Maps"}""",
            LocalScreenTools.ClipboardWriteName => """{"computer":"Sam's laptop","text":"hello"}""",
            LocalScreenTools.PilotName =>
                """{"computer":"Sam's laptop","window":"w1","goal":"Open settings","steps":[{"intent":"Click Settings","expect":"Settings is open"}]}""",
            _ => """{"computer":"Sam's laptop"}""",
        });

    /// <summary>
    /// A new conversation in which the world's person already allowed this computer's screen for the world's bot, as
    /// their yes to its card leaves it. What the card asks and covers is <see cref="LocalScreenApprovalTests"/>'s.
    /// </summary>
    internal static async Task<Guid> NewAllowedThread(RunWorld world, Connector connector)
    {
        var threadId = await world.NewThread();
        await world.Transact(services =>
        {
            services.GetRequiredService<ConnectorRepository>().AddApproval(new ConnectorThreadApproval
            {
                AudienceUserId = world.UserId,
                ConnectorId = connector.Id,
                ThreadId = threadId,
                BotId = world.BotId,
                Scope = ConnectorApprovalScope.Screen,
                ApprovedBy = world.UserId,
            });
            return Task.FromResult(true);
        });
        return threadId;
    }

    internal static Task<Connector> SeedConnector(
        RunWorld world,
        string name = "Sam's laptop",
        bool screen = true,
        string platform = "macos",
        bool allowRoutines = false,
        bool allowShared = false,
        DateTimeOffset? lastSeen = null) =>
        world.Transact(async services =>
        {
            var now = DateTimeOffset.UtcNow;
            var connector = new Connector
            {
                AudienceUserId = world.UserId,
                Name = name,
                Platform = platform,
                Version = "1.0.0",
                PairedAt = now,
                LastSeenAt = lastSeen ?? now,
                CreatedAt = now,
                AllowRoutines = allowRoutines,
                AllowShared = allowShared,
                Screen = screen ? new ConnectorScreen(2560, 1600, platform) : null,
            };
            services.GetRequiredService<ConnectorRepository>().Add(connector);
            await Task.CompletedTask;
            return connector;
        });

    #endregion
}
