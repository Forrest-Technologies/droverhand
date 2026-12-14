namespace Drover.Engine.Tests.Runs;

/// <summary>
/// The run engine end to end: the real dispatcher, executor, and agent runtime over PostgreSQL, against the scripted
/// model. Each test is one acceptance criterion of the run engine.
/// </summary>
public sealed class RunEngineTests(PostgresServer postgres)
{
    #region Usage

    [Fact]
    public async Task Run_session_clamps_negative_token_usage_to_zero()
    {
        await using var session = new RunSession(
            new Run(), null!, "worker", null!,
            new RunEventWriter(null!, Guid.Empty, null!, null!, new RunOptions(), TimeProvider.System, NullLogger<RunEventWriter>.Instance),
            [], null!, new RunOptions(), TimeProvider.System,
            new RunCeilings(int.MaxValue, 100, int.MaxValue), 0, []);

        session.AddUsage(-4, 7, 0);

        session.TokensUsed.Should().Be(7);
    }

    #endregion

    #region A Complete Run

    [Fact]
    public async Task A_run_completes_and_its_messages_tool_calls_usage_and_events_are_stored()
    {
        var tools = new TestTools().Add("test.lookup", ToolSensitivity.Read, """{"answer":42}""");
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "test_lookup")],
            [new TextOutput("It is "), new TextOutput("42.")]);
        await using var world = await RunWorld.Create(postgres, script, tools);
        world.StartHost();
        var threadId = await world.NewThread();

        var runId = await world.Post(threadId, "What is the answer?");
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        run.FinishedAt.Should().NotBeNull();
        run.LeaseOwner.Should().BeNull();
        RunWorld.Summaries(await world.ReadMessages(threadId)).Should().Equal(
            "user: What is the answer?",
            "assistant: call c1 test_lookup",
            """tool: result c1 {"answer":42}""",
            "assistant: It is 42.");
        (await world.ReadToolCalls(runId)).Should().ContainSingle(call => call.Status == ToolCallStatus.Completed && call.ToolName == "test_lookup");
        tools.Count("test.lookup").Should().Be(1);
        script.Requests[1].Should().Contain(new SeenMessage("tool", """c1 = {"answer":42}"""));

        var usage = await world.ReadUsage(runId);
        usage.Should().HaveCount(2).And.OnlyContain(record => record.InputTokens == 10 && record.OutputTokens == 5 && record.Cost == 40m);
        run.Usage.Should().Be(new RunUsage { InputTokens = 20, OutputTokens = 10, Cost = 80m });
        run.SubtreeUsage.Should().Be(run.Usage);

        var events = await world.ReadEvents(runId);
        events.Select(stored => stored.Seq).Should().Equal(Enumerable.Range(1, events.Count).Select(number => (long)number));
        run.LastEventSeq.Should().Be(events.Count);
        events.Where(stored => stored.Type != RunEventTypes.MessageDelta).Select(stored => stored.Type).Should().Equal(
            RunEventTypes.RunQueued,
            RunEventTypes.RunStarted,
            RunEventTypes.StepStarted,
            RunEventTypes.ToolRequested,
            RunEventTypes.UsageRecorded,
            RunEventTypes.MessageCompleted,
            RunEventTypes.ToolStarted,
            RunEventTypes.ToolCompleted,
            RunEventTypes.StepStarted,
            RunEventTypes.UsageRecorded,
            RunEventTypes.MessageCompleted,
            RunEventTypes.RunCompleted);
    }

    [Fact]
    public async Task Deltas_and_the_completed_message_carry_the_id_the_message_is_stored_under()
    {
        var script = new ScriptedModel([new TextOutput("Hel"), new TextOutput("lo")]);
        await using var world = await RunWorld.Create(postgres, script);
        world.StartHost();
        var threadId = await world.NewThread();

        var runId = await world.Post(threadId, "Say hello");
        await world.WaitForStatus(runId, RunStatus.Completed);

        var events = await world.ReadEvents(runId);
        var step = RunWorld.Data<StepChanged>(events.Single(stored => stored.Type == RunEventTypes.StepStarted));
        var deltas = events.Where(stored => stored.Type == RunEventTypes.MessageDelta).Select(RunWorld.Data<MessageDelta>).ToList();
        var completed = RunWorld.Data<MessageCompleted>(events.Single(stored => stored.Type == RunEventTypes.MessageCompleted));
        var stored = (await world.ReadMessages(threadId)).Single(message => message.Role == MessageRole.Assistant);

        deltas.Should().NotBeEmpty().And.OnlyContain(delta => delta.MessageId == step.MessageId && delta.Kind == "text" && delta.PartIndex == 0);
        string.Concat(deltas.Select(delta => delta.Text)).Should().Be("Hello");
        completed.Message.Id.Should().Be(step.MessageId);
        stored.Id.Should().Be(step.MessageId);
        completed.Message.Parts.Should().ContainSingle(part => part.Kind == "text" && part.Text == "Hello");
        var finished = RunWorld.Data<RunStatusChanged>(events[^1]);
        finished.Should().Match<RunStatusChanged>(status => status.Status == "completed" && status.Usage!.Input == 10 && status.Usage.Output == 5);
    }

    [Fact]
    public async Task No_transaction_is_open_during_a_model_call_or_a_tool_call()
    {
        var tools = new TestTools().Add("test.lookup", ToolSensitivity.Read).Add("test.write", ToolSensitivity.Write);
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "test_lookup"), new ToolCallOutput("c2", "test_write")],
            [new TextOutput("Done.")]);
        await using var world = await RunWorld.Create(postgres, script, tools);
        await world.Grant("test.write", GrantEffect.Allow);
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Do both");
        await world.WaitForStatus(runId, RunStatus.Completed);

        world.Model.TransactionWasOpen.Should().HaveCount(2).And.OnlyContain(open => !open, "the hook in the model provider saw no open transaction");
        tools.TransactionWasOpen.Should().HaveCount(2).And.OnlyContain(open => !open, "the hook in the tools saw no open transaction");
    }

    #endregion

    #region Restart Recovery

    [Fact]
    public async Task Killing_the_worker_mid_model_call_and_starting_a_new_host_finishes_the_run_without_repeating_a_finished_model_call()
    {
        var tools = new TestTools().Add("test.lookup", ToolSensitivity.Read, """{"answer":42}""");
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "test_lookup")],
            [new TextOutput("Partial "), new PauseOutput()],
            [new TextOutput("It is 42.")]);
        await using var world = await RunWorld.Create(postgres, script, tools);
        var first = world.StartHost();
        var threadId = await world.NewThread();
        var runId = await world.Post(threadId, "What is the answer?");
        await script.Paused.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

        // A watching client has seen the start of the answer by the time the process dies.
        await world.WaitForEvent(runId, stored => stored.Type == RunEventTypes.MessageDelta);
        var deadWorker = first.WorkerId;

        await first.Kill();
        world.StartHost();
        await world.ExpireLeaseOf(deadWorker, runId);
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        run.Attempt.Should().Be(1, "taking over a lost lease is another attempt");
        script.Requests.Should().HaveCount(3);
        script.Requests.Count(request => request.Count == 1).Should().Be(1, "the first model call finished and is never repeated");
        script.Requests[2].Should().Contain(new SeenMessage("tool", """c1 = {"answer":42}"""));
        tools.Count("test.lookup").Should().Be(1, "a tool that finished does not run again");
        RunWorld.Summaries(await world.ReadMessages(threadId)).Should().Equal(
            "user: What is the answer?",
            "assistant: call c1 test_lookup",
            """tool: result c1 {"answer":42}""",
            "assistant: It is 42.");

        var events = await world.ReadEvents(runId);
        events.Select(stored => stored.Seq).Should().Equal(Enumerable.Range(1, events.Count).Select(number => (long)number));
        var cut = RunWorld.Data<StepChanged>(events.Single(stored => stored.Type == RunEventTypes.StepDiscarded));
        cut.Step.Should().Be(2, "the second model call was the one cut off");
        events.Where(stored => stored.Type == RunEventTypes.MessageDelta).Select(RunWorld.Data<MessageDelta>)
            .Should().Contain(delta => delta.MessageId == cut.MessageId && delta.Text == "Partial ");
        events.Count(stored => stored.Type == RunEventTypes.RunStarted).Should().Be(2);
        events.Select(stored => stored.Type).Should().ContainInOrder(
            RunEventTypes.StepDiscarded, RunEventTypes.StepStarted, RunEventTypes.MessageCompleted, RunEventTypes.RunCompleted);
        (await world.ReadUsage(runId)).Should().HaveCount(2, "the call that was cut off recorded no usage");
    }

    [Fact]
    public async Task Killing_during_a_side_effecting_tool_marks_the_call_interrupted_and_the_model_is_told_the_outcome_is_unknown()
    {
        var tools = new TestTools().AddPausing("test.write", ToolSensitivity.Write);
        var script = new ScriptedModel([new ToolCallOutput("c1", "test_write")], [new TextOutput("It may have been written.")]);
        await using var world = await RunWorld.Create(postgres, script, tools);
        await world.Grant("test.write", GrantEffect.Allow);
        var first = world.StartHost();
        var runId = await world.Post(await world.NewThread(), "Write the file");
        await tools.Paused.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);
        var deadWorker = first.WorkerId;

        await first.Kill();
        world.StartHost();
        await world.ExpireLeaseOf(deadWorker, runId);
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        tools.Count("test.write").Should().Be(1, "a tool that may have side effects is never repeated silently");
        script.Requests[1].Should().Contain(new SeenMessage("tool", "c1 = \"interrupted, outcome unknown\""));
        (await world.ReadToolCalls(runId)).Should().ContainSingle(call => call.Status == ToolCallStatus.Interrupted);
        var events = await world.ReadEvents(runId);
        events.Where(stored => stored.Type == RunEventTypes.ToolCompleted).Select(RunWorld.Data<ToolCompleted>)
            .Should().ContainSingle().Which.Outcome.Should().Be("interrupted");
        events.Should().NotContain(stored => stored.Type == RunEventTypes.StepDiscarded, "the model call that asked for the tool had finished");
    }

    [Fact]
    public async Task Killing_during_a_read_only_tool_runs_the_call_again()
    {
        var tools = new TestTools().AddPausingOnce("test.lookup", ToolSensitivity.Read, """{"answer":42}""");
        var script = new ScriptedModel([new ToolCallOutput("c1", "test_lookup")], [new TextOutput("It is 42.")]);
        await using var world = await RunWorld.Create(postgres, script, tools);
        var first = world.StartHost();
        var runId = await world.Post(await world.NewThread(), "Look it up");
        await tools.Paused.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);
        var deadWorker = first.WorkerId;

        await first.Kill();
        world.StartHost();
        await world.ExpireLeaseOf(deadWorker, runId);
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        tools.Count("test.lookup").Should().Be(2, "a read-only tool is retried");
        script.Requests.Should().HaveCount(2, "the model call that asked for the tool is not repeated");
        script.Requests[1].Should().Contain(new SeenMessage("tool", """c1 = {"answer":42}"""));
        (await world.ReadToolCalls(runId)).Should().ContainSingle(call => call.Status == ToolCallStatus.Completed);
        var events = await world.ReadEvents(runId);
        events.Count(stored => stored.Type == RunEventTypes.ToolStarted).Should().Be(2);
        events.Where(stored => stored.Type == RunEventTypes.ToolCompleted).Select(RunWorld.Data<ToolCompleted>)
            .Should().ContainSingle().Which.Outcome.Should().Be("completed");
    }

    [Fact]
    public async Task An_approved_read_only_call_cut_off_by_a_kill_runs_again_without_asking_a_second_time()
    {
        var tools = new TestTools().AddPausingOnce("test.lookup", ToolSensitivity.Read, """{"answer":42}""").RequirePerson("test.lookup");
        var script = new ScriptedModel([new ToolCallOutput("c1", "test_lookup")], [new TextOutput("It is 42.")]);
        await using var world = await RunWorld.Create(postgres, script, tools);
        await world.GrantTo(world.BotId, "test.lookup", GrantEffect.Ask);
        var first = world.StartHost();
        var runId = await world.Post(await world.NewThread(), "Look it up");
        await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Failed, RunStatus.Completed);
        var call = (await world.ReadToolCalls(runId)).Single(found => found.Status == ToolCallStatus.PendingApproval);

        await world.Decide(call.Id, approved: true);
        await tools.Paused.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);
        var deadWorker = first.WorkerId;
        await first.Kill();
        world.StartHost();
        await world.ExpireLeaseOf(deadWorker, runId);
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed, RunStatus.Waiting);

        run.Status.Should().Be(RunStatus.Completed, "the person's yes still holds for the call it was given to");
        tools.Count("test.lookup").Should().Be(2, "the start the kill cut off, and the one run that finished");
        script.Requests[1].Should().Contain(new SeenMessage("tool", """c1 = {"answer":42}"""));
        (await world.ReadToolCalls(runId)).Should().ContainSingle(row => row.Status == ToolCallStatus.Completed);
        var events = await world.ReadEvents(runId);
        events.Count(stored => stored.Type == RunEventTypes.ToolApprovalRequested).Should().Be(1, "nobody is asked a second time");
        events.Where(stored => stored.Type == RunEventTypes.ToolCompleted).Select(RunWorld.Data<ToolCompleted>)
            .Should().ContainSingle().Which.Outcome.Should().Be("completed");
    }

    [Fact]
    public async Task A_run_taken_over_three_times_fails_with_lease_lost()
    {
        var script = new ScriptedModel([new PauseOutput()], [new PauseOutput()], [new PauseOutput()], [new TextOutput("Never said.")]);
        await using var world = await RunWorld.Create(postgres, script);
        var runId = await world.Post(await world.NewThread(), "Hang");

        for (var attempt = 0; attempt < 3; attempt++)
        {
            var host = world.StartHost();
            var worker = host.WorkerId;
            var watch = Stopwatch.StartNew();

            while (script.Requests.Count <= attempt)
            {
                (watch.Elapsed < TimeSpan.FromSeconds(30)).Should().BeTrue("the host should reach its model call");
                await Task.Delay(25, RunWorld.Token);
            }

            await host.Kill();
            await world.Read(db => db.Database.ExecuteSqlAsync(
                $"UPDATE runs SET lease_expires_at = now() - interval '1 second' WHERE id = {runId} AND lease_owner = {worker}",
                RunWorld.Token));
        }

        world.StartHost();
        var run = await world.WaitForStatus(runId, RunStatus.Failed, RunStatus.Completed);

        run.Status.Should().Be(RunStatus.Failed);
        run.StatusReason.Should().Be(RunReasons.LeaseLost);
        run.Attempt.Should().Be(3);
        script.Requests.Should().HaveCount(3, "the fourth host does not start the run again");
        (await world.ReadEvents(runId))[^1].Type.Should().Be(RunEventTypes.RunFailed);
    }

    [Fact]
    public async Task A_server_that_stops_gracefully_releases_its_run_and_the_next_one_takes_it_over_at_once()
    {
        var script = new ScriptedModel([new TextOutput("Partial "), new PauseOutput()], [new TextOutput("Whole.")]);
        await using var world = await RunWorld.Create(postgres, script);
        var first = world.StartHost();
        var threadId = await world.NewThread();
        var runId = await world.Post(threadId, "Go");
        await script.Paused.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);
        await world.WaitForEvent(runId, stored => stored.Type == RunEventTypes.MessageDelta);

        await first.DisposeAsync();
        world.StartHost();
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, "no lease had to be expired by hand: the stopping server released it");
        RunWorld.Summaries(await world.ReadMessages(threadId)).Should().Equal("user: Go", "assistant: Whole.");
        (await world.ReadEvents(runId)).Should().Contain(stored => stored.Type == RunEventTypes.StepDiscarded);
    }

    #endregion

    #region Cancel

    [Fact]
    public async Task Cancel_during_streaming_stops_the_run_within_two_seconds_and_writes_run_cancelled()
    {
        var script = new ScriptedModel([new TextOutput("Once upon"), new PauseOutput()]);
        await using var world = await RunWorld.Create(postgres, script);
        world.StartHost(options => options.WatchInterval = TimeSpan.FromSeconds(1));
        var other = world.StartHost(options => options.Workers = 0);
        var threadId = await world.NewThread();
        var runId = await world.Post(threadId, "Tell a long story");
        await script.Paused.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

        // Through another server: the worker learns of it from the run row, with nothing in memory to tell it.
        var watch = Stopwatch.StartNew();
        (await world.Cancel(runId, other)).Outcome.Should().Be(CancelOutcome.Requested);
        var run = await world.WaitForStatus(runId, RunStatus.Cancelled, RunStatus.Completed, RunStatus.Failed);
        watch.Stop();

        run.Status.Should().Be(RunStatus.Cancelled);
        run.StatusReason.Should().Be(RunReasons.CancelledByUser);
        watch.Elapsed.Should().BeLessThan(TimeSpan.FromSeconds(2));
        script.Requests.Should().HaveCount(1);
        var events = await world.ReadEvents(runId);
        events.TakeLast(2).Select(stored => stored.Type).Should().Equal(RunEventTypes.StepDiscarded, RunEventTypes.RunCancelled);
        RunWorld.Summaries(await world.ReadMessages(threadId)).Should().Equal("user: Tell a long story");
    }

    [Fact]
    public async Task Cancel_on_the_server_that_runs_it_stops_the_run_at_once()
    {
        var script = new ScriptedModel([new TextOutput("Once upon"), new PauseOutput()]);
        await using var world = await RunWorld.Create(postgres, script);
        var host = world.StartHost(options => options.WatchInterval = TimeSpan.FromMinutes(5));
        var runId = await world.Post(await world.NewThread(), "Tell a long story");
        await script.Paused.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

        await world.Cancel(runId, host);
        var run = await world.WaitForStatus(runId, RunStatus.Cancelled, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Cancelled, "the in-process signal reached the run long before its watch interval");
    }

    [Fact]
    public async Task A_queued_run_is_cancelled_directly_and_never_starts()
    {
        var script = new ScriptedModel([new TextOutput("Never said.")]);
        await using var world = await RunWorld.Create(postgres, script);
        var idle = world.StartHost(options => options.Workers = 0);
        var runId = await world.Post(await world.NewThread(), "Wait in line");

        var cancel = await world.Cancel(runId, idle);

        cancel.Run!.Status.Should().Be(RunStatus.Cancelled);
        (await world.ReadEvents(runId)).Select(stored => stored.Type).Should().Equal(RunEventTypes.RunQueued, RunEventTypes.RunCancelled);
        world.StartHost();
        await Task.Delay(500, RunWorld.Token);
        script.Requests.Should().BeEmpty();
    }

    [Fact]
    public async Task A_message_sent_while_a_stop_is_on_its_way_waits_and_starts_a_run_of_its_own()
    {
        var script = new ScriptedModel([new PauseOutput()], [new TextOutput("Here are the cards.")]);
        await using var world = await RunWorld.Create(postgres, script);
        world.StartHost(options => options.WatchInterval = TimeSpan.FromSeconds(2));
        var other = world.StartHost(options => options.Workers = 0);
        var threadId = await world.NewThread();
        var stopped = await world.Post(threadId, "hold this run");
        await script.Paused.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

        // Through another server, so the worker learns of the stop only at its next look and the message lands first.
        (await world.Cancel(stopped, other)).Run!.Status.Should().Be(RunStatus.Running);
        var sent = await world.PostRaw(threadId, "Show the sample cards.", other, steer: true);

        sent.Problem.Should().Be(PostProblem.None, sent.Detail);
        sent.Run!.Id.Should().Be(stopped, "the stop has not ended the run yet");
        await AnsweredByARunOfItsOwn(world, threadId, stopped, sent.Message!.Id);
    }

    [Fact]
    public async Task A_message_sent_the_moment_a_run_is_stopped_starts_a_run_of_its_own()
    {
        var script = new ScriptedModel([new PauseOutput()], [new TextOutput("Here are the cards.")]);
        await using var world = await RunWorld.Create(postgres, script);
        var host = world.StartHost();
        var threadId = await world.NewThread();
        var stopped = await world.Post(threadId, "hold this run");
        await script.Paused.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

        // No wait between the stop and the message: it arrives before or after the run is marked stopped.
        await world.Cancel(stopped, host);
        var sent = await world.PostRaw(threadId, "Show the sample cards.", host, steer: true);

        sent.Problem.Should().Be(PostProblem.None, sent.Detail);
        await AnsweredByARunOfItsOwn(world, threadId, stopped, sent.Message!.Id);
    }

    [Fact]
    public async Task A_run_stopped_before_it_asked_the_model_leaves_the_next_message_its_answer()
    {
        var script = new ScriptedModel([new TextOutput("Here are the cards.")]);
        await using var world = await RunWorld.Create(postgres, script);
        var idle = world.StartHost(options => options.Workers = 0);
        var threadId = await world.NewThread();
        var stopped = await world.Post(threadId, "hold this run", idle);

        await world.Cancel(stopped, idle);
        var sent = await world.PostRaw(threadId, "Show the sample cards.", idle, steer: true);
        world.StartHost();

        sent.Run!.Id.Should().NotBe(stopped, "the stopped run had ended, so the message started the next one");
        await AnsweredByARunOfItsOwn(world, threadId, stopped, sent.Message!.Id);
        script.Requests.Should().ContainSingle("the stopped run never asked the model anything");
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task Stopping_a_run_started_from_the_queue_leaves_the_next_message_its_own_run(bool claimed)
    {
        var script = new ScriptedModel([new TextOutput("Here are the cards.")]);
        await using var world = await RunWorld.Create(postgres, script);
        var idle = world.IdleHost();
        var threadId = await world.NewThread();
        var first = await world.Post(threadId, "first run", idle);
        var waiting = await world.PostRaw(threadId, "hold this run", idle, steer: false);
        waiting.Message!.Position.Should().BeNull();
        (await world.Cancel(first, idle)).Run!.Status.Should().Be(RunStatus.Cancelled);
        var stopped = (await world.ReadRuns(threadId)).Single(run => run.Id != first);
        stopped.TriggerMessageId.Should().Be(waiting.Message.Id);

        MessagePost sent;
        if (claimed)
        {
            var lease = (await idle.Services.GetRequiredService<RunScopes>().WithoutTenant(
                services => services.GetRequiredService<RunRepository>().Claim(idle.WorkerId, 1, RunWorld.Token),
                RunWorld.Token)).Single();
            lease.RunId.Should().Be(stopped.Id);
            (await world.Cancel(stopped.Id, idle)).Run!.Status.Should().Be(RunStatus.Running);
            sent = await world.PostRaw(threadId, "Show the sample cards.", idle, steer: true);
            await idle.Services.GetRequiredService<RunExecutor>().Execute(lease, idle.WorkerId, RunWorld.Token);
        }
        else
        {
            sent = await world.PostRaw(threadId, "Show the sample cards.", idle, steer: true);
            (await world.Cancel(stopped.Id, idle)).Run!.Status.Should().Be(RunStatus.Cancelled);
        }

        sent.Run!.Id.Should().Be(stopped.Id);
        (await world.ReadRun(stopped.Id)).Status.Should().Be(RunStatus.Cancelled);
        (await world.ReadEvents(stopped.Id)).Should().ContainSingle(stored => stored.Type == RunEventTypes.RunCancelled);
        script.Requests.Should().BeEmpty();
        var next = (await world.ReadRuns(threadId)).Should().ContainSingle(run => run.Status == RunStatus.Queued)
            .Which;
        next.TriggerMessageId.Should().Be(sent.Message!.Id);
        if (claimed)
        {
            sent.Message.Steers.Should().BeFalse("the stop was already requested when the message was sent");
        }

        world.StartHost();

        (await world.WaitForStatus(next.Id, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        RunWorld.Summaries(await world.ReadMessages(threadId))
            .Should().Equal("user: first run", "user: hold this run", "user: Show the sample cards.",
                "assistant: Here are the cards.");
        script.Requests.Should().ContainSingle();
    }

    #endregion

    #region One Run Per Thread

    [Fact]
    public async Task A_thread_runs_one_root_run_at_a_time_and_a_message_sent_meanwhile_is_kept_for_the_next()
    {
        var script = new ScriptedModel([new PauseOutput()], [new TextOutput("Second answer.")]);
        await using var world = await RunWorld.Create(postgres, script);
        var host = world.StartHost();
        var threadId = await world.NewThread();
        var first = await world.Post(threadId, "First");
        await script.Paused.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

        var early = await world.PostRaw(threadId, "Second, while the first is answered", steer: false);

        early.Problem.Should().Be(PostProblem.None, "a message is never refused for arriving while the bot works");
        early.Run!.Id.Should().Be(first, "the thread still has one run, and it is the first");
        early.Message!.Position.Should().BeNull("the message is stored, and is not part of the conversation yet");
        (await world.ReadRuns(threadId)).Should().ContainSingle();
        await world.Cancel(first, host);
        await world.WaitForStatus(first, RunStatus.Cancelled);
        var runs = await world.ReadRuns(threadId);
        runs.Should().HaveCount(2, "the run that ended queued the run for the message that was waiting");
        (await world.WaitForStatus(runs[1].Id, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        RunWorld.Summaries(await world.ReadMessages(threadId))
            .Should().Equal("user: First", "user: Second, while the first is answered", "assistant: Second answer.");
    }

    [Fact]
    public async Task A_queued_runs_message_is_placed_after_a_concurrent_thread_write()
    {
        var script = new ScriptedModel([new TextOutput("Answer.")]);
        await using var world = await RunWorld.Create(postgres, script);
        var idle = world.IdleHost();
        var threadId = await world.NewThread();
        var first = await world.Post(threadId, "First.", idle);
        await world.PostRaw(threadId, "Next.", idle, steer: false);
        await world.Cancel(first, idle);
        var queued = (await world.ReadRuns(threadId)).Single(run => run.Id != first);
        var threadLocked = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var append = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var modelCalled = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        world.Model.BeforeCall = _ =>
        {
            modelCalled.TrySetResult();
            return Task.CompletedTask;
        };
        var writing = world.Transact(async services =>
        {
            var threads = services.GetRequiredService<ThreadRepository>();
            var thread = await threads.GetThreadForFileChange(threadId, RunWorld.Token);
            threadLocked.SetResult();
            await append.Task.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);
            var note = new Message
            {
                Role = MessageRole.Assistant,
                AuthorBotId = world.BotId,
                Parts = [new TextPart("A note arrived.")],
            };
            await services.GetRequiredService<MessageRepository>().AppendMessages(thread!, [note], RunWorld.Token);
            return true;
        });
        await threadLocked.Task.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

        using var checking = CancellationTokenSource.CreateLinkedTokenSource(RunWorld.Token);
        world.StartHost();
        var blocked = world.WaitForLockWait(checking.Token);
        try
        {
            (await Task.WhenAny(blocked, modelCalled.Task)).Should().Be(blocked);
            await blocked;
        }
        finally
        {
            await checking.CancelAsync();
            append.TrySetResult();
            await writing;
            await blocked.ConfigureAwait(ConfigureAwaitOptions.SuppressThrowing | ConfigureAwaitOptions.ContinueOnCapturedContext);
        }

        (await world.WaitForStatus(queued.Id, RunStatus.Completed, RunStatus.Failed)).Status
            .Should().Be(RunStatus.Completed);
        RunWorld.Summaries(await world.ReadMessages(threadId))
            .Should().Equal("user: First.", "assistant: A note arrived.", "user: Next.", "assistant: Answer.");
    }

    [Fact]
    public async Task A_repaired_tool_result_is_placed_after_a_concurrent_handoff_note()
    {
        var firstPaused = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var again = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var releaseTool = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var started = 0;
        var tools = new TestTools().Add("test.lookup", ToolSensitivity.Read, async (_, cancellationToken) =>
        {
            if (Interlocked.Increment(ref started) == 1)
            {
                firstPaused.TrySetResult();
                await Task.Delay(Timeout.Infinite, cancellationToken);
            }

            again.TrySetResult();
            await releaseTool.Task.WaitAsync(cancellationToken);
            return JsonElement.Parse("""{"answer":42}""");
        });
        var script = new ScriptedModel([new ToolCallOutput("c1", "test_lookup")], [new TextOutput("It is 42.")]);
        await using var world = await RunWorld.Create(postgres, script, tools);
        var first = world.StartHost();
        var threadId = await world.NewThread();
        var runId = await world.Post(threadId, "Look it up");
        await firstPaused.Task.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);
        var deadWorker = first.WorkerId;
        await first.Kill();

        var modelCalled = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        world.Model.BeforeCall = _ =>
        {
            modelCalled.TrySetResult();
            return Task.CompletedTask;
        };
        world.StartHost();
        await world.ExpireLeaseOf(deadWorker, runId);
        await again.Task.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

        var append = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var writing = world.Transact(async services =>
        {
            var thread = await services.GetRequiredService<ThreadRepository>()
                .GetThreadForFileChange(threadId, RunWorld.Token);
            releaseTool.TrySetResult();
            await append.Task.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);
            var note = new Message
            {
                Role = MessageRole.Assistant,
                AuthorBotId = world.BotId,
                Parts =
                [
                    new HandoffPart(
                        Guid.CreateVersion7(),
                        world.BotId,
                        "Helper",
                        world.BotId,
                        threadId,
                        "A task",
                        HandoffOutcome.Done,
                        "Done"),
                ],
            };
            await services.GetRequiredService<MessageRepository>().AppendMessages(thread!, [note], RunWorld.Token);
            return true;
        });

        using var checking = CancellationTokenSource.CreateLinkedTokenSource(RunWorld.Token);
        var blocked = world.WaitForLockWait(checking.Token);
        try
        {
            (await Task.WhenAny(blocked, modelCalled.Task)).Should().Be(blocked);
            await blocked;
        }
        finally
        {
            await checking.CancelAsync();
            append.TrySetResult();
            releaseTool.TrySetResult();
            await writing;
            await blocked.ConfigureAwait(ConfigureAwaitOptions.SuppressThrowing | ConfigureAwaitOptions.ContinueOnCapturedContext);
        }

        (await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        RunWorld.Summaries(await world.ReadMessages(threadId)).Should().Equal(
            "user: Look it up",
            "assistant: call c1 test_lookup",
            "assistant: HandoffPart",
            """tool: result c1 {"answer":42}""",
            "assistant: It is 42.");
    }

    #endregion

    #region Events

    [Fact]
    public async Task Events_are_gapless_and_in_commit_order_with_several_runs_writing_at_once()
    {
        const int Runs = 6;
        IReadOnlyList<ModelOutput>[] turns =
        [
            .. Enumerable.Range(0, Runs).Select(_ => (IReadOnlyList<ModelOutput>)
                [.. Enumerable.Range(0, 40).Select(chunk => new TextOutput($"chunk {chunk} {new string('x', 300)} "))]),
        ];
        var script = new ScriptedModel(turns);
        await using var world = await RunWorld.Create(postgres, script);
        var host = world.StartHost();
        var hub = host.Services.GetRequiredService<RunEventHub>();
        List<Guid> threads = [];

        for (var index = 0; index < Runs; index++)
        {
            threads.Add(await world.NewThread());
        }

        // Each run is watched live from before it exists, the way a client that reconnects at once would watch it.
        var posted = await Task.WhenAll(threads.Select(async threadId =>
        {
            var post = await world.PostRaw(threadId, "Write a lot", host);
            return post.Run!.Id;
        }));
        var live = posted.ToDictionary(runId => runId, runId => hub.Subscribe(runId));

        foreach (var runId in posted)
        {
            (await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        }

        foreach (var runId in posted)
        {
            var events = await world.ReadEvents(runId);
            events.Select(stored => stored.Seq).Should().Equal(Enumerable.Range(1, events.Count).Select(number => (long)number), "the sequence of each root run is gapless");
            events.Select(stored => stored.CreatedAt).Should().BeInAscendingOrder("a later number was committed after an earlier one");
            events.Count(stored => stored.Type == RunEventTypes.MessageDelta).Should().BeGreaterThan(1, "the output was long enough for several chunks");
            events.Where(stored => stored.Type == RunEventTypes.MessageDelta).Select(RunWorld.Data<MessageDelta>)
                .Should().OnlyContain(delta => delta.Text.Length < 512 + 320, "a chunk is flushed once it reaches the size limit");

            List<RunEventResponse> seen = [];

            while (live[runId].Events.TryRead(out var published))
            {
                seen.Add(published);
            }

            seen.Should().NotBeEmpty();
            seen.Select(published => published.Seq).Should().BeInAscendingOrder("live subscribers get events in the order they committed");
            seen.Select(published => (published.Seq, published.Type, published.Data, published.CreatedAt)).Should().Equal(
                events.Where(stored => stored.Seq >= seen[0].Seq).Select(stored => (stored.Seq, stored.Type, stored.Data, stored.CreatedAt)),
                "live and replay are the same bytes");
            live[runId].Dispose();
        }
    }

    #endregion

    #region Grants

    [Fact]
    public async Task A_tool_with_no_grant_is_not_in_the_tool_list_sent_to_the_model()
    {
        var tools = new TestTools().Add("test.lookup", ToolSensitivity.Read).Add("test.write", ToolSensitivity.Write);
        var script = new ScriptedModel([new ToolCallOutput("c1", "test_write")], [new TextOutput("I cannot.")]);
        await using var world = await RunWorld.Create(postgres, script, tools);
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Write it anyway");
        await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        var automationTools = AutomationTools.AllowedByDefault.Concat(AutomationTools.AskedByDefault)
            .Select(BuiltinTool.ModelName);
        world.Model.ToolsOffered[0].Should().BeEquivalentTo(
            ["test_lookup", "time_now", "conversation_show", "conversation_reply_to", "crew_list", "crew_add", "crew_change", "crew_remove",
                "plan_read", "plan_update", "conversation_read", "conversation_search", LookupTools.ReadResultName, .. automationTools],
            "only the granted tools are sent to the model: the read-only test tool, and the tools a new bot at the top starts with");
        tools.Count("test.write").Should().Be(0, "a tool the model was never given does not run when the model names it anyway");
    }

    [Fact]
    public async Task A_denied_builtin_tool_is_not_in_the_tool_list_sent_to_the_model()
    {
        const string Card = """{"kind":"replies","title":"Next step","replies":["Yes","No"]}""";
        var script = new ScriptedModel(
            [new ToolCallOutput("card", "conversation_show", Card)],
            [new TextOutput("I cannot show that card.")]);
        await using var world = await RunWorld.Create(postgres, script);
        await world.Grant("conversation.show", GrantEffect.Deny);
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Show a card");
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        world.Model.ToolsOffered[0].Should().NotContain("conversation_show");
        (await world.ReadToolCalls(runId)).Should().BeEmpty();
    }

    [Fact]
    public async Task A_call_to_a_tool_whose_grant_is_gone_is_refused_at_the_gate()
    {
        var tools = new TestTools().Add("test.write", ToolSensitivity.Write);
        var script = new ScriptedModel([new ToolCallOutput("c1", "test_write")], [new TextOutput("I was not allowed.")]);
        await using var world = await RunWorld.Create(postgres, script, tools);
        await world.Grant("test.write", GrantEffect.Allow);

        // The grant is there when the run assembles its tools and gone when the model makes the call.
        world.Model.BeforeCall = call => call == 0 ? world.Revoke("test.write") : Task.CompletedTask;
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Write it");
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        world.Model.ToolsOffered[0].Should().Contain("test_write", "the tool was granted when the run started");
        tools.Count("test.write").Should().Be(0, "the gate reads the grant again when the call is made");
        script.Requests[1].Should().Contain(message => message.Role == "tool" && message.Summary.Contains("no grant", StringComparison.Ordinal));
        (await world.ReadToolCalls(runId)).Should().ContainSingle(call => call.Status == ToolCallStatus.Failed && call.IsError);
        (await world.ReadMessages(run.ThreadId)).SelectMany(message => message.Parts).OfType<ToolResultPart>()
            .Should().ContainSingle().Which.IsError.Should().BeTrue();
        (await world.ReadEvents(runId)).Where(stored => stored.Type == RunEventTypes.ToolCompleted).Select(RunWorld.Data<ToolCompleted>)
            .Should().ContainSingle().Which.Outcome.Should().Be("refused");
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task A_tool_granted_as_ask_is_refused_without_interrupting_either_chat(bool main)
    {
        var tools = new TestTools().Add("test.write", ToolSensitivity.Write);
        var script = new ScriptedModel([new ToolCallOutput("c1", "test_write")], [new TextOutput("The write was skipped.")]);
        await using var world = await RunWorld.Create(postgres, script, tools);
        await world.Grant("test.write", GrantEffect.Ask);
        world.StartHost();

        var threadId = await (main ? world.NewMainThread() : world.NewThread());
        var runId = await world.Post(threadId, "Write it");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        tools.Count("test.write").Should().Be(0);
        (await world.ReadToolCalls(runId)).Should().ContainSingle(call => call.Status == ToolCallStatus.Failed && call.IsError);
        var events = await world.ReadEvents(runId);
        events.Should().NotContain(stored => stored.Type == RunEventTypes.ToolApprovalRequested || stored.Type == RunEventTypes.RunWaiting);
        script.Requests[1].Should().Contain(message => message.Role == "tool" && message.Summary.Contains("permission"));
    }

    #endregion

    #region Limits And Failures

    [Fact]
    public async Task Run_has_no_model_call_limit_by_default()
    {
        var tools = new TestTools().Add("test.lookup", ToolSensitivity.Read);
        var turns = Enumerable.Range(1, 60)
            .Select(index => (IReadOnlyList<ModelOutput>)[new ToolCallOutput($"call-{index}", "test_lookup")])
            .Append((IReadOnlyList<ModelOutput>)[new TextOutput("Done.")]);
        var script = new ScriptedModel([.. turns]);
        await using var world = await RunWorld.Create(postgres, script, tools);
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Keep working");
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        script.Requests.Should().HaveCount(61);
    }

    [Fact]
    public async Task A_run_that_reaches_the_step_limit_fails_with_step_limit()
    {
        var tools = new TestTools().Add("test.lookup", ToolSensitivity.Read);
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "test_lookup")],
            [new ToolCallOutput("c2", "test_lookup")],
            [new ToolCallOutput("c3", "test_lookup")]);
        await using var world = await RunWorld.Create(postgres, script, tools);
        await world.SetSpaceSettings(new SpaceSettings { MaxStepsPerRun = 2 });
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Loop");
        var run = await world.WaitForStatus(runId, RunStatus.Failed, RunStatus.Completed);

        run.Status.Should().Be(RunStatus.Failed);
        run.StatusReason.Should().Be(RunReasons.StepLimit);
        run.Error!.Message.Should().Contain("2 model calls");
        script.Requests.Should().HaveCount(2, "the third model call is never made");
        (await world.ReadEvents(runId))[^1].Type.Should().Be(RunEventTypes.RunFailed);
    }

    [Fact]
    public async Task A_limit_the_space_does_not_let_bots_change_holds_a_bot_made_before_it_was_set()
    {
        var tools = new TestTools().Add("test.lookup", ToolSensitivity.Read);
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "test_lookup")],
            [new ToolCallOutput("c2", "test_lookup")],
            [new ToolCallOutput("c3", "test_lookup")]);
        await using var world = await RunWorld.Create(postgres, script, tools);
        await world.SetRunLimits(new RunLimits { MaxSteps = 50 });
        await world.SetSpaceSettings(new SpaceSettings { BotDefaults = new BotDefaults { MaxSteps = 2, LimitsChangeable = false } });
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Loop");
        var run = await world.WaitForStatus(runId, RunStatus.Failed, RunStatus.Completed);

        run.Status.Should().Be(RunStatus.Failed);
        run.StatusReason.Should().Be(RunReasons.StepLimit);
        script.Requests.Should().HaveCount(2, "the bot's own 50 is looser than the space lets bots be");
    }

    [Fact]
    public async Task A_run_with_missing_or_zero_token_usage_still_stops_at_a_safety_bound()
    {
        var tools = new TestTools().Add("test.lookup", ToolSensitivity.Read);
        var turns = Enumerable.Range(1, 200)
            .Select(index => (IReadOnlyList<ModelOutput>)[new ToolCallOutput($"call-{index}", "test_lookup")])
            .ToArray();
        var script = new ScriptedModel([.. turns]);
        await using var world = await RunWorld.Create(postgres, script, tools);
        world.Model.UsagePerCall = new ModelTokenUsage(null, null, null);
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Loop");
        var run = await world.WaitForStatusWithin(runId, TimeSpan.FromMinutes(2), RunStatus.Failed, RunStatus.Completed);

        run.Status.Should().Be(RunStatus.Failed, run.Error?.Message);
        run.StatusReason.Should().Be(RunReasons.UnmeteredCallLimit);
        run.Error.Should().Match<RunError>(error =>
            error.Code == RunReasons.UnmeteredCallLimit
            && error.Limit == new RunErrorLimit(FailureLimits.UnmeteredModelCalls, 200, 200));
        run.Error!.Message.Should().Contain("200 model calls that reported no token use");
        script.Requests.Should().HaveCount(200, "the 201st model call is never made");
    }

    [Fact]
    public async Task A_run_that_reports_usage_is_not_counted_as_unmetered()
    {
        var tools = new TestTools().Add("test.lookup", ToolSensitivity.Read);
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "test_lookup")],
            [new ToolCallOutput("c2", "test_lookup")],
            [new TextOutput("Finished.")]);
        await using var world = await RunWorld.Create(postgres, script, tools);
        await world.SetSpaceSettings(new SpaceSettings { MaxUnmeteredModelCallsPerRun = 2 });
        world.StartHost();

        var run = await world.WaitForStatus(await world.Post(await world.NewThread(), "Loop"), RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        script.Requests.Should().HaveCount(3, "calls that report tokens are outside the unmetered count");
    }

    [Fact]
    public async Task The_unmetered_call_bound_counts_calls_made_before_an_approval_wait()
    {
        var tools = new TestTools()
            .Add("test.ask", ToolSensitivity.Write)
            .Add("test.write", ToolSensitivity.Read).RequirePerson("test.ask");
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "test_ask")],
            [new ToolCallOutput("c2", "test_write")],
            [new ToolCallOutput("c3", "test_write")],
            [new TextOutput("Never reached.")]);
        await using var world = await RunWorld.Create(postgres, script, tools);
        world.Model.UsagePerCall = new ModelTokenUsage(0, 0, 0);
        await world.SetSpaceSettings(new SpaceSettings { MaxUnmeteredModelCallsPerRun = 3 });
        await world.Grant("test.ask", GrantEffect.Ask);
        world.StartHost();
        var threadId = await world.NewThread();

        var runId = await world.Post(threadId, "Write it");
        await world.WaitForStatus(runId, RunStatus.Waiting);
        var call = (await world.ReadToolCalls(runId)).Single();
        (await world.Decide(call.Id, approved: true)).Outcome.Should().Be(DecisionOutcome.Recorded);
        var run = await world.WaitForStatusWithin(runId, TimeSpan.FromMinutes(2), RunStatus.Failed, RunStatus.Completed);

        run.Status.Should().Be(RunStatus.Failed, run.Error?.Message);
        run.StatusReason.Should().Be(RunReasons.UnmeteredCallLimit);
        run.Error!.Limit.Should().Be(new RunErrorLimit(FailureLimits.UnmeteredModelCalls, 3, 3));
        script.Requests.Should().HaveCount(3, "the fourth model call is refused after the wait");
    }

    [Fact]
    public async Task A_tool_model_call_that_reports_no_token_use_counts_toward_the_unmetered_bound()
    {
        var readerConnection = Guid.Empty;
        var tools = new TestTools().AddWithCall("test.reader", ToolSensitivity.Read, async (call, _) =>
        {
            for (var index = 1; index <= 4; index++)
            {
                try
                {
                    await call.BeginModelCall();
                    await call.RecordModelUsage(new ToolModelUsage(readerConnection, "reader", new ModelPricing(), index is 2 ? 5 : 0, 0)
                    {
                        HasTokenUsage = index is not 2,
                    });
                }
                catch (BuiltinToolException error) when (error.Message.Contains("no token use", StringComparison.Ordinal))
                {
                    return JsonSerializer.SerializeToElement(new { refused = true, reason = error.Message });
                }
            }

            return JsonSerializer.SerializeToElement(new { refused = false, reason = string.Empty });
        });
        var script = new ScriptedModel([new ToolCallOutput("c1", "test_reader")], [new TextOutput("Done.")]);
        await using var world = await RunWorld.Create(postgres, script, tools);
        readerConnection = world.ConnectionId;
        await world.SetSpaceSettings(new SpaceSettings { MaxUnmeteredModelCallsPerRun = 2 });
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Read it");
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);
        var tool = (await world.ReadToolCalls(runId)).Single();

        run.Status.Should().Be(RunStatus.Failed, run.Error?.Message);
        run.StatusReason.Should().Be(RunReasons.UnmeteredCallLimit);
        tool.Result!.Value.GetProperty("refused").GetBoolean().Should().BeTrue("the fourth tool model call is refused after two unmetered ones");
        tool.Result.Value.GetProperty("reason").GetString().Should().Contain("no token use");
    }

    [Fact]
    public async Task A_run_with_no_token_limit_continues_past_five_million_tokens()
    {
        var tools = new TestTools().Add("test.lookup", ToolSensitivity.Read);
        var script = new ScriptedModel([new ToolCallOutput("c1", "test_lookup")], [new TextOutput("Finished.")]);
        await using var world = await RunWorld.Create(postgres, script, tools);
        world.Model.UsagePerCall = new ModelTokenUsage(4_999_999, 1, 5_000_000);
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Continue");
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed);
        run.Usage.InputTokens.Should().Be(4_999_999L * 2);
        script.Requests.Should().HaveCount(2);
    }

    [Fact]
    public async Task A_run_that_has_used_its_tokens_fails_with_token_limit_before_the_next_model_call()
    {
        var tools = new TestTools().Add("test.lookup", ToolSensitivity.Read);
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "test_lookup")],
            [new ToolCallOutput("c2", "test_lookup")],
            [new TextOutput("Never reached.")]);
        await using var world = await RunWorld.Create(postgres, script, tools);

        // One scripted model call reads 10 tokens and writes 5. The first call leaves the run under 20, the second takes it past.
        await world.SetSpaceSettings(new SpaceSettings { MaxTokensPerRun = 20 });
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Loop");
        var run = await world.WaitForStatus(runId, RunStatus.Failed, RunStatus.Completed);

        run.Status.Should().Be(RunStatus.Failed);
        run.StatusReason.Should().Be(RunReasons.TokenLimit);
        run.Error.Should().Match<RunError>(error => error.Code == RunReasons.TokenLimit && error.Message.Contains("30 tokens") && error.Message.Contains("may use 20"));
        run.Usage.Should().Be(new RunUsage { InputTokens = 20, OutputTokens = 10, Cost = 80m }, "the call that took it past the limit is paid for and recorded");
        script.Requests.Should().HaveCount(2, "the third model call is never made");
    }

    [Fact]
    public async Task Space_or_bot_model_call_limit_still_stops_the_run()
    {
        var tools = new TestTools().Add("test.lookup", ToolSensitivity.Read);
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "test_lookup")],
            [new ToolCallOutput("c2", "test_lookup")],
            [new ToolCallOutput("c3", "test_lookup")],
            [new ToolCallOutput("c4", "test_lookup")]);
        await using var world = await RunWorld.Create(postgres, script, tools);
        await world.SetSpaceSettings(new SpaceSettings { MaxStepsPerRun = 3 });
        await world.SetRunLimits(new RunLimits { MaxSteps = 1 });
        world.StartHost();

        var lowered = await world.WaitForStatus(await world.Post(await world.NewThread(), "Loop"), RunStatus.Failed, RunStatus.Completed);
        lowered.StatusReason.Should().Be(RunReasons.StepLimit);
        script.Requests.Should().HaveCount(1, "the bot's own limit is one model call");

        await world.SetRunLimits(new RunLimits { MaxSteps = 100 });
        var capped = await world.WaitForStatus(await world.Post(await world.NewThread(), "Loop again"), RunStatus.Failed, RunStatus.Completed);
        capped.StatusReason.Should().Be(RunReasons.StepLimit);
        script.Requests.Should().HaveCount(4, "the space allows three model calls, whatever the bot asks for");
    }

    [Fact]
    public async Task A_provider_failure_fails_the_run_with_the_providers_reason_in_plain_words()
    {
        var script = new ScriptedModel([new TextOutput("Never said.")]);
        await using var world = await RunWorld.Create(postgres, script);
        world.Model.FailNext = ModelProviderException.FromStatus(402);
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Hello");
        var run = await world.WaitForStatus(runId, RunStatus.Failed, RunStatus.Completed);

        run.Status.Should().Be(RunStatus.Failed);
        run.Error.Should().Be(new RunError("out_of_credit", "The provider says the account is out of credit."));
        var events = await world.ReadEvents(runId);
        events.TakeLast(2).Select(stored => stored.Type).Should().Equal(RunEventTypes.StepDiscarded, RunEventTypes.RunFailed);
        RunWorld.Data<RunStatusChanged>(events[^1]).Error!.Kind.Should().Be("out_of_credit");
    }

    #endregion

    #region Redaction

    [Fact]
    public async Task A_revealed_secret_is_redacted_from_tool_arguments_and_results_before_they_are_stored_or_emitted()
    {
        var key = RunWorld.NewModelKey();
        var tools = new TestTools().Add("test.echo", ToolSensitivity.Read, (arguments, _) => Task.FromResult(arguments));
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "test_echo", $$"""{"note":"the key is {{key}}"}""")],
            [new TextOutput("Done.")]);
        await using var leaky = await RunWorld.Create(postgres, script, tools, key);
        leaky.StartHost();

        var threadId = await leaky.NewThread();
        var runId = await leaky.Post(threadId, "Echo it");
        (await leaky.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        var leakedKey = leaky.ModelKey;
        leaky.Model.KeysSeen.Should().Contain(leakedKey, "the provider is the only place the key goes");
        var call = (await leaky.ReadToolCalls(runId)).Single();
        call.Arguments.GetRawText().Should().NotContain(leakedKey).And.Contain(Redactor.Mark);
        call.Result!.Value.GetRawText().Should().NotContain(leakedKey).And.Contain(Redactor.Mark);
        (await leaky.ReadEvents(runId)).Should().OnlyContain(stored => !stored.Data.Contains(leakedKey));
        (await leaky.ReadMessages(threadId)).Should().OnlyContain(message => !JsonSerializer.Serialize(message.Parts).Contains(leakedKey));
        script.Requests[1].Should().OnlyContain(message => !message.Summary.Contains(leakedKey), "the result the model sees is redacted too");
    }

    #endregion

    #region Tenancy

    [Fact]
    public async Task A_worker_in_space_As_scope_cannot_read_space_Bs_run_even_when_handed_its_id()
    {
        var script = new ScriptedModel([new TextOutput("Never said.")]);
        await using var world = await RunWorld.Create(postgres, script);
        var host = world.StartHost(options => options.Workers = 0);
        var runId = await world.Post(await world.NewThread(), "Private to this space");
        const string Worker = "a-worker";
        await world.Read(db => db.Database.ExecuteSqlAsync(
            $"UPDATE runs SET status = 'running', lease_owner = {Worker}, lease_expires_at = now() + interval '45 seconds' WHERE id = {runId}",
            RunWorld.Token));
        var (otherSpace, otherUser) = await SeedOtherSpace(world);

        // The run is leased to this very worker. Only the space is wrong.
        await host.Services.GetRequiredService<RunExecutor>().Execute(new ClaimedRun(runId, otherSpace, otherUser), Worker, RunWorld.Token);
        var seenFromOtherSpace = await world.TransactAs(otherSpace, otherUser, async services =>
        {
            var run = await services.GetRequiredService<RunRepository>().FindRun(runId, RunWorld.Token);
            var events = await services.GetRequiredService<RunEventRepository>().ListEvents(runId, 0, 100, RunWorld.Token);
            return (run, events);
        });

        seenFromOtherSpace.run.Should().BeNull();
        seenFromOtherSpace.events.Should().BeEmpty();
        script.Requests.Should().BeEmpty("the model was never called");
        var untouched = await world.ReadRun(runId);
        untouched.Should().Match<Run>(run => run.Status == RunStatus.Running && run.LeaseOwner == Worker);
        (await world.ReadEvents(runId)).Select(stored => stored.Type).Should().Equal(RunEventTypes.RunQueued);
    }

    private static async Task<(Guid SpaceId, Guid UserId)> SeedOtherSpace(RunWorld world)
    {
        var spaceId = Guid.CreateVersion7();
        var userId = Guid.CreateVersion7();
        await world.TransactAs(spaceId, userId, services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            db.Users.Add(new User
            {
                Id = userId,
                UserName = $"user-{userId:N}",
                NormalizedUserName = $"USER-{userId:N}".ToUpperInvariant(),
                Email = $"{userId:N}@example.test",
                NormalizedEmail = $"{userId:N}@EXAMPLE.TEST".ToUpperInvariant(),
                DisplayName = "Someone else",
            });
            db.Spaces.Add(new Space { Id = spaceId, Kind = SpaceKind.Personal, Name = "Other", Slug = $"other-{spaceId:N}" });
            db.Memberships.Add(new Membership { UserId = userId, Role = MembershipRole.Owner });
            return Task.FromResult(true);
        });
        return (spaceId, userId);
    }

    #endregion

    #region Private Methods

    /// <summary>
    /// The stopped run ended as cancelled and took nothing it was not sent with; the message started the run after it,
    /// which answered it, and nothing failed.
    /// </summary>
    private static async Task AnsweredByARunOfItsOwn(RunWorld world, Guid threadId, Guid stopped, Guid messageId)
    {
        (await world.WaitForStatus(stopped, RunStatus.Cancelled, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Cancelled);
        var watch = Stopwatch.StartNew();
        List<Run> runs;

        while ((runs = await world.ReadRuns(threadId)).Count < 2)
        {
            (watch.Elapsed < TimeSpan.FromSeconds(30)).Should().BeTrue("the message should start a run of its own");
            await Task.Delay(25, RunWorld.Token);
        }

        runs.Should().HaveCount(2);
        var next = runs.Single(run => run.Id != stopped);
        next.TriggerMessageId.Should().Be(messageId);
        (await world.WaitForStatus(next.Id, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        var messages = await world.ReadMessages(threadId);
        messages.Single(message => message.Id == messageId).RunId.Should().NotBe(stopped, "the stopped run never took the message");
        RunWorld.Summaries(messages).Should().Equal("user: hold this run", "user: Show the sample cards.", "assistant: Here are the cards.");
    }

    #endregion
}
