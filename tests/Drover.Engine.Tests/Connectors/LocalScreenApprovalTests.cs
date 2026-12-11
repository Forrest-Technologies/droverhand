namespace Drover.Engine.Tests.Connectors;

/// <summary>
/// The once-per-conversation approval of a person's screen, through the real run engine and real PostgreSQL: it is
/// asked for on its own, beside the approval of the computer's folders and never covered by it, it is asked once,
/// and only the computer's person answers it. The computer is a <see cref="ScriptedComputer"/> serving the host's
/// broker in process.
/// </summary>
public sealed class LocalScreenApprovalTests(PostgresServer postgres)
{
    #region Private Fields

    private const string Card =
        "Atlas and the bots it hands work to want to use the screen of Sam's laptop for this conversation. They can see the apps on it, use them, and read and write its clipboard. The computer asks you before a bot first acts there.";

    private const string SharedCard =
        "Everyone in this conversation sees what it does and what it tells them about your screen.";

    #endregion

    #region Two Approvals

    [Fact]
    public async Task Folder_approval_does_not_cover_the_screen()
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "local_run", """{"command":"ls"}""")],
            [new ToolCallOutput("c2", "local_windows")],
            [new TextOutput("Done.")]);
        await using var world = await ScreenWorld(script);
        var connector = await SeedConnector(world);
        var host = world.StartHost();
        await using var computer = Computer(host, world, connector);
        var threadId = await world.NewThread();

        var runId = await world.Post(threadId, "List it, then look");
        await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
        var folder = (await world.ReadToolCalls(runId)).Single();
        folder.ToolName.Should().Be("local_run");
        (await world.Decide(folder.Id, approved: true)).Outcome.Should().Be(DecisionOutcome.Recorded);
        var asked = await NextCard(world, runId, after: folder.Id);

        (await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed))
            .Status.Should().Be(RunStatus.Waiting, "the folder approval never settles a screen call");
        computer.Jobs.Select(job => job.Kind).Should().Equal([ConnectorJobKinds.Run], "nothing reaches the screen before its person allows it");
        asked.Details.Should().Equal(new ToolApprovalDetail(ToolApprovalRequested.ConsentDetail, Card));
        (await Approvals(world)).Should().Equal((threadId, world.BotId, connector.Id, ConnectorApprovalScope.Folder));

        (await world.Decide(asked.ToolCallId, approved: true)).Outcome.Should().Be(DecisionOutcome.Recorded);
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        computer.Jobs.Select(job => job.Kind).Should().Equal(ConnectorJobKinds.Run, ConnectorJobKinds.ScreenWindows);
        (await Approvals(world)).Should().BeEquivalentTo(
        [
            (threadId, world.BotId, connector.Id, ConnectorApprovalScope.Folder),
            (threadId, world.BotId, connector.Id, ConnectorApprovalScope.Screen),
        ]);
    }

    [Fact]
    public async Task Screen_approval_does_not_cover_the_folder()
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "local_windows")],
            [new ToolCallOutput("c2", "local_run", """{"command":"ls"}""")],
            [new TextOutput("Done.")]);
        await using var world = await ScreenWorld(script);
        var connector = await SeedConnector(world);
        var host = world.StartHost();
        await using var computer = Computer(host, world, connector);
        var threadId = await world.NewThread();

        var runId = await world.Post(threadId, "Look, then list it");
        await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
        var screen = (await world.ReadToolCalls(runId)).Single();
        screen.ToolName.Should().Be("local_windows");
        (await world.Decide(screen.Id, approved: true)).Outcome.Should().Be(DecisionOutcome.Recorded);
        var asked = await NextCard(world, runId, after: screen.Id);

        (await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed))
            .Status.Should().Be(RunStatus.Waiting, "the screen approval never settles a folder call");
        computer.Jobs.Select(job => job.Kind).Should().Equal([ConnectorJobKinds.ScreenWindows], "no command runs before its person allows the folders");
        asked.Details!.Single(detail => detail.Name == ToolApprovalRequested.ConsentDetail).Text
            .Should().Be(LocalComputers.ConsentSentence("Atlas", "Sam's laptop"));
        (await Approvals(world)).Should().Equal((threadId, world.BotId, connector.Id, ConnectorApprovalScope.Screen));

        // A routine is let into a computer's folders by an earlier approval of its bot there. The screen's is not one.
        (await world.Transact(services => services.GetRequiredService<ConnectorRepository>()
            .HasFolderApprovalForBot(connector.Id, world.BotId, RunWorld.Token))).Should().BeFalse();

        (await world.Decide(asked.ToolCallId, approved: false)).Outcome.Should().Be(DecisionOutcome.Recorded);
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        computer.Jobs.Should().ContainSingle("a refused folder card runs nothing");
        (await Approvals(world)).Should().Equal((threadId, world.BotId, connector.Id, ConnectorApprovalScope.Screen));
    }

    #endregion

    #region Once Per Conversation

    [Fact]
    public async Task Second_call_runs_without_asking()
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "local_windows")],
            [new ToolCallOutput("c2", "local_click", """{"window":"w1","element":"e12"}""")],
            [new TextOutput("Done.")],
            [new ToolCallOutput("c3", "local_windows")],
            [new TextOutput("Done again.")],
            [new ToolCallOutput("c4", "local_windows")],
            [new TextOutput("Asked.")]);
        await using var world = await ScreenWorld(script);
        var connector = await SeedConnector(world);
        var host = world.StartHost();
        await using var computer = Computer(host, world, connector);
        var threadId = await world.NewThread();

        var first = await world.Post(threadId, "What is open? Then press Save.");
        var waiting = await world.WaitForStatus(first, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
        waiting.Status.Should().Be(RunStatus.Waiting, "the first screen call asks, though the grant allows it");
        computer.Jobs.Should().BeEmpty();
        (await world.Decide((await world.ReadToolCalls(first)).Single().Id, approved: true)).Outcome.Should().Be(DecisionOutcome.Recorded);
        var run = await world.WaitForStatus(first, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        computer.Jobs.Select(job => job.Kind).Should().Equal(ConnectorJobKinds.ScreenWindows, ConnectorJobKinds.ScreenClick);
        (await world.ReadEvents(first)).Count(stored => stored.Type == RunEventTypes.ToolApprovalRequested)
            .Should().Be(1, "the second call, of another screen tool, runs on the first one's answer");

        var second = await world.Post(threadId, "And now?");
        var later = await world.WaitForStatus(second, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        later.Status.Should().Be(RunStatus.Completed, "the approval is for this conversation, not for one call or one run");
        computer.Jobs.Should().HaveCount(3);
        (await world.ReadEvents(second)).Should().NotContain(stored => stored.Type == RunEventTypes.ToolApprovalRequested);
        (await Approvals(world)).Should().Equal((threadId, world.BotId, connector.Id, ConnectorApprovalScope.Screen));

        var elsewhere = await world.Post(await world.NewThread(), "And here?");
        (await world.WaitForStatus(elsewhere, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed))
            .Status.Should().Be(RunStatus.Waiting, "another conversation asks again");
        computer.Jobs.Should().HaveCount(3);
    }

    [Fact]
    public async Task A_denied_screen_card_reaches_no_screen_and_the_next_call_asks_again()
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "local_windows")],
            [new TextOutput("Fine.")],
            [new ToolCallOutput("c2", "local_windows")],
            [new TextOutput("Asked.")]);
        await using var world = await ScreenWorld(script);
        var connector = await SeedConnector(world);
        var host = world.StartHost();
        await using var computer = Computer(host, world, connector);
        var threadId = await world.NewThread();

        var first = await world.Post(threadId, "What is open?");
        await world.WaitForStatus(first, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
        await world.Decide((await world.ReadToolCalls(first)).Single().Id, approved: false);
        var run = await world.WaitForStatus(first, RunStatus.Completed, RunStatus.Failed);
        var second = await world.Post(threadId, "Please?");
        var again = await world.WaitForStatus(second, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        again.Status.Should().Be(RunStatus.Waiting);
        computer.Jobs.Should().BeEmpty();
        (await Approvals(world)).Should().BeEmpty();
    }

    [Fact]
    public async Task A_yes_to_a_screen_that_was_turned_off_meanwhile_is_not_kept()
    {
        var script = new ScriptedModel([new ToolCallOutput("c1", "local_windows")], [new TextOutput("It is off.")]);
        await using var world = await ScreenWorld(script);
        var connector = await SeedConnector(world);
        var host = world.StartHost();
        await using var computer = Computer(host, world, connector);

        var runId = await world.Post(await world.NewThread(), "What is open?");
        await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
        await world.Read(async db =>
        {
            (await db.Connectors.SingleAsync(row => row.Id == connector.Id, RunWorld.Token)).Screen = null;
            return true;
        });
        await world.Decide((await world.ReadToolCalls(runId)).Single().Id, approved: true);
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        computer.Jobs.Should().BeEmpty("a computer that offers no screen is sent no screen job");
        (await world.ReadToolCalls(runId)).Single().IsError.Should().BeTrue("the run is no longer offered a screen tool once no computer offers its screen");
        (await Approvals(world)).Should().BeEmpty("turning the screen on again must ask again");
    }

    [Fact]
    public async Task A_grant_that_asks_first_refuses_a_screen_call_instead_of_asking()
    {
        var script = new ScriptedModel([new ToolCallOutput("c1", "local_windows")], [new TextOutput("Fine.")]);
        await using var world = await ScreenWorld(script, GrantEffect.Ask);
        var connector = await SeedConnector(world);
        var host = world.StartHost();
        await using var computer = Computer(host, world, connector);

        var runId = await world.Post(await world.NewThread(), "What is open?");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        computer.Jobs.Should().BeEmpty();
        (await world.ReadEvents(runId)).Should().NotContain(stored => stored.Type == RunEventTypes.ToolApprovalRequested);
    }

    #endregion

    #region Who Answers

    [Fact]
    public async Task An_admins_answer_gets_403()
    {
        var script = new ScriptedModel([new ToolCallOutput("c1", "local_windows")], [new TextOutput("Done.")]);
        await using var world = await ScreenWorld(script);
        var connector = await SeedConnector(world, allowShared: true);
        var host = world.StartHost();
        await using var computer = Computer(host, world, connector);
        var admin = await world.AddMember(MembershipRole.Admin);

        var runId = await world.Post(await world.NewSharedThread(), "What is open?");
        await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
        var held = (await world.ReadToolCalls(runId)).Single();
        var asked = RunWorld.Data<ToolApprovalRequested>(
            (await world.ReadEvents(runId)).Single(stored => stored.Type == RunEventTypes.ToolApprovalRequested));

        // The API answers Forbidden with 403: ConnectorScreenApprovalApiTests reads the status itself.
        var allowed = await world.Decide(held.Id, approved: true, asUser: admin, isSpaceAdmin: true);
        var denied = await world.Decide(held.Id, approved: false, asUser: admin, isSpaceAdmin: true);

        allowed.Outcome.Should().Be(DecisionOutcome.Forbidden);
        denied.Outcome.Should().Be(DecisionOutcome.Forbidden);
        asked.Details!.Single(detail => detail.Name == ToolApprovalRequested.ConsentDetail).Text
            .Should().Be($"{Card} {SharedCard}", "a shared conversation's card says who sees the screen");
        (await world.ReadRun(runId)).Status.Should().Be(RunStatus.Waiting, "the call still waits for its own person");
        computer.Jobs.Should().BeEmpty();
        (await Approvals(world)).Should().BeEmpty();

        (await world.Decide(held.Id, approved: true)).Outcome.Should().Be(DecisionOutcome.Recorded);
        (await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        computer.Jobs.Should().ContainSingle();
    }

    [Fact]
    public async Task An_approval_given_while_private_does_not_cover_the_conversation_once_it_is_shared()
    {
        var script = new ScriptedModel([new ToolCallOutput("c1", "local_windows")], [new TextOutput("Done.")]);
        await using var world = await ScreenWorld(script);
        var connector = await SeedConnector(world, allowShared: true);
        var host = world.StartHost();
        await using var computer = Computer(host, world, connector);
        var threadId = await world.NewSharedThread();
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
                ApprovedShared = false,
            });
            return Task.FromResult(true);
        });

        var runId = await world.Post(threadId, "What is open?");
        var waiting = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        waiting.Status.Should().Be(RunStatus.Waiting, "the person allowed a private conversation, and this one is shared");
        computer.Jobs.Should().BeEmpty();

        await world.Decide((await world.ReadToolCalls(runId)).Single().Id, approved: true);
        (await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        computer.Jobs.Should().ContainSingle();
        (await world.Read(db => db.ConnectorThreadApprovals.AsNoTracking().SingleAsync(RunWorld.Token)))
            .ApprovedShared.Should().BeTrue("the yes to the shared card is kept on the same approval");
    }

    #endregion

    #region Private Methods

    /// <summary>A world whose bot is named Atlas, sees images, and is granted a folder tool and every screen tool.</summary>
    private async Task<RunWorld> ScreenWorld(ScriptedModel script, GrantEffect screenGrant = GrantEffect.Allow)
    {
        var world = await RunWorld.Create(postgres, script);
        await world.Read(async db =>
        {
            (await db.ModelCatalog.SingleAsync(RunWorld.Token)).Capabilities = new ModelCapabilities { Vision = true };
            (await db.Bots.SingleAsync(bot => bot.Id == world.BotId, RunWorld.Token)).Name = "Atlas";
            return true;
        });
        await world.Grant(LocalTools.RunName, GrantEffect.Allow);

        foreach (var tool in LocalScreenTools.Names)
        {
            await world.Grant(tool, screenGrant);
        }

        return world;
    }

    /// <summary>A computer that answers a command, the windows with one window, and every action with done.</summary>
    private static ScriptedComputer Computer(EngineHost host, RunWorld world, Connector connector) =>
        new(host, world.SpaceId, world.UserId, connector)
        {
            Answer = job => job.Kind switch
            {
                ConnectorJobKinds.Run => (JsonSerializer.SerializeToElement(new LocalRunResult(0, false, "macos")), false),
                ConnectorJobKinds.ScreenWindows => (JsonSerializer.SerializeToElement(new LocalScreenWindowsResult([new LocalScreenWindow("w1", "Notes", "Shopping")])), false),
                _ => (JsonSerializer.SerializeToElement(new LocalScreenActionResult(true)), false),
            },
        };

    /// <summary>The card of the next call that waits for a person, after the one already answered.</summary>
    private static async Task<ToolApprovalRequested> NextCard(RunWorld world, Guid runId, Guid after) =>
        RunWorld.Data<ToolApprovalRequested>(await world.WaitForEvent(
            runId,
            stored => stored.Type == RunEventTypes.ToolApprovalRequested && RunWorld.Data<ToolApprovalRequested>(stored).ToolCallId != after));

    private static async Task<List<(Guid ThreadId, Guid BotId, Guid ConnectorId, ConnectorApprovalScope Scope)>> Approvals(RunWorld world) =>
        [
            .. (await world.Read(db => db.ConnectorThreadApprovals.AsNoTracking().ToListAsync(RunWorld.Token)))
                .OrderBy(approval => approval.Scope)
                .Select(approval => (approval.ThreadId, approval.BotId, approval.ConnectorId, approval.Scope)),
        ];

    private static Task<Connector> SeedConnector(RunWorld world, bool allowShared = false) =>
        world.Transact(async services =>
        {
            var now = DateTimeOffset.UtcNow;
            var connector = new Connector
            {
                AudienceUserId = world.UserId,
                Name = "Sam's laptop",
                Platform = "macos",
                Version = "1.0.0",
                PairedAt = now,
                LastSeenAt = now,
                CreatedAt = now,
                AllowShared = allowShared,
                Screen = new ConnectorScreen(2560, 1600, "macos"),
            };
            services.GetRequiredService<ConnectorRepository>().Add(connector);
            await Task.CompletedTask;
            return connector;
        });

    #endregion
}
