namespace Drover.Engine.Tests.Sandboxes;

/// <summary>
/// A bot asks a person to take over its screen, over PostgreSQL and the real run engine, against a provider in memory:
/// the run waits like an approval and holds the screen, a restart keeps the wait, each answer resumes it once with a
/// result the bot reads, no bot that shares the screen acts on it meanwhile, and nothing the person types on the screen
/// reaches a run event, a tool result, the model, or the audit log.
/// </summary>
public sealed class ScreenTakeoverTests(PostgresServer postgres)
{
    #region Private Fields

    private const string Asking = """{"reason":"Sign in to the mail site with your passkey."}""";

    #endregion

    #region The Wait

    [Fact]
    public async Task Asking_for_a_person_puts_the_run_in_waiting_with_the_screen_held_and_the_reason_on_the_call()
    {
        var script = new ScriptedModel([new ToolCallOutput("c1", "computer_handover", Asking)], [new TextOutput("Never said.")]);
        await using var world = await TakeoverWorld(ComputerToolsTests.DesktopProvider(), script);
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Read my mail");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Waiting);
        run.StatusReason.Should().Be(RunReasons.AwaitingTakeover);
        var call = (await world.ReadToolCalls(runId)).Single();
        call.Status.Should().Be(ToolCallStatus.PendingApproval, "the grant allows it, and the call waits for a person all the same");
        call.Arguments.GetProperty("reason").GetString().Should().Be("Sign in to the mail site with your passkey.");
        (await world.ReadEvents(runId)).Should().ContainSingle(stored => stored.Type == RunEventTypes.ToolApprovalRequested);
        script.Requests.Should().HaveCount(1, "nothing goes on until the person answers");
    }

    [Fact]
    public async Task Done_resumes_the_run_once_with_a_result_that_says_so_and_the_screen_is_free_again()
    {
        var script = new ScriptedModel([new ToolCallOutput("c1", "computer_handover", Asking)], [new TextOutput("Signed in.")]);
        await using var world = await TakeoverWorld(ComputerToolsTests.DesktopProvider(), script);
        world.StartHost();
        var runId = await world.Post(await world.NewThread(), "Read my mail");
        await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
        var call = (await world.ReadToolCalls(runId)).Single();

        (await HandBack(world, call.Id, done: true)).Outcome.Should().Be(DecisionOutcome.Recorded);
        // Waiting for a worker (awaiting_approval) or already taken up (no reason): either way the screen is free.
        (await world.ReadRun(runId)).StatusReason.Should().NotBe(RunReasons.AwaitingTakeover, "the screen is free once the answer is stored");
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed);
        script.Requests.Should().HaveCount(2);
        var result = ToolResult(script.Requests[1], "c1");
        result.GetProperty("done").GetBoolean().Should().BeTrue();
        result.GetProperty("note").GetString().Should().Contain("Take a screenshot");
        (await world.ReadToolCalls(runId)).Single().Status.Should().Be(ToolCallStatus.Completed);
        (await HandBack(world, call.Id, done: false)).Outcome.Should().Be(DecisionOutcome.NotWaiting, "an answer is given once");
    }

    [Fact]
    public async Task Could_not_resumes_the_run_with_the_persons_line_as_the_result()
    {
        var script = new ScriptedModel([new ToolCallOutput("c1", "computer_handover", Asking)], [new TextOutput("Understood.")]);
        await using var world = await TakeoverWorld(ComputerToolsTests.DesktopProvider(), script);
        world.StartHost();
        var runId = await world.Post(await world.NewThread(), "Read my mail");
        await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
        var call = (await world.ReadToolCalls(runId)).Single();

        (await HandBack(world, call.Id, done: false, note: "  The site wants a phone I do not have.  ")).Outcome.Should().Be(DecisionOutcome.Recorded);
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed);
        var result = ToolResult(script.Requests[1], "c1");
        result.GetProperty("done").GetBoolean().Should().BeFalse();
        result.GetProperty("note").GetString().Should().Be("The person could not do it.");
        result.GetProperty("said").GetString().Should().Be("The site wants a phone I do not have.");
        (await world.ReadToolCalls(runId)).Single().Status.Should().Be(ToolCallStatus.Denied);
    }

    [Fact]
    public async Task A_restart_while_waiting_keeps_the_wait_and_the_answer_is_not_asked_again()
    {
        var script = new ScriptedModel([new ToolCallOutput("c1", "computer_handover", Asking)], [new TextOutput("Signed in.")]);
        await using var world = await TakeoverWorld(ComputerToolsTests.DesktopProvider(), script);
        var first = world.StartHost();
        var runId = await world.Post(await world.NewThread(), "Read my mail");
        await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
        await first.Kill();

        var kept = await world.ReadRun(runId);
        kept.Status.Should().Be(RunStatus.Waiting);
        kept.StatusReason.Should().Be(RunReasons.AwaitingTakeover);
        var call = (await world.ReadToolCalls(runId)).Single();
        call.Status.Should().Be(ToolCallStatus.PendingApproval);

        (await HandBack(world, call.Id, done: true)).Outcome.Should().Be(DecisionOutcome.Recorded);
        world.StartHost();
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed);
        script.Requests.Should().HaveCount(2, "the run resumes once");
        var events = await world.ReadEvents(runId);
        events.Count(stored => stored.Type == RunEventTypes.ToolApprovalRequested).Should().Be(1, "nobody is asked a second time");
        events.Count(stored => stored.Type == RunEventTypes.ToolApproved).Should().Be(1);
        events.Where(stored => stored.Type == RunEventTypes.ToolCompleted).Select(RunWorld.Data<ToolCompleted>)
            .Should().ContainSingle().Which.Outcome.Should().Be("completed");
    }

    [Fact]
    public async Task A_request_a_rule_blocks_never_holds_the_screen()
    {
        var script = new ScriptedModel([new ToolCallOutput("c1", "computer_handover", Asking)], [new TextOutput("I will not ask.")]);
        await using var world = await TakeoverWorld(ComputerToolsTests.DesktopProvider(), script);
        await world.Read(db =>
        {
            db.BotRules.Add(new BotRule
            {
                BotId = world.BotId,
                Name = "No handing over",
                Enabled = true,
                Checkpoint = RuleCheckpoint.BeforeTool,
                Effect = RuleEffect.Block,
                Conditions = [new RuleCondition { Kind = RuleConditionKind.ToolIs, Tools = [ComputerTools.HandoverName] }],
            });
            return Task.FromResult(true);
        });
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Read my mail");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.StatusReason.Should().NotBe(RunReasons.AwaitingTakeover, "a call the rules refuse asks nobody to take over");
    }

    #endregion

    #region The Hold

    [Fact]
    public async Task While_a_person_has_the_screen_another_members_run_of_the_bot_is_refused_and_after_it_is_handed_back_it_is_not()
    {
        var provider = ComputerToolsTests.DesktopProvider();
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "computer_handover", Asking)],
            [new ToolCallOutput("c2", "computer_click", """{"x":10,"y":20}""")],
            [new TextOutput("I waited.")],
            [new TextOutput("Signed in.")],
            [new ToolCallOutput("c3", "computer_click", """{"x":10,"y":20}""")],
            [new TextOutput("Clicked.")]);
        await using var world = await TakeoverWorld(provider, script);
        var member = await world.AddMember(MembershipRole.Member);
        world.StartHost();
        var asking = await world.Post(await world.NewThread(), "Read my mail");
        await world.WaitForStatus(asking, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
        // The member's run is in a shared conversation: a screen action from a private one is refused for the audience (#185).
        var memberThread = await world.NewSharedThread();
        provider.Commands.Clear();

        // The other member's run cannot see the asking run's private call: the hold is read from the shared run rows.
        var during = await PostAs(world, memberThread, member);
        (await world.WaitForStatus(during, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        var refused = await CallOf(world, member, during);
        refused.IsError.Should().BeTrue();
        refused.Result!.Value.GetRawText().Should().Contain("A person has this sandbox's screen right now");
        provider.Commands.Should().NotContain(command => command.Program == "xdotool", "nothing was done on the screen");

        var call = (await world.ReadToolCalls(asking)).Single();
        (await HandBack(world, call.Id, done: true)).Outcome.Should().Be(DecisionOutcome.Recorded);
        await world.WaitForStatus(asking, RunStatus.Completed, RunStatus.Failed);
        var after = await PostAs(world, memberThread, member);
        (await world.WaitForStatus(after, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        var clicked = await CallOf(world, member, after);
        clicked.IsError.Should().BeFalse();
        provider.Commands.Should().Contain(command => command.Program == "xdotool");
    }

    [Fact]
    public async Task While_a_person_has_the_screen_a_command_in_the_same_sandbox_is_refused_and_after_it_is_handed_back_it_runs()
    {
        var provider = ComputerToolsTests.DesktopProvider();
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "computer_handover", Asking)],
            [new ToolCallOutput("c2", "sandbox_run", """{"command":"xdotool getmouselocation"}""")],
            [new TextOutput("I waited.")],
            [new TextOutput("Signed in.")],
            [new ToolCallOutput("c3", "sandbox_run", """{"command":"echo free"}""")],
            [new TextOutput("Ran it.")]);
        await using var world = await TakeoverWorld(provider, script);
        await world.Grant("sandbox.run", GrantEffect.Allow);
        world.StartHost();
        var asking = await world.Post(await world.NewThread(), "Read my mail");
        await world.WaitForStatus(asking, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
        var other = await world.NewThread();
        provider.Commands.Clear();

        var during = await world.Post(other, "Run it");
        (await world.WaitForStatus(during, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        var refused = (await world.ReadToolCalls(during)).Single();
        refused.IsError.Should().BeTrue();
        refused.Result!.Value.GetRawText().Should().Contain("A person has this sandbox's screen right now").And.Contain("sandbox page");
        provider.Commands.Should().BeEmpty("nothing ran in the sandbox while the person held it");

        await HandBack(world, (await world.ReadToolCalls(asking)).Single().Id, done: true);
        await world.WaitForStatus(asking, RunStatus.Completed, RunStatus.Failed);
        var after = await world.Post(other, "Run it now");
        (await world.WaitForStatus(after, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        (await world.ReadToolCalls(after)).Single().IsError.Should().BeFalse();
        provider.Commands.Should().Contain(command => command.Arguments.Contains("echo free"));
    }

    [Theory]
    [InlineData(SandboxPolicy.Private, false)]
    [InlineData(SandboxPolicy.Subtree, true)]
    public async Task The_hold_reaches_the_bots_that_share_the_sandbox_and_no_other(SandboxPolicy policy, bool held)
    {
        var provider = ComputerToolsTests.DesktopProvider();
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "computer_handover", Asking)],
            [new ToolCallOutput("c2", "computer_click", """{"x":10,"y":20}""")],
            [new TextOutput("Done.")]);
        await using var world = await TakeoverWorld(provider, script, policy);
        var child = await world.NewBotBeneath(world.BotId, "Helper");
        await world.Read(async db =>
        {
            var bot = await db.Bots.SingleAsync(found => found.Id == child, RunWorld.Token);
            bot.SandboxPolicy = policy;
            bot.SandboxSettings = new SandboxSettings { Desktop = true };
            return true;
        });

        foreach (var tool in ComputerTools.Names)
        {
            await world.GrantTo(child, tool, GrantEffect.Allow);
        }

        world.StartHost();
        var asking = await world.Post(await world.NewThread(), "Read my mail");
        await world.WaitForStatus(asking, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
        var childThread = (await world.Transact(services => services.GetRequiredService<ThreadService>().Create(child, null, world.UserId, RunWorld.Token)))!.Id;
        provider.Commands.Clear();

        var clicking = await world.Post(childThread, "Click");
        (await world.WaitForStatus(clicking, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        (await world.ReadToolCalls(clicking)).Single().IsError.Should().Be(held, held ? "the child shares the held sandbox" : "the child's sandbox is its own");
        provider.Commands.Any(command => command.Program == "xdotool").Should().Be(!held);
    }

    [Fact]
    public async Task The_sandbox_says_who_holds_its_screen_since_when_and_an_admin_who_stops_that_run_frees_it()
    {
        var script = new ScriptedModel([new ToolCallOutput("c1", "computer_handover", Asking)], [new TextOutput("Never said.")]);
        await using var world = await TakeoverWorld(ComputerToolsTests.DesktopProvider(), script);
        var admin = await world.AddMember(MembershipRole.Admin);
        var host = world.StartHost();
        var control = host.Services.GetRequiredService<SandboxControlService>();
        (await control.GetStatus(world.SpaceId, world.UserId, world.BotId, RunWorld.Token)).Value!.Hold.Should().BeNull();
        var runId = await world.Post(await world.NewThread(), "Read my mail");
        var waiting = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        var own = (await control.GetStatus(world.SpaceId, world.UserId, world.BotId, RunWorld.Token)).Value!.Hold;
        var seenByAdmin = (await control.GetStatus(world.SpaceId, admin, world.BotId, RunWorld.Token)).Value!.Hold;

        own.Should().Be(new SandboxHold(runId, ForYou: true, waiting.WaitingSince));
        waiting.WaitingSince.Should().NotBeNull();
        seenByAdmin.Should().Be(new SandboxHold(runId, ForYou: false, waiting.WaitingSince), "an admin sees the run and the time, not the conversation");

        (await world.CancelAs(runId, host, admin, isSpaceAdmin: true)).Outcome.Should().Be(CancelOutcome.Requested);
        await world.WaitForStatus(runId, RunStatus.Cancelled);

        (await control.GetStatus(world.SpaceId, admin, world.BotId, RunWorld.Token)).Value!.Hold.Should().BeNull("a stopped run holds nothing");
    }

    [Fact]
    public async Task A_person_drives_the_screen_while_holding_it_and_nothing_they_type_is_written_anywhere()
    {
        var provider = ComputerToolsTests.DesktopProvider();
        var script = new ScriptedModel([new ToolCallOutput("c1", "computer_handover", Asking)], [new TextOutput("Signed in.")]);
        await using var world = await TakeoverWorld(provider, script);
        var host = world.StartHost();
        var runId = await world.Post(await world.NewThread(), "Read my mail");
        await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
        var call = (await world.ReadToolCalls(runId)).Single();
        var typed = $"typed-{Guid.NewGuid():N}";
        var password = $"pw-{Guid.NewGuid():N}";
        var control = host.Services.GetRequiredService<SandboxControlService>();

        (await world.WithService<ApprovalService, ToolDecision>(approvals => approvals.TakeOver(call.Id, world.UserId, isSpaceAdmin: true, RunWorld.Token)))
            .Outcome.Should().Be(DecisionOutcome.Recorded);
        (await control.Screen(world.SpaceId, world.UserId, world.BotId, RunWorld.Token)).Refusal.Should().Be(SandboxControlRefusal.None);
        (await control.Input(world.SpaceId, world.UserId, world.BotId, new SandboxInputRequest("type", Text: typed), RunWorld.Token))
            .Refusal.Should().Be(SandboxControlRefusal.None, "the hold stops the bots, not the person");
        (await control.Input(world.SpaceId, world.UserId, world.BotId, new SandboxInputRequest("password", Text: password), RunWorld.Token))
            .Refusal.Should().Be(SandboxControlRefusal.None, "a password the person types is theirs to type while they hold the screen");
        (await HandBack(world, call.Id, done: true)).Outcome.Should().Be(DecisionOutcome.Recorded);
        await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        provider.Commands.Should().Contain(command => command.Arguments.Contains(typed), "the text reached the screen");
        List<string> piped = [.. provider.Commands.Select(command => command.StandardInput?.ToArray()).OfType<byte[]>().Select(Encoding.UTF8.GetString)];
        piped.Should().Contain(input => input.Contains(password), "the password reached the screen");
        string[] secrets = [typed, password];
        (await world.ReadEvents(runId)).Should().OnlyContain(stored => secrets.All(secret => !stored.Data.Contains(secret)));
        (await world.ReadToolCalls(runId)).Should().OnlyContain(row => secrets.All(secret => !row.Arguments.GetRawText().Contains(secret) && !(row.Result ?? default).ToString().Contains(secret)));
        script.Requests.SelectMany(request => request).Should().OnlyContain(seen => secrets.All(secret => !seen.Summary.Contains(secret)));
        var entries = await world.Read(db => db.AuditLog.AsNoTracking().Where(entry => entry.Action.StartsWith("sandbox.")).OrderBy(entry => entry.Id).ToListAsync(RunWorld.Token));
        entries.Select(entry => entry.Action).Should().Equal("sandbox.taken_over", "sandbox.input", "sandbox.input", "sandbox.handed_back");
        entries.Should().OnlyContain(entry => entry.ActorId == world.UserId && entry.TargetId == world.BotId && secrets.All(secret => !entry.Data.GetRawText().Contains(secret)));
        entries[^1].Data.GetProperty("outcome").GetString().Should().Be("done");
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task Handing_the_screen_back_waits_for_a_press_under_way_and_lets_go_of_it_before_the_answer_is_stored(
        bool done)
    {
        var running = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var finish = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var provider = ComputerToolsTests.DesktopProvider();
        var desktop = provider.Behaviour;
        provider.Behaviour = (command, token, cancellationToken) => IsPointer(command, "mousedown")
            ? HoldPress(running, finish, cancellationToken)
            : desktop(command, token, cancellationToken);
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "computer_handover", Asking)],
            [new TextOutput("Done.")]);
        await using var world = await TakeoverWorld(provider, script);
        var host = world.StartHost();
        var runId = await world.Post(await world.NewThread(), "Read my mail");
        await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
        var call = (await world.ReadToolCalls(runId)).Single();
        var control = host.Services.GetRequiredService<SandboxControlService>();
        (await control.Screen(world.SpaceId, world.UserId, world.BotId, RunWorld.Token)).Refusal
            .Should().Be(SandboxControlRefusal.None);
        var pressing = control.Input(
            world.SpaceId,
            world.UserId,
            world.BotId,
            new SandboxInputRequest("down", X: 5, Y: 6),
            RunWorld.Token);
        await running.Task.WaitAsync(RunWorld.Token);
        var waiting = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        control.Holds.Waiting = () => waiting.TrySetResult();

        var handing = HandBackOn(host, world, call.Id, done);
        await Task.WhenAny(waiting.Task, handing).WaitAsync(RunWorld.Token);
        handing.IsCompleted.Should().BeFalse("the answer is not stored while a press is under way on the screen");
        finish.SetResult();
        (await pressing).Refusal.Should().Be(SandboxControlRefusal.None);
        (await handing).Outcome.Should().Be(DecisionOutcome.Recorded);

        provider.Commands.Where(command => IsPointer(command, "mousedown") || IsPointer(command, "mouseup"))
            .Select(command => command.Arguments.Contains("mousedown") ? "down" : "up")
            .Should().Equal(["down", "up"], "the button was let go of before the bot was handed the screen");
        await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task A_screen_is_not_handed_back_while_a_button_on_it_cannot_be_let_go_of(bool done)
    {
        var provider = ComputerToolsTests.DesktopProvider();
        var desktop = provider.Behaviour;
        var failing = true;
        provider.Behaviour = (command, token, cancellationToken) =>
            Volatile.Read(ref failing) && IsPointer(command, "mouseup") && !IsPointer(command, "mousedown")
                ? ExitWith(1)
                : desktop(command, token, cancellationToken);
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "computer_handover", Asking)],
            [new TextOutput("Done.")]);
        await using var world = await TakeoverWorld(provider, script);
        var host = world.StartHost();
        var runId = await world.Post(await world.NewThread(), "Read my mail");
        await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
        var call = (await world.ReadToolCalls(runId)).Single();
        var control = host.Services.GetRequiredService<SandboxControlService>();
        (await control.Screen(world.SpaceId, world.UserId, world.BotId, RunWorld.Token)).Refusal
            .Should().Be(SandboxControlRefusal.None);
        (await control.Input(
            world.SpaceId,
            world.UserId,
            world.BotId,
            new SandboxInputRequest("down", X: 5, Y: 6),
            RunWorld.Token)).Refusal.Should().Be(SandboxControlRefusal.None);

        var refused = await HandBackOn(host, world, call.Id, done);

        refused.Outcome.Should().Be(DecisionOutcome.ButtonHeld, "a screen is never handed back with a button down");
        (await world.ReadToolCalls(runId)).Single().Status.Should().Be(ToolCallStatus.PendingApproval);
        (await world.ReadRun(runId)).StatusReason.Should().Be(RunReasons.AwaitingTakeover, "the bot still waits");
        Volatile.Write(ref failing, false);
        (await HandBackOn(host, world, call.Id, done)).Outcome.Should().Be(DecisionOutcome.Recorded);
        await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);
    }

    #endregion

    #region Conversation Audience

    [Fact]
    public async Task A_private_conversation_in_a_shared_space_cannot_type_on_the_screen()
    {
        var provider = ComputerToolsTests.DesktopProvider();
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "computer_type", """{"text":"the secret plan"}""")],
            [new TextOutput("Done.")]);
        await using var world = await TakeoverWorld(provider, script);
        (await world.WithService<AccountService, bool>(accounts => accounts.MakeShared(world.SpaceId, world.UserId, RunWorld.Token))).Should().BeTrue();
        await world.AddMember(MembershipRole.Admin);
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Type the plan");
        (await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        var call = (await world.ReadToolCalls(runId)).Single();
        call.IsError.Should().BeTrue("typing from a private conversation would leave the text on a screen others can open");
        call.Result!.Value.GetProperty("error").GetString().Should().Contain("private");
        provider.Commands.Should().BeEmpty("the screen was not touched");
        provider.Created.Should().Be(0);
    }

    #endregion

    #region Who Answers

    [Fact]
    public async Task Only_the_runs_person_or_an_admin_who_sees_the_call_answers_and_only_owners_and_admins_take_over()
    {
        var script = new ScriptedModel([new ToolCallOutput("c1", "computer_handover", Asking)], [new TextOutput("Signed in.")]);
        await using var world = await TakeoverWorld(ComputerToolsTests.DesktopProvider(), script);
        var member = await world.AddMember(MembershipRole.Member);
        var admin = await world.AddMember(MembershipRole.Admin);
        world.StartHost();
        var shared = await world.NewSharedThread();
        var runId = await world.Post(shared, "Read my mail");
        await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
        var call = (await world.ReadToolCalls(runId)).Single();

        (await HandBack(world, call.Id, done: true, asUser: member)).Outcome.Should().Be(DecisionOutcome.Forbidden, "the member sees the call and does not act for the run");
        (await world.WithServiceAs<ApprovalService, ToolDecision>(member, approvals => approvals.TakeOver(call.Id, member, isSpaceAdmin: false, RunWorld.Token)))
            .Outcome.Should().Be(DecisionOutcome.Forbidden);
        (await world.Decide(call.Id, approved: true)).Outcome.Should().Be(DecisionOutcome.WrongKind, "a request for a person is not approved, it is handed back");
        (await world.ReadToolCalls(runId)).Single().Status.Should().Be(ToolCallStatus.PendingApproval);

        (await HandBack(world, call.Id, done: true, asUser: admin, isSpaceAdmin: true)).Outcome.Should().Be(DecisionOutcome.Recorded);
        (await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
    }

    [Fact]
    public async Task A_private_conversations_request_is_not_found_by_an_admin_who_cannot_see_it()
    {
        var script = new ScriptedModel([new ToolCallOutput("c1", "computer_handover", Asking)], [new TextOutput("Never said.")]);
        await using var world = await TakeoverWorld(ComputerToolsTests.DesktopProvider(), script);
        var admin = await world.AddMember(MembershipRole.Admin);
        world.StartHost();
        var runId = await world.Post(await world.NewThread(), "Read my mail");
        await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
        var call = (await world.ReadToolCalls(runId)).Single();

        (await HandBack(world, call.Id, done: true, asUser: admin, isSpaceAdmin: true)).Outcome.Should().Be(DecisionOutcome.NotFound);
        (await world.WithServiceAs<ApprovalService, ToolDecision>(admin, approvals => approvals.TakeOver(call.Id, admin, isSpaceAdmin: true, RunWorld.Token)))
            .Outcome.Should().Be(DecisionOutcome.NotFound);
        (await world.ReadRun(runId)).Status.Should().Be(RunStatus.Waiting);
    }

    [Fact]
    public async Task An_approval_is_not_handed_back()
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "crew_add", """{"name":"Scout","description":"Finds sources.","instructions":"Search."}""")],
            [new TextOutput("Scout is ready.")]);
        await using var world = await TakeoverWorld(ComputerToolsTests.DesktopProvider(), script);
        await world.Grant("crew.add", GrantEffect.Ask);
        world.StartHost();
        var runId = await world.Post(await world.NewThread(), "Make a Scout bot.");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
        var call = (await world.ReadToolCalls(runId)).Single();

        run.StatusReason.Should().Be(RunReasons.AwaitingApproval, "an approval does not hold the screen");
        (await HandBack(world, call.Id, done: true)).Outcome.Should().Be(DecisionOutcome.WrongKind);
        (await world.WithService<ApprovalService, ToolDecision>(approvals => approvals.TakeOver(call.Id, world.UserId, isSpaceAdmin: true, RunWorld.Token)))
            .Outcome.Should().Be(DecisionOutcome.WrongKind);
    }

    #endregion

    #region Sandbox Fixtures

    private async Task<RunWorld> TakeoverWorld(FakeSandboxProvider provider, ScriptedModel script, SandboxPolicy policy = SandboxPolicy.Private)
    {
        var world = await RunWorld.Create(
            postgres,
            script,
            everyHost: services =>
            {
                services.AddSingleton<ISandboxProvider>(provider);
                services.AddSandboxTools();
            });
        await world.Read(async db =>
        {
            var bot = await db.Bots.SingleAsync(found => found.Id == world.BotId, RunWorld.Token);
            bot.SandboxPolicy = policy;
            bot.SandboxSettings = new SandboxSettings { Desktop = true };
            var model = await db.ModelCatalog.SingleAsync(RunWorld.Token);
            model.Capabilities = new ModelCapabilities { Vision = true };
            return true;
        });

        foreach (var tool in ComputerTools.Names)
        {
            await world.Grant(tool, GrantEffect.Allow);
        }

        return world;
    }

    /// <summary>The handback as the running host answers it, so it shares that host's screens and holds.</summary>
    private static async Task<ToolDecision> HandBackOn(EngineHost host, RunWorld world, Guid toolCallId, bool done)
    {
        await using var scope = host.Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(world.SpaceId, world.UserId);
        return await scope.ServiceProvider.GetRequiredService<ApprovalService>()
            .HandBack(toolCallId, done, null, world.UserId, isSpaceAdmin: true, RunWorld.Token);
    }

    private static async IAsyncEnumerable<CommandOutput> ExitWith(int exitCode)
    {
        await Task.Yield();
        yield return new CommandStarted(1);
        yield return new CommandExited(exitCode, null);
    }

    private static bool IsPointer(CommandRequest command, string step) =>
        command.Program == "xdotool" && command.Arguments.Contains(step);

    private static async IAsyncEnumerable<CommandOutput> HoldPress(
        TaskCompletionSource running,
        TaskCompletionSource finish,
        [EnumeratorCancellation] CancellationToken cancellationToken)
    {
        await Task.Yield();
        yield return new CommandStarted(1);
        running.TrySetResult();
        await finish.Task.WaitAsync(cancellationToken);
        yield return new CommandExited(0, null);
    }

    private static Task<ToolDecision> HandBack(RunWorld world, Guid toolCallId, bool done, string? note = null, Guid? asUser = null, bool isSpaceAdmin = false) =>
        world.WithServiceAs<ApprovalService, ToolDecision>(
            asUser ?? world.UserId,
            approvals => approvals.HandBack(toolCallId, done, note, asUser ?? world.UserId, isSpaceAdmin, RunWorld.Token));

    private static async Task<Guid> NewThreadOf(RunWorld world, Guid userId) =>
        (await world.TransactAs(world.SpaceId, userId, services => services.GetRequiredService<ThreadService>().Create(world.BotId, null, userId, RunWorld.Token)))!.Id;

    private static async Task<Guid> PostAs(RunWorld world, Guid threadId, Guid userId)
    {
        var post = await world.PostRaw(threadId, "Click the button", asUser: userId);
        post.Problem.Should().Be(PostProblem.None, post.Detail);
        return post.Run!.Id;
    }

    /// <summary>The one tool call of a run in a member's private conversation, read as that member.</summary>
    private static Task<ToolCall> CallOf(RunWorld world, Guid userId, Guid runId) =>
        world.TransactAs(world.SpaceId, userId, services =>
            services.GetRequiredService<DroverDbContext>().ToolCalls.AsNoTracking().SingleAsync(call => call.RunId == runId, RunWorld.Token));

    /// <summary>The result the model was given for a call, read from what it saw.</summary>
    private static JsonElement ToolResult(IReadOnlyList<SeenMessage> seen, string callId) =>
        JsonElement.Parse(seen.Single(message => message.Role == "tool" && message.Summary.StartsWith($"{callId} = ", StringComparison.Ordinal)).Summary[$"{callId} = ".Length..]);

    #endregion
}
