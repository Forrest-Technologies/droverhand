namespace Drover.Engine.Tests.Sandboxes;

/// <summary>
/// The secure card path from one bot's request through a masked client submission to one sandbox command. Test values
/// are made at run time and are never literal fixtures.
/// </summary>
public sealed class SecretInputTests(PostgresServer postgres)
{
    #region Private Fields

    private const string FirstLabel = "Password for the mail sign-in";

    private const string FirstAsk = """{"label":"Password for the mail sign-in","x":120,"y":240,"submit":true}""";

    #endregion

    #region Never Stored

    [Fact]
    public async Task Secret_never_appears_in_messages_tool_calls_results_run_events_audit_or_logs()
    {
        var provider = SecretProvider();
        var script = Script();
        await using var world = await SecretWorld(provider, script);
        var host = world.StartHost();
        var (runId, call) = await Ask(world);
        var value = $"value-{Guid.NewGuid():N}";

        await Submit(host, world, call.Id, value);
        await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        var messages = await world.Read(db => db.Messages.AsNoTracking().ToListAsync(RunWorld.Token));
        var calls = await world.ReadToolCalls(runId);
        var events = await world.ReadEvents(runId);
        var audit = await world.Read(db => db.AuditLog.AsNoTracking().ToListAsync(RunWorld.Token));
        messages.Select(message => JsonSerializer.Serialize(message))
            .Should().OnlyContain(text => !text.Contains(value));
        calls.Select(callRow => JsonSerializer.Serialize(callRow)).Should().OnlyContain(text => !text.Contains(value));
        events.Select(stored => stored.Data).Should().OnlyContain(text => !text.Contains(value));
        audit.Select(entry => entry.Data.GetRawText()).Should().OnlyContain(text => !text.Contains(value));
        host.Log.Tail().Should().NotContain(value);
    }

    [Fact]
    public async Task Secret_never_reaches_model_context()
    {
        var provider = SecretProvider();
        var script = Script();
        await using var world = await SecretWorld(provider, script);
        var host = world.StartHost();
        var (runId, call) = await Ask(world);
        var value = $"value-{Guid.NewGuid():N}";

        await Submit(host, world, call.Id, value);
        await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        script.Requests.Skip(1).SelectMany(request => request)
            .Should().OnlyContain(message => !message.Summary.Contains(value));
    }

    [Fact]
    public Task Secret_is_typed_through_standard_input_only() => SuccessfulSubmission();

    [Fact]
    public Task The_tool_result_carries_no_value_length_or_hash() => SuccessfulSubmission();

    [Fact]
    public async Task A_validation_failure_names_the_field_and_never_echoes_the_value()
    {
        var provider = SecretProvider();
        await using var world = await SecretWorld(provider, Script());
        var host = world.StartHost();
        var (_, call) = await Ask(world);
        var value = new string('x', DesktopCommands.MaxTypedCharacters + 1);
        provider.Commands.Clear();

        var result = await Secrets(host).Submit(
            world.SpaceId,
            world.UserId,
            world.BotId,
            new SecretInputRequest(call.Id, value, 10, 20),
            RunWorld.Token);

        result.Refusal.Should().Be(SandboxControlRefusal.Invalid);
        result.Problem.Should().Contain(nameof(SecretInputRequest.Value).ToLowerInvariant()).And.NotContain(value);
        provider.Commands.Should().BeEmpty();
        (await world.ReadToolCalls(call.RunId)).Single().Status.Should().Be(ToolCallStatus.PendingApproval);
    }

    #endregion

    #region Target And Authorization

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task Secret_is_clicked_and_typed_into_the_chosen_point_of_the_same_sandbox(bool replaced)
    {
        var provider = SecretProvider();
        await using var world = await SecretWorld(provider, Script());
        var host = world.StartHost();
        var (_, call) = await Ask(world);
        var value = $"value-{Guid.NewGuid():N}";
        if (replaced)
        {
            (await SandboxControl(host).Rebuild(world.SpaceId, world.UserId, world.BotId, RunWorld.Token))
                .Refusal.Should().Be(SandboxControlRefusal.None);
        }

        provider.Commands.Clear();

        var result = await Submit(host, world, call.Id, value);

        if (replaced)
        {
            result.Refusal.Should().Be(SandboxControlRefusal.None);
            provider.Commands.Should().NotContain(command => command.StandardInput != null);
            var row = (await world.ReadToolCalls(call.RunId)).Single();
            row.Result!.Value.GetProperty("typed").GetBoolean().Should().BeFalse();
            row.Result.Value.GetProperty("note").GetString().Should().Contain("sandbox changed");
        }
        else
        {
            result.Refusal.Should().Be(SandboxControlRefusal.None);
            provider.Commands.Should().Contain(command =>
                command.Program == "xdotool"
                && command.Arguments.Contains("click")
                && command.Arguments.Contains("120")
                && command.Arguments.Contains("240"));
            provider.Commands.Should().ContainSingle(command => command.StandardInput != null);
        }
    }

    [Fact]
    public async Task Only_the_run_principal_can_submit_a_secret()
    {
        var provider = SecretProvider();
        await using var world = await SecretWorld(provider, Script());
        var member = await world.AddMember(MembershipRole.Member);
        var host = world.StartHost();
        var (_, call) = await Ask(world);
        var value = $"value-{Guid.NewGuid():N}";
        provider.Commands.Clear();

        var result = await Secrets(host).Submit(
            world.SpaceId,
            member,
            world.BotId,
            new SecretInputRequest(call.Id, value, 120, 240),
            RunWorld.Token);

        result.Refusal.Should().NotBe(SandboxControlRefusal.None);
        provider.Commands.Should().NotContain(command => command.StandardInput != null);
    }

    [Fact]
    public async Task A_second_submission_for_the_same_call_types_nothing()
    {
        var provider = SecretProvider();
        await using var world = await SecretWorld(provider, Script());
        var host = world.StartHost();
        var (_, call) = await Ask(world);

        (await Submit(host, world, call.Id, $"value-{Guid.NewGuid():N}")).Refusal
            .Should().Be(SandboxControlRefusal.None);
        (await Submit(host, world, call.Id, $"value-{Guid.NewGuid():N}")).Refusal
            .Should().NotBe(SandboxControlRefusal.None);

        provider.Commands.Count(command => command.StandardInput != null).Should().Be(1);
    }

    [Fact]
    public async Task A_secret_for_a_run_that_ended_or_was_cancelled_types_nothing()
    {
        var provider = SecretProvider();
        await using var world = await SecretWorld(provider, Script());
        var host = world.StartHost();
        var (runId, call) = await Ask(world);
        (await world.CancelAs(runId, host, world.UserId, isSpaceAdmin: true)).Outcome
            .Should().Be(CancelOutcome.Requested);
        await world.WaitForStatus(runId, RunStatus.Cancelled);
        provider.Commands.Clear();

        (await Submit(host, world, call.Id, $"value-{Guid.NewGuid():N}")).Refusal
            .Should().NotBe(SandboxControlRefusal.None);
        provider.Commands.Should().NotContain(command => command.StandardInput != null);
    }

    [Fact]
    public async Task A_focus_change_after_the_click_refuses_and_types_nothing()
    {
        var provider = SecretProvider();
        await using var world = await SecretWorld(
            provider,
            Script(),
            activeWindow: () => provider.Commands.Any(
                command => command.Program == "xdotool" && command.Arguments.Contains("click"))
                    ? "43"
                    : "42");
        var host = world.StartHost();
        var (_, call) = await Ask(world);
        provider.Commands.Clear();

        (await Submit(host, world, call.Id, $"value-{Guid.NewGuid():N}")).Refusal
            .Should().Be(SandboxControlRefusal.None);

        var row = (await world.ReadToolCalls(call.RunId)).Single();
        row.Result!.Value.GetProperty("typed").GetBoolean().Should().BeFalse();
        row.Result.Value.GetProperty("note").GetString().Should().Contain("window changed");
        provider.Commands.Should().NotContain(command => command.StandardInput != null);
    }

    #endregion

    #region Approval And Races

    [Fact]
    public async Task Cancel_answers_the_call_cancelled_and_types_nothing()
    {
        var provider = SecretProvider();
        await using var world = await SecretWorld(provider, Script());
        var host = world.StartHost();
        var (runId, call) = await Ask(world);
        provider.Commands.Clear();

        (await world.Decide(call.Id, approved: false)).Outcome.Should().Be(DecisionOutcome.Recorded);
        await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        var result = (await world.ReadToolCalls(runId)).Single().Result!.Value;
        result.GetProperty("typed").GetBoolean().Should().BeFalse();
        result.GetProperty("note").GetString().Should().Be("The person cancelled.");
        provider.Commands.Should().NotContain(command => command.StandardInput != null);
    }

    [Fact]
    public async Task Approving_an_ask_secret_call_through_the_approval_path_is_refused_and_types_nothing()
    {
        var provider = SecretProvider();
        await using var world = await SecretWorld(provider, Script());
        world.StartHost();
        var (_, call) = await Ask(world);
        provider.Commands.Clear();

        (await world.Decide(call.Id, approved: true)).Outcome.Should().Be(DecisionOutcome.WrongKind);
        (await world.ReadToolCalls(call.RunId)).Single().Status.Should().Be(ToolCallStatus.PendingApproval);
        provider.Commands.Should().NotContain(command => command.StandardInput != null);
    }

    [Fact]
    public async Task A_submit_racing_a_deny_or_a_second_submit_types_at_most_once_and_a_denied_call_types_nothing()
    {
        var provider = SecretProvider();
        var baseBehaviour = provider.Behaviour;
        var atClick = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var finish = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        provider.Behaviour = (command, token, cancellationToken) =>
            command.Program == "xdotool" && command.Arguments.Contains("click")
                ? Hold(atClick, finish, baseBehaviour, command, token, cancellationToken)
                : baseBehaviour(command, token, cancellationToken);
        await using var world = await SecretWorld(provider, Script());
        var host = world.StartHost();
        var (_, call) = await Ask(world);

        var first = Submit(host, world, call.Id, $"value-{Guid.NewGuid():N}");
        await atClick.Task.WaitAsync(RunWorld.Token);
        (await world.Decide(call.Id, approved: false)).Outcome.Should().Be(DecisionOutcome.NotWaiting);
        finish.SetResult();
        (await first).Refusal.Should().Be(SandboxControlRefusal.None);
        (await Submit(host, world, call.Id, $"value-{Guid.NewGuid():N}")).Refusal
            .Should().NotBe(SandboxControlRefusal.None);

        provider.Commands.Count(command => command.StandardInput != null).Should().Be(1);
    }

    [Fact]
    public async Task While_a_secret_is_asked_every_bot_sharing_the_sandbox_is_refused_computer_tools()
    {
        var provider = SecretProvider();
        var script = new ScriptedModel(
            [new ToolCallOutput("secret", "computer_ask_secret", FirstAsk)],
            [new ToolCallOutput("click", "computer_click", """{"x":20,"y":30}""")],
            [new TextOutput("Waited.")],
            [new TextOutput("Typed.")]);
        await using var world = await SecretWorld(provider, script, SandboxPolicy.Subtree);
        var member = await world.AddMember(MembershipRole.Member);
        world.StartHost();
        var asking = await world.Post(await world.NewThread(), "Sign in");
        await world.WaitForStatus(asking, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
        var other = await world.NewSharedThread();
        provider.Commands.Clear();

        var during = await PostAs(world, other, member);
        await world.WaitForStatus(during, RunStatus.Completed, RunStatus.Failed);

        var row = (await world.ReadToolCalls(during)).Single();
        row.Result!.Value.GetRawText().Should().Contain("A person has this sandbox's screen");
        provider.Commands.Should().NotContain(command => command.Program == "xdotool");
    }

    [Fact]
    public async Task A_second_open_ask_secret_in_the_same_run_is_refused()
    {
        var provider = SecretProvider();
        var script = new ScriptedModel(
        [
            new ToolCallOutput("first", "computer_ask_secret", FirstAsk),
            new ToolCallOutput("second", "computer_ask_secret", FirstAsk),
        ],
        [new TextOutput("Understood.")]);
        await using var world = await SecretWorld(provider, script);
        world.StartHost();
        var runId = await world.Post(await world.NewThread(), "Sign in");
        await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        var calls = await world.ReadToolCalls(runId);
        calls.Count(call => call.Status == ToolCallStatus.PendingApproval).Should().BeLessThanOrEqualTo(1);
        calls.Should().OnlyContain(call => call.Status == ToolCallStatus.Denied
            && call.Result!.Value.GetProperty("typed").GetBoolean() == false);
    }

    #endregion

    #region Recovery

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public Task A_recovery_during_a_live_submit_does_not_expire_the_claim(bool beforeTyping) =>
        LiveSubmissionRecovery(beforeTyping);

    [Fact]
    public Task A_claimed_secret_left_by_a_crash_is_answered_not_confirmed_typed_and_frees_the_screen() =>
        AbandonedSubmissionRecovery();

    [Fact]
    public async Task Secret_submission_and_crash_recovery_remain_stable_across_twenty_iterations()
    {
        for (var iteration = 0; iteration < 20; iteration++)
        {
            await SuccessfulSubmission();
            await LiveSubmissionRecovery(beforeTyping: iteration % 2 == 0);
            await AbandonedSubmissionRecovery();
        }
    }

    #endregion

    #region Secret Scenarios

    private async Task SuccessfulSubmission()
    {
        var provider = SecretProvider();
        await using var world = await SecretWorld(provider, Script());
        var host = world.StartHost();
        var (runId, call) = await Ask(world);
        var value = $"value-{Guid.NewGuid():N}";

        var submitted = await Submit(host, world, call.Id, value);
        submitted.Refusal.Should().Be(SandboxControlRefusal.None);
        // Submit returns only after Finish commits. Inspect that result before waiting for the run to resume.
        var result = (await world.ReadToolCalls(runId)).Single().Result!.Value;
        result.EnumerateObject().Select(property => property.Name).Should().Equal("typed");
        result.GetProperty("typed").GetBoolean().Should().BeTrue();
        result.GetRawText().Should().NotContain(value).And.NotContain(value.Length.ToString());
        var typed = provider.Commands.Single(command => command.StandardInput != null);
        typed.Arguments.Should().OnlyContain(argument => !argument.Contains(value));
        Encoding.UTF8.GetString(typed.StandardInput!.Value.ToArray()).Should().Be(value);
        (await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed)).Status
            .Should().Be(RunStatus.Completed);
    }

    private async Task LiveSubmissionRecovery(bool beforeTyping)
    {
        var provider = SecretProvider();
        await using var world = await SecretWorld(provider, Script());
        var first = world.StartHost();
        var (runId, call) = await Ask(world);
        await first.DisposeAsync();
        var submitting = world.IdleHost();
        var recovering = world.IdleHost();
        var paused = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var finish = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        if (beforeTyping)
        {
            var baseBehaviour = provider.Behaviour;
            provider.Behaviour = (command, token, cancellationToken) =>
                command.Program == "xdotool" && command.Arguments.Contains("click")
                    ? Hold(paused, finish, baseBehaviour, command, token, cancellationToken)
                    : baseBehaviour(command, token, cancellationToken);
        }
        else
        {
            Secrets(submitting).BeforeFinish = async cancellationToken =>
            {
                paused.TrySetResult();
                await finish.Task.WaitAsync(cancellationToken);
            };
        }

        var submit = Submit(submitting, world, call.Id, $"value-{Guid.NewGuid():N}");
        try
        {
            await paused.Task.WaitAsync(RunWorld.Token);
            var claimed = await recovering.Services.GetRequiredService<RunScopes>().WithoutTenant(
                services => services.GetRequiredService<RunRepository>().Claim(
                    recovering.WorkerId, 1, RunWorld.Token),
                RunWorld.Token);
            claimed.Should().BeEmpty("a live submission still holds this waiting run");
            var during = (await world.ReadToolCalls(runId)).Single();
            during.Status.Should().Be(ToolCallStatus.Claimed);
            during.Result.Should().BeNull();
            (await world.ReadRun(runId)).Status.Should().Be(RunStatus.Waiting);
            (await world.ReadRun(runId)).StatusReason.Should().Be(RunReasons.AwaitingTakeover);
            (await world.Transact(services => services.GetRequiredService<ToolCallRepository>()
                .TryRecoverSecret(runId, RunWorld.Token))).Should().BeFalse();
            provider.Commands.Count(command => command.StandardInput != null).Should().Be(beforeTyping ? 0 : 1);
        }
        finally
        {
            finish.TrySetResult();
            await submit;
        }

        var result = (await world.ReadToolCalls(runId)).Single().Result!.Value;
        result.EnumerateObject().Select(property => property.Name).Should().Equal("typed");
        result.GetProperty("typed").GetBoolean().Should().BeTrue();
        provider.Commands.Count(command => command.StandardInput != null).Should().Be(1);
        world.StartHost();
        (await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed)).Status
            .Should().Be(RunStatus.Completed);
    }

    private async Task AbandonedSubmissionRecovery()
    {
        var provider = SecretProvider();
        var script = new ScriptedModel(
            [new ToolCallOutput("secret", "computer_ask_secret", FirstAsk)],
            [new TextOutput("Typed.")],
            [new ToolCallOutput("click", "computer_click", """{"x":20,"y":30}""")],
            [new TextOutput("Clicked.")]);
        await using var world = await SecretWorld(provider, script, SandboxPolicy.Subtree);
        var member = await world.AddMember(MembershipRole.Member);
        var host = world.StartHost();
        var (runId, call) = await Ask(world);
        var value = $"value-{Guid.NewGuid():N}";
        var typed = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var neverFinishes = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);

        Secrets(host).BeforeFinish = async cancellationToken =>
        {
            typed.TrySetResult();
            await neverFinishes.Task.WaitAsync(host.Stopping);
        };

        var submit = Submit(host, world, call.Id, value);
        await typed.Task.WaitAsync(RunWorld.Token);
        (await world.ReadToolCalls(runId)).Single().Status.Should().Be(ToolCallStatus.Claimed);

        // The host dies with the claim committed and the value typed; its final write never happens.
        await host.Kill();
        var abandoned = async () => await submit;
        await abandoned.Should().ThrowAsync<OperationCanceledException>();

        world.StartHost();
        var finished = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);
        finished.Status.Should().Be(RunStatus.Completed);
        finished.StatusReason.Should().NotBe(RunReasons.AwaitingTakeover);

        var row = (await world.ReadToolCalls(runId)).Single();
        row.Status.Should().Be(ToolCallStatus.Denied);
        var result = row.Result!.Value;
        result.EnumerateObject().Select(property => property.Name).Should().BeEquivalentTo("typed", "note");
        result.GetProperty("typed").GetBoolean().Should().BeFalse();
        result.GetProperty("note").GetString().Should().Be("The value was not confirmed typed.");
        provider.Commands.Count(command => command.StandardInput != null).Should().Be(1);

        var other = await world.NewSharedThread();
        provider.Commands.Clear();
        var after = await PostAs(world, other, member);
        (await world.WaitForStatus(after, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        (await world.ReadToolCalls(after)).Single().Result!.Value.GetProperty("done").GetBoolean().Should().BeTrue();
        provider.Commands.Count(command => command.Program == "xdotool" && command.Arguments.Contains("click"))
            .Should().Be(1);
    }

    #endregion

    #region Test Setup

    private static ScriptedModel Script() =>
        new(
            [new ToolCallOutput("secret", "computer_ask_secret", FirstAsk)],
            [new TextOutput("Typed.")]);

    private async Task<RunWorld> SecretWorld(
        FakeSandboxProvider provider,
        ScriptedModel script,
        SandboxPolicy policy = SandboxPolicy.Private,
        Func<string>? activeWindow = null)
    {
        var baseBehaviour = provider.Behaviour;
        provider.Behaviour = (command, token, cancellationToken) =>
            SecretDesktop(baseBehaviour, command, token, activeWindow ?? (() => "42"), cancellationToken);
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
            (await db.ModelCatalog.SingleAsync(RunWorld.Token)).Capabilities =
                new ModelCapabilities { Vision = true };
            return true;
        });
        foreach (var tool in ComputerTools.Names)
        {
            await world.Grant(tool, GrantEffect.Allow);
        }

        return world;
    }

    private static FakeSandboxProvider SecretProvider() => ComputerToolsTests.DesktopProvider();

    private static async Task<(Guid RunId, ToolCall Call)> Ask(RunWorld world)
    {
        var runId = await world.Post(await world.NewThread(), "Sign in");
        await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
        return (runId, (await world.ReadToolCalls(runId)).Single());
    }

    private static Task<SandboxControlResult<bool>> Submit(
        EngineHost host,
        RunWorld world,
        Guid callId,
        string value) =>
        Secrets(host).Submit(
            world.SpaceId,
            world.UserId,
            world.BotId,
            new SecretInputRequest(callId, value, 120, 240),
            RunWorld.Token);

    private static SecretInputService Secrets(EngineHost host) =>
        host.Services.GetRequiredService<SecretInputService>();

    private static SandboxControlService SandboxControl(EngineHost host) =>
        host.Services.GetRequiredService<SandboxControlService>();

    private static async Task<Guid> PostAs(RunWorld world, Guid threadId, Guid userId)
    {
        var post = await world.PostRaw(threadId, "Click the button", asUser: userId);
        post.Problem.Should().Be(PostProblem.None, post.Detail);
        return post.Run!.Id;
    }

    private static async IAsyncEnumerable<CommandOutput> SecretDesktop(
        Func<CommandRequest, string, CancellationToken, IAsyncEnumerable<CommandOutput>> baseBehaviour,
        CommandRequest command,
        string token,
        Func<string> activeWindow,
        [EnumeratorCancellation] CancellationToken cancellationToken)
    {
        if (command.Program == "xdotool" && command.Arguments.Contains("getactivewindow"))
        {
            yield return new CommandStarted(1);
            if (command.Arguments.Contains("getwindowname"))
            {
                yield return new CommandStdout(Encoding.UTF8.GetBytes("Mail sign-in"));
            }
            else
            {
                yield return new CommandStdout(Encoding.UTF8.GetBytes(activeWindow()));
            }

            yield return new CommandExited(0, null);
            yield break;
        }

        if (command.Program == "/bin/bash" && command.Arguments.Any(argument => argument.Contains("pyatspi")))
        {
            yield return new CommandStarted(1);
            yield return new CommandStdout(Encoding.UTF8.GetBytes("https://mail.example.test"));
            yield return new CommandExited(0, null);
            yield break;
        }

        await foreach (var output in baseBehaviour(command, token, cancellationToken))
        {
            yield return output;
        }
    }

    private static async IAsyncEnumerable<CommandOutput> Hold(
        TaskCompletionSource running,
        TaskCompletionSource finish,
        Func<CommandRequest, string, CancellationToken, IAsyncEnumerable<CommandOutput>> baseBehaviour,
        CommandRequest command,
        string token,
        [EnumeratorCancellation] CancellationToken cancellationToken)
    {
        running.TrySetResult();
        await finish.Task.WaitAsync(cancellationToken);
        await foreach (var output in baseBehaviour(command, token, cancellationToken))
        {
            yield return output;
        }
    }

    #endregion
}
