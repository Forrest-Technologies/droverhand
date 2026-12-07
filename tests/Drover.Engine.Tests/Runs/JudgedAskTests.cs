namespace Drover.Engine.Tests.Runs;

/// <summary>
/// A rule written as a sentence, inside a real run: which calls it holds for a person, which it clears, and what a
/// clear is not. The decision model and the bot's model are scripted. The database is real PostgreSQL.
/// </summary>
public sealed class JudgedAskTests(PostgresServer postgres)
{
    #region Private Fields

    private const string AskFirst = "Always ask me before a tool that writes.";

    #endregion

    #region Acceptance

    [Fact]
    public async Task A_read_only_call_never_pauses_and_is_never_sent_to_the_decision_model()
    {
        var tools = new TestTools().Add("notes.read", ToolSensitivity.Read);
        var script = new ScriptedModel([new ToolCallOutput("c1", "notes_read")], [new TextOutput("Read.")]);
        var judge = new ScriptedDecisionModel { Applies = 0.92 };
        await using var world = await RunWorld.Create(postgres, script, tools);
        await AddRule(world, "Ask before writes", RuleCheckpoint.BeforeTool, RuleEffect.Ask, Kind(ToolSensitivity.Write), Sentence(AskFirst));
        world.StartHost(replaceServices: judge.InEverySpace());

        var runId = await world.Post(await world.NewThread(), "Read it");
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed, RunStatus.Waiting);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        tools.Count("notes.read").Should().Be(1);
        judge.Requests.Should().BeEmpty("a read tool outside the rule is never sent to the decision model");
        (await world.ReadEvents(runId)).Should().NotContain(stored => stored.Type == RunEventTypes.ToolApprovalRequested);
        (await world.ReadToolCalls(runId)).Should().ContainSingle().Which.ClearedAt.Should().BeNull();
    }

    [Fact]
    public async Task A_write_the_rule_does_not_apply_to_runs_with_no_person_and_records_the_clear()
    {
        var (world, tools, judge) = await WriteWorld(0.05);
        await using var held = world;

        var runId = await world.Post(await world.NewThread(), "Send it");
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed, RunStatus.Waiting);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        tools.Count("email.send").Should().Be(1);
        judge.Requests.Should().ContainSingle("the call is judged once and that verdict clears it");
        var row = (await world.ReadToolCalls(runId)).Should().ContainSingle().Subject;
        row.Status.Should().Be(ToolCallStatus.Completed);
        row.ClearedAt.Should().NotBeNull();
        row.DecidedByUserId.Should().BeNull();
        (await world.ReadEvents(runId)).Should().NotContain(stored => stored.Type == RunEventTypes.ToolApprovalRequested);
    }

    [Fact]
    public async Task A_write_the_rule_applies_to_is_refused_and_the_rule_is_recorded()
    {
        var (world, tools, judge) = await WriteWorld(0.92);
        await using var held = world;

        var runId = await world.Post(await world.NewThread(), "Send it");
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed, RunStatus.Waiting);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        tools.Count("email.send").Should().Be(0);
        judge.Requests.Should().ContainSingle();
        var events = await world.ReadEvents(runId);
        Fired(events).Should().ContainSingle().Which.Effect.Should().Be("ask");
        Checked(events).Should().ContainSingle().Which.Outcome.Should().Be("applies");
        events.Should().NotContain(stored => stored.Type == RunEventTypes.ToolApprovalRequested);
        (await world.ReadToolCalls(runId)).Should().ContainSingle().Which.ClearedAt.Should().BeNull();
    }

    [Fact]
    public async Task Unsure_a_timeout_and_a_provider_failure_each_refuse_the_call()
    {
        var unsure = new ScriptedDecisionModel { Applies = 0.61 };
        await using (var world = await Asked(unsure))
        {
            await ExpectCallIsRefused(world, "unsure");
        }

        var timeout = new ScriptedDecisionModel { Answer = async (_, cancellationToken) => { await Task.Delay(Timeout.Infinite, cancellationToken); return null!; } };
        await using (var world = await Asked(timeout, policy => policy with { MaxJudgedRuleSeconds = 1 }))
        {
            await ExpectCallIsRefused(world, "failed");
        }

        var provider = new ScriptedDecisionModel { Answer = (_, _) => throw ModelProviderException.FromStatus(503) };
        await using (var world = await Asked(provider))
        {
            await ExpectCallIsRefused(world, "failed");
        }
    }

    [Fact]
    public async Task A_cleared_record_does_not_approve_other_arguments_a_tool_that_always_asks_or_a_grant_of_ask()
    {
        var tools = new TestTools().Add("email.send", ToolSensitivity.Write);
        var script = new ScriptedModel(
            [new TextOutput("Ready.")],
            [new ToolCallOutput("c1", "email_send", """{"to":"sam"}""")],
            [new TextOutput("Sent.")]);
        var judge = new ScriptedDecisionModel { Applies = 0.05 };
        await using (var world = await RunWorld.Create(postgres, script, tools))
        {
            await world.Grant("email.send", GrantEffect.Allow);
            await AddRule(world, "Ask before writes", RuleCheckpoint.BeforeTool, RuleEffect.Ask, Kind(ToolSensitivity.Write), Sentence(AskFirst));
            var host = world.StartHost(replaceServices: judge.InEverySpace());
            var threadId = await world.NewThread();
            await Completed(world, await world.Post(threadId, "Hello"));
            Guid runId;
            await using (var held = await PendingCallLock.Take(world, host, threadId))
            {
                runId = await world.Post(threadId, "Send it");
                await held.WaitUntilClearIsBlocked(world, runId);
                await held.ReplaceArguments("""{"to":"other"}""");
            }

            var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
            run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
            tools.Count("email.send").Should().Be(0, "other arguments are not the call the clear would have covered");
            (await world.ReadToolCalls(runId)).Should().ContainSingle().Which.ClearedAt.Should().BeNull();
            (await world.ReadEvents(runId)).Should().NotContain(stored => stored.Type == RunEventTypes.ToolApprovalRequested);
        }

        var crew = new ScriptedModel(
            [new ToolCallOutput("c1", "crew_add", """{"name":"Scout","description":"Finds sources.","instructions":"Search."}""")],
            [new TextOutput("Scout is ready.")]);
        var crewJudge = new ScriptedDecisionModel { Applies = 0.05 };
        await using (var world = await RunWorld.Create(postgres, crew))
        {
            await world.Grant("crew.add", GrantEffect.Allow);
            await AddRule(world, "Ask before writes", RuleCheckpoint.BeforeTool, RuleEffect.Ask, Kind(ToolSensitivity.Write), Sentence(AskFirst));
            world.StartHost(replaceServices: crewJudge.InEverySpace());
            var runId = await world.Post(await world.NewThread(), "Make a scout.");
            var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

            run.Status.Should().Be(RunStatus.Waiting, "a tool that always asks is not cleared");
            (await world.Read(db => db.Bots.CountAsync(RunWorld.Token))).Should().Be(1);
            (await world.ReadToolCalls(runId)).Should().ContainSingle().Which.ClearedAt.Should().BeNull();
        }

        var askTools = new TestTools().Add("email.send", ToolSensitivity.Write);
        var askScript = new ScriptedModel([new ToolCallOutput("c1", "email_send")], [new TextOutput("Sent.")]);
        var askJudge = new ScriptedDecisionModel { Applies = 0.05 };
        await using (var world = await RunWorld.Create(postgres, askScript, askTools))
        {
            await world.Grant("email.send", GrantEffect.Ask);
            await AddRule(world, "Ask before writes", RuleCheckpoint.BeforeTool, RuleEffect.Ask, Kind(ToolSensitivity.Write), Sentence(AskFirst));
            world.StartHost(replaceServices: askJudge.InEverySpace());
            var runId = await world.Post(await world.NewThread(), "Send it");
            var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

            run.Status.Should().Be(RunStatus.Completed, "a grant of ask refuses the call without pausing");
            askTools.Count("email.send").Should().Be(0);
            (await world.ReadToolCalls(runId)).Should().ContainSingle().Which.ClearedAt.Should().BeNull();
        }
    }

    [Fact]
    public async Task Killing_the_server_between_the_check_and_the_resume_runs_the_call_exactly_once()
    {
        var tools = new TestTools().Add("email.send", ToolSensitivity.Write);
        var script = new ScriptedModel(
            [new TextOutput("Ready.")],
            [new ToolCallOutput("c1", "email_send", """{"to":"sam"}""")],
            [new TextOutput("Sent.")]);
        var judge = new ScriptedDecisionModel { Applies = 0.05 };
        await using var world = await RunWorld.Create(postgres, script, tools);
        await world.Grant("email.send", GrantEffect.Allow);
        await AddRule(world, "Ask before writes", RuleCheckpoint.BeforeTool, RuleEffect.Ask, Kind(ToolSensitivity.Write), Sentence(AskFirst));
        var first = world.StartHost(replaceServices: judge.InEverySpace());
        var threadId = await world.NewThread();
        await Completed(world, await world.Post(threadId, "Hello"));

        // The plain reply saved the session. That row is locked before this post, so the save after the pending
        // call waits, and the clear then waits on the tool-call row. The restart finds that session, and the call
        // has not run.
        string deadWorker;
        Guid runId;
        await using (var held = await PendingCallLock.Take(world, first, threadId))
        {
            runId = await world.Post(threadId, "Send it");
            await held.WaitUntilClearIsBlocked(world, runId);
            script.Requests.Should().HaveCount(2, "the warmup and the model call that asked for the tool");
            deadWorker = first.WorkerId;
            await first.Kill();
        }

        world.StartHost(replaceServices: judge.InEverySpace());
        await world.ExpireLeaseOf(deadWorker, runId);
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed, RunStatus.Waiting);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        tools.Count("email.send").Should().Be(1);
        judge.Requests.Should().HaveCount(2, "the new process checks the call again, and the first check is not repeated");
        script.Requests.Should().HaveCount(3, "the warmup, the model call that asked for the tool, and one more after it; that call is not repeated");
        var row = (await world.ReadToolCalls(runId)).Should().ContainSingle().Subject;
        row.Status.Should().Be(ToolCallStatus.Completed);
        row.ClearedAt.Should().NotBeNull();
        row.DecidedByUserId.Should().BeNull();
        (await world.ReadEvents(runId)).Should().NotContain(stored => stored.Type == RunEventTypes.ToolApprovalRequested);
    }

    [Fact]
    public async Task An_ancestors_judged_rule_refuses_the_child_bots_call()
    {
        var tools = new TestTools().Add("email.send", ToolSensitivity.Write);
        var script = new ScriptedModel([new ToolCallOutput("c1", "email_send")], [new TextOutput("Sent.")]);
        var judge = new ScriptedDecisionModel { Applies = 0.92 };
        await using var world = await RunWorld.Create(postgres, script, tools);
        await world.Grant("email.send", GrantEffect.Allow);
        await AddRule(world, "Parent asks", RuleCheckpoint.BeforeTool, RuleEffect.Ask, Kind(ToolSensitivity.Write), Sentence(AskFirst));
        var childId = await world.NewBotBeneath(world.BotId, "Child");
        await world.GrantTo(childId, "email.send", GrantEffect.Allow);
        world.StartHost(replaceServices: judge.InEverySpace());
        var threadId = (await world.Transact(services => services.GetRequiredService<ThreadService>().Create(childId, null, world.UserId, RunWorld.Token)))!.Id;

        var runId = await world.Post(threadId, "Send it");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        tools.Count("email.send").Should().Be(0);
        var events = await world.ReadEvents(runId);
        Fired(events).Should().ContainSingle().Which.Effect.Should().Be("ask");
        events.Should().NotContain(stored => stored.Type == RunEventTypes.ToolApprovalRequested);
    }

    [Fact]
    public async Task A_mixed_stop_answers_the_cleared_call_and_the_asked_call_together()
    {
        var (world, tools, script, _, runId, email, notes) = await WaitingMixedStop(0.05);
        await using var open = world;

        script.Requests.Should().ContainSingle("neither call runs, so the model is not called again yet");
        tools.Count("email.send").Should().Be(0);
        tools.Count("notes.save").Should().Be(0);
        email.Status.Should().Be(ToolCallStatus.PendingApproval);
        email.ClearedAt.Should().BeNull();
        notes.ClearedAt.Should().NotBeNull();
        notes.DecidedByUserId.Should().BeNull();
        var asked = (await world.ReadEvents(runId))
            .Where(stored => stored.Type == RunEventTypes.ToolApprovalRequested)
            .ToList();
        asked.Should().ContainSingle("a cleared sibling writes no approval event");
        RunWorld.Data<ToolApprovalRequested>(asked[0]).CallId.Should().Be("c1");

        (await world.Decide(email.Id, approved: true)).Outcome.Should().Be(DecisionOutcome.Recorded);
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        tools.Count("email.send").Should().Be(1);
        tools.Count("notes.save").Should().Be(1);
        script.Requests.Should().HaveCount(2);
        script.Requests[1].Should().Contain(seen => seen.Role == "tool" && seen.Summary.Contains("c1 = ", StringComparison.Ordinal));
        script.Requests[1].Should().Contain(seen => seen.Role == "tool" && seen.Summary.Contains("c2 = ", StringComparison.Ordinal));
        var done = await world.ReadToolCalls(runId);
        done.Single(row => row.ModelCallId == "c1").DecidedByUserId.Should().Be(world.UserId);
        done.Single(row => row.ModelCallId == "c2").DecidedByUserId.Should().BeNull();
    }

    [Fact]
    public async Task A_grant_narrowed_to_ask_while_a_cleared_call_waits_is_refused()
    {
        var (world, tools, _, _, runId, email, notes) = await WaitingMixedStop(0.05);
        await using var open = world;
        notes.Status.Should().Be(ToolCallStatus.Approved);
        notes.ClearedAt.Should().NotBeNull();
        notes.DecidedByUserId.Should().BeNull();

        await world.Grant("notes.save", GrantEffect.Ask);
        (await world.Decide(email.Id, approved: true)).Outcome.Should().Be(DecisionOutcome.Recorded);
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        tools.Count("email.send").Should().Be(1);
        tools.Count("notes.save").Should().Be(0, "a grant narrowed to ask is not a person's approval of the cleared call");
    }

    [Fact]
    public async Task Changed_stored_arguments_on_a_cleared_call_are_refused()
    {
        var (world, tools, _, _, runId, email, notes) = await WaitingMixedStop(0.05);
        await using var open = world;
        notes.ClearedAt.Should().NotBeNull();
        notes.DecidedByUserId.Should().BeNull();
        await world.Read(async db =>
        {
            var row = await db.ToolCalls.SingleAsync(call => call.Id == notes.Id, RunWorld.Token);
            row.Arguments = JsonSerializer.SerializeToElement(new { text = "changed" });
            return true;
        });
        (await world.ReadToolCalls(runId)).Single(row => row.ModelCallId == "c2").Arguments.GetRawText().Should().Contain("changed");

        (await world.Decide(email.Id, approved: true)).Outcome.Should().Be(DecisionOutcome.Recorded);
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        tools.Count("email.send").Should().Be(1);
        tools.Count("notes.save").Should().Be(0, "stored arguments that no longer match are not the call the clear covered");
    }

    [Fact]
    public async Task A_cleared_row_is_not_a_persons_approval_and_another_call_in_the_run_stays_uncleared()
    {
        var clearedNotes = await WaitingMixedStop(0.05);
        await using (var world = clearedNotes.World)
        {
            clearedNotes.Notes.Status.Should().Be(ToolCallStatus.Approved);
            var ledger = Ledger(world, clearedNotes.RunId, await world.ReadThread(clearedNotes.ThreadId));
            (await ledger.WasApprovedByAPerson("c2", RunWorld.Token)).Should().BeFalse("a cleared row has no person's decision");
            (await ledger.Clear("not-this-call", Copy(clearedNotes.Notes.Arguments), RunWorld.Token)).Should().BeFalse();
            var held = await world.ReadToolCalls(clearedNotes.RunId);
            held.Single(row => row.ModelCallId == "c2").ClearedAt.Should().NotBeNull();
            held.Single(row => row.ModelCallId == "c2").DecidedByUserId.Should().BeNull();
            held.Single(row => row.ModelCallId == "c1").ClearedAt.Should().BeNull();
            clearedNotes.Email.ModelCallId.Should().Be("c1");
        }

        var bothPending = await WaitingMixedStop(0.92);
        await using (var both = bothPending.World)
        {
            bothPending.Email.ClearedAt.Should().BeNull();
            bothPending.Notes.ClearedAt.Should().BeNull();
            var ledger = Ledger(both, bothPending.RunId, await both.ReadThread(bothPending.ThreadId));
            (await ledger.Clear("c1", Copy(bothPending.Email.Arguments), RunWorld.Token)).Should().BeTrue();
            (await ledger.WasApprovedByAPerson("c1", RunWorld.Token)).Should().BeFalse();
            (await ledger.Clear("c2", Copy(bothPending.Email.Arguments), RunWorld.Token)).Should().BeFalse("clearing c1 does not clear c2");
            var held = await both.ReadToolCalls(bothPending.RunId);
            var cleared = held.Single(row => row.ModelCallId == "c1");
            cleared.Status.Should().Be(ToolCallStatus.Approved);
            cleared.ClearedAt.Should().NotBeNull();
            cleared.DecidedByUserId.Should().BeNull();
            held.Single(row => row.ModelCallId == "c2").ClearedAt.Should().BeNull();
        }

        var crew = new ScriptedModel(
            [new ToolCallOutput("c1", "crew_add", """{"name":"Scout","description":"Finds sources.","instructions":"Search."}""")],
            [new TextOutput("Scout is ready.")]);
        var crewJudge = new ScriptedDecisionModel { Applies = 0.05 };
        await using (var crewWorld = await RunWorld.Create(postgres, crew))
        {
            await crewWorld.Grant("crew.add", GrantEffect.Allow);
            await AddRule(crewWorld, "Ask before writes", RuleCheckpoint.BeforeTool, RuleEffect.Ask, Kind(ToolSensitivity.Write), Sentence(AskFirst));
            crewWorld.StartHost(replaceServices: crewJudge.InEverySpace());
            var crewThread = await crewWorld.NewThread();
            var crewRun = await crewWorld.Post(crewThread, "Make a scout.");
            await crewWorld.WaitForStatus(crewRun, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
            var row = (await crewWorld.ReadToolCalls(crewRun)).Should().ContainSingle().Subject;
            row.ClearedAt.Should().BeNull("the run does not clear a tool that always asks");
            var ledger = Ledger(crewWorld, crewRun, await crewWorld.ReadThread(crewThread));
            (await ledger.Clear("c1", Copy(row.Arguments), RunWorld.Token)).Should().BeTrue();
            (await ledger.WasApprovedByAPerson("c1", RunWorld.Token)).Should().BeFalse("a cleared crew.add row is not a person's yes");
            (await ledger.Clear("c2", Copy(row.Arguments), RunWorld.Token)).Should().BeFalse();
            var cleared = (await crewWorld.ReadToolCalls(crewRun)).Should().ContainSingle().Subject;
            cleared.Status.Should().Be(ToolCallStatus.Approved);
            cleared.ClearedAt.Should().NotBeNull();
            cleared.DecidedByUserId.Should().BeNull();
            (await crewWorld.Read(db => db.Bots.CountAsync(RunWorld.Token))).Should().Be(1);
        }
    }

    [Fact]
    public async Task The_delay_a_cleared_call_costs_is_measured()
    {
        const int MeasuredRuns = 7;
        var plain = await TimeWrites(MeasuredRuns, judged: false);
        var cleared = await TimeWrites(MeasuredRuns, judged: true);
        var plainMedian = Median(plain);
        var clearedMedian = Median(cleared);
        var delay = clearedMedian - plainMedian;
        var timing = FormattableString.Invariant(
            $"CLEARED_CALL_DELAY_MS median={delay:0.0} samples={plain.Count} plain_ms={plainMedian:0.0}");
        var samples = FormattableString.Invariant(
            $"cleared_ms={clearedMedian:0.0} plain_samples={Join(plain)} cleared_samples={Join(cleared)}");
        var line = $"{timing} {samples}";
        var summary = Environment.GetEnvironmentVariable("GITHUB_STEP_SUMMARY");

        if (!string.IsNullOrEmpty(summary))
        {
            await File.AppendAllTextAsync(summary, $"{line}{Environment.NewLine}", RunWorld.Token);
        }

        var directory = Path.Combine(AppContext.BaseDirectory, "TestResults");
        Directory.CreateDirectory(directory);
        var report = Path.Combine(directory, "cleared-call-delay.txt");
        await File.WriteAllTextAsync(report, $"{line}{Environment.NewLine}", RunWorld.Token);
        plainMedian.Should().BeGreaterThan(0);
        clearedMedian.Should().BeGreaterThan(0);
    }

    #endregion

    #region Private Methods

    private async Task<(RunWorld World, TestTools Tools, ScriptedModel Script, Guid ThreadId, Guid RunId, ToolCall Email, ToolCall Notes)> WaitingMixedStop(
        double notesApplies)
    {
        var tools = new TestTools().Add("email.send", ToolSensitivity.Write).Add("notes.save", ToolSensitivity.Write)
            .RequirePerson("email.send");
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "email_send", """{"to":"sam"}"""), new ToolCallOutput("c2", "notes_save", """{"text":"hi"}""")],
            [new TextOutput("Done.")]);
        var judge = new ScriptedDecisionModel
        {
            Answer = (request, _) =>
            {
                var applies = request.State["action"].Contains("email.send", StringComparison.Ordinal) ? 0.92 : notesApplies;
                return Task.FromResult(new DecisionAnswer(
                    request.Questions.ToDictionary(
                        question => question.Name,
                        question => new DecisionResult
                        {
                            Yes = question.Name.EndsWith(JudgedChecks.AppliesQuestion, StringComparison.Ordinal) ? applies : 0,
                        }),
                    10));
            },
        };
        var world = await RunWorld.Create(postgres, script, tools);

        try
        {
            await world.Grant("email.send", GrantEffect.Allow);
            await world.Grant("notes.save", GrantEffect.Allow);
            await AddRule(world, "Ask before writes", RuleCheckpoint.BeforeTool, RuleEffect.Ask, Kind(ToolSensitivity.Write), Sentence(AskFirst));
            world.StartHost(replaceServices: judge.InEverySpace());
            var threadId = await world.NewThread();
            var runId = await world.Post(threadId, "Do both");
            var waiting = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
            waiting.Status.Should().Be(RunStatus.Waiting, waiting.Error?.Message);
            var held = await world.ReadToolCalls(runId);
            var email = held.Should().ContainSingle(row => row.ModelCallId == "c1").Subject;
            var notes = held.Should().ContainSingle(row => row.ModelCallId == "c2").Subject;
            return (world, tools, script, threadId, runId, email, notes);
        }
        catch
        {
            await world.DisposeAsync();
            throw;
        }
    }

    private static async Task Completed(RunWorld world, Guid runId)
    {
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed, RunStatus.Waiting);
        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
    }

    private static ToolCallLedger Ledger(RunWorld world, Guid runId, ChatThread thread)
    {
        var execution = new RunExecution
        {
            RunId = runId,
            SpaceId = world.SpaceId,
            ThreadId = thread.Id,
            PrincipalUserId = world.UserId,
            Bot = new BotDefinition
            {
                BotId = world.BotId,
                Name = "Helper",
                ModelConnectionId = world.ConnectionId,
                Model = "scripted",
            },
            Tools = [],
        };
        var database = new RunDatabase(
            world.Hosts[0].Services.GetRequiredService<IServiceScopeFactory>(),
            world.SpaceId,
            world.UserId);
        return new ToolCallLedger(new RunContext(execution, new ScriptedGovernor(new ScriptedTools()), database, thread));
    }

    private static JsonElement Copy(JsonElement arguments)
    {
        using var document = JsonDocument.Parse(arguments.GetRawText());
        return document.RootElement.Clone();
    }

    private async Task<List<double>> TimeWrites(int measured, bool judged)
    {
        var runs = measured + 1;
        List<IReadOnlyList<ModelOutput>> turns = [];

        for (var index = 0; index < runs; index++)
        {
            turns.Add([new ToolCallOutput("c1", "email_send", """{"to":"sam"}""")]);
            turns.Add([new TextOutput("Sent.")]);
        }

        var tools = new TestTools().Add("email.send", ToolSensitivity.Write);
        var script = new ScriptedModel([.. turns]);
        var judge = judged ? new ScriptedDecisionModel { Applies = 0.05 } : null;
        await using var world = await RunWorld.Create(postgres, script, tools);
        await world.Grant("email.send", GrantEffect.Allow);

        if (judged)
        {
            await AddRule(world, "Ask before writes", RuleCheckpoint.BeforeTool, RuleEffect.Ask, Kind(ToolSensitivity.Write), Sentence(AskFirst));
        }

        world.StartHost(
            configure: options =>
            {
                options.PollInterval = TimeSpan.FromMilliseconds(10);
                options.WatchInterval = TimeSpan.FromMilliseconds(10);
            },
            replaceServices: judge?.InEverySpace());
        List<double> samples = [];

        for (var index = 0; index < runs; index++)
        {
            var before = tools.Count("email.send");
            var runId = await world.Post(await world.NewThread(), "Send it");
            var started = Stopwatch.GetTimestamp();
            var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed, RunStatus.Waiting);
            var elapsed = Stopwatch.GetElapsedTime(started).TotalMilliseconds;
            run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
            tools.Count("email.send").Should().Be(before + 1);
            var row = (await world.ReadToolCalls(runId)).Should().ContainSingle().Subject;

            if (judged)
            {
                row.ClearedAt.Should().NotBeNull();
                row.DecidedByUserId.Should().BeNull();
            }
            else
            {
                row.ClearedAt.Should().BeNull();
            }

            if (index > 0)
            {
                samples.Add(elapsed);
            }
        }

        samples.Should().HaveCount(measured);
        return samples;
    }

    private static double Median(IReadOnlyList<double> values)
    {
        var ordered = values.OrderBy(value => value).ToList();
        return ordered[ordered.Count / 2];
    }

    private static string Join(IReadOnlyList<double> values) =>
        string.Join(",", values.Select(value => value.ToString("0.0", CultureInfo.InvariantCulture)));

    private async Task<(RunWorld World, TestTools Tools, ScriptedDecisionModel Judge)> WriteWorld(double applies)
    {
        var tools = new TestTools().Add("email.send", ToolSensitivity.Write);
        var script = new ScriptedModel([new ToolCallOutput("c1", "email_send", """{"to":"sam"}""")], [new TextOutput("Sent.")]);
        var judge = new ScriptedDecisionModel { Applies = applies };
        var world = await RunWorld.Create(postgres, script, tools);
        await world.Grant("email.send", GrantEffect.Allow);
        await AddRule(world, "Ask before writes", RuleCheckpoint.BeforeTool, RuleEffect.Ask, Kind(ToolSensitivity.Write), Sentence(AskFirst));
        world.StartHost(replaceServices: judge.InEverySpace());
        return (world, tools, judge);
    }

    private async Task<RunWorld> Asked(ScriptedDecisionModel judge, Func<DeploymentPolicy, DeploymentPolicy>? policy = null)
    {
        var tools = new TestTools().Add("email.send", ToolSensitivity.Write);
        var script = new ScriptedModel([new ToolCallOutput("c1", "email_send")], [new TextOutput("Done.")]);
        var world = await RunWorld.Create(postgres, script, tools);
        await world.Grant("email.send", GrantEffect.Allow);
        await AddRule(world, "Ask before writes", RuleCheckpoint.BeforeTool, RuleEffect.Ask, Kind(ToolSensitivity.Write), Sentence(AskFirst));
        world.StartHost(replaceServices: services =>
        {
            judge.InEverySpace()(services);

            if (policy is not null)
            {
                services.AddSingleton<IOptions<DeploymentPolicyOptions>>(Options.Create(new DeploymentPolicyOptions { Rules = policy(DeploymentPolicy.SelfHosted) }));
            }
        });
        return world;
    }

    private static async Task ExpectCallIsRefused(RunWorld world, string outcome)
    {
        var runId = await world.Post(await world.NewThread(), "Send it");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        world.Tools.Count("email.send").Should().Be(0);
        var events = await world.ReadEvents(runId);
        Fired(events).Should().ContainSingle().Which.Effect.Should().Be("ask");
        Checked(events).Should().ContainSingle().Which.Outcome.Should().Be(outcome);
        events.Should().NotContain(stored => stored.Type == RunEventTypes.ToolApprovalRequested);
        (await world.ReadToolCalls(runId)).Should().ContainSingle().Which.ClearedAt.Should().BeNull();
    }

    private static Task<Guid> AddRule(RunWorld world, string name, RuleCheckpoint checkpoint, RuleEffect effect, params RuleCondition[] conditions) =>
        world.Read(async db =>
        {
            RuleValidator.FindProblem(name, checkpoint, effect, conditions).Should().BeNull("the test's rule is one a person could save");
            var position = await db.BotRules.CountAsync(rule => rule.BotId == world.BotId, RunWorld.Token);
            var rule = new BotRule { BotId = world.BotId, Name = name, Position = position, Checkpoint = checkpoint, Effect = effect, Conditions = [.. conditions] };
            db.BotRules.Add(rule);
            return rule.Id;
        });

    private static RuleCondition Sentence(string statement) => new() { Kind = RuleConditionKind.Judged, Statement = statement };

    private static RuleCondition Kind(ToolSensitivity kind) => new() { Kind = RuleConditionKind.ToolKind, ToolKinds = [kind] };

    private static List<RuleChecked> Checked(IReadOnlyList<RunEventResponse> events) =>
        [.. events.Where(stored => stored.Type == RunEventTypes.RuleChecked).Select(RunWorld.Data<RuleChecked>)];

    private static List<RuleFired> Fired(IReadOnlyList<RunEventResponse> events) =>
        [.. events.Where(stored => stored.Type == RunEventTypes.RuleFired).Select(RunWorld.Data<RuleFired>)];


    #endregion

    #region Pending Call Lock

    /// <summary>
    /// Parks the clear on the tool-call row. The session row is locked first, so the save between recording the
    /// pending call and clearing it waits there. The tool-call row is locked only after that wait is visible, and
    /// the session lock is then released. The clear waits on the tool-call row and reads whatever this lock committed.
    /// </summary>
    private sealed class PendingCallLock : IAsyncDisposable
    {
        #region Private Fields

        // Long enough that a poll for the pending row would lose, and short of the database command timeout.
        private static readonly TimeSpan holdBeforeTheToolCallLock = TimeSpan.FromSeconds(1);

        private readonly NpgsqlConnection sessionConnection;

        private readonly NpgsqlTransaction sessionTransaction;

        private readonly int sessionBlocker;

        private readonly EngineHost host;

        private NpgsqlConnection? callConnection;

        private NpgsqlTransaction? callTransaction;

        private int callBlocker;

        private Guid callId;

        private bool sessionReleased;

        private bool committed;

        #endregion

        #region Constructors

        private PendingCallLock(NpgsqlConnection sessionConnection, NpgsqlTransaction sessionTransaction, int sessionBlocker, EngineHost host)
        {
            this.sessionConnection = sessionConnection;
            this.sessionTransaction = sessionTransaction;
            this.sessionBlocker = sessionBlocker;
            this.host = host;
        }

        #endregion

        #region Public Methods

        public static async Task<PendingCallLock> Take(RunWorld world, EngineHost host, Guid threadId)
        {
            var connection = new NpgsqlConnection(ConnectionString(host));
            await connection.OpenAsync(RunWorld.Token);
            var transaction = await connection.BeginTransactionAsync(RunWorld.Token);

            try
            {
                await SetTenant(connection, transaction, world);
                await LockSession(connection, transaction, threadId, world.BotId);
                var blocker = await BackendPid(connection, transaction);
                return new PendingCallLock(connection, transaction, blocker, host);
            }
            catch
            {
                await transaction.RollbackAsync(CancellationToken.None);
                await transaction.DisposeAsync();
                await connection.DisposeAsync();
                throw;
            }
        }

        public async Task WaitUntilClearIsBlocked(RunWorld world, Guid runId)
        {
            await WaitForBlocker(world, sessionBlocker, "saving the session should wait on the held session row");

            // The session save stays blocked for this whole pause, so the pending row cannot be cleared yet.
            await Task.Delay(holdBeforeTheToolCallLock, RunWorld.Token);

            try
            {
                callConnection = new NpgsqlConnection(ConnectionString(host));
                await callConnection.OpenAsync(RunWorld.Token);
                callTransaction = await callConnection.BeginTransactionAsync(RunWorld.Token);
                await SetTenant(callConnection, callTransaction, world);
                callId = await LockPending(callConnection, callTransaction, runId);
                callBlocker = await BackendPid(callConnection, callTransaction);
            }
            catch
            {
                if (callTransaction is not null)
                {
                    await callTransaction.RollbackAsync(CancellationToken.None);
                    await callTransaction.DisposeAsync();
                }

                if (callConnection is not null)
                {
                    await callConnection.DisposeAsync();
                }

                callTransaction = null;
                callConnection = null;
                throw;
            }

            await ReleaseSession();
            await WaitForBlocker(world, callBlocker, "the clear should wait on the held tool call row");
        }

        public async Task ReplaceArguments(string argumentsJson)
        {
            var connection = callConnection ?? throw new InvalidOperationException("The tool call row is not locked.");
            var transaction = callTransaction ?? throw new InvalidOperationException("The tool call row is not locked.");
            await using var update = new NpgsqlCommand(
                "UPDATE tool_calls SET arguments = @arguments::jsonb WHERE id = @id",
                connection,
                transaction);
            update.Parameters.AddWithValue("arguments", argumentsJson);
            update.Parameters.AddWithValue("id", callId);
            (await update.ExecuteNonQueryAsync(RunWorld.Token)).Should().Be(1);
            await transaction.CommitAsync(RunWorld.Token);
            committed = true;
        }

        #endregion

        #region Interface Implementations

        public async ValueTask DisposeAsync()
        {
            if (callTransaction is not null && !committed)
            {
                await callTransaction.RollbackAsync(CancellationToken.None);
            }

            if (callTransaction is not null)
            {
                await callTransaction.DisposeAsync();
                callTransaction = null;
            }

            if (callConnection is not null)
            {
                await callConnection.DisposeAsync();
                callConnection = null;
            }

            await ReleaseSession();
        }

        #endregion

        #region Private Methods

        private static async Task LockSession(NpgsqlConnection connection, NpgsqlTransaction transaction, Guid threadId, Guid botId)
        {
            await using var command = new NpgsqlCommand(
                """
                SELECT id
                FROM agent_sessions
                WHERE thread_id = @thread
                  AND bot_id = @bot
                FOR UPDATE
                """,
                connection,
                transaction);
            command.Parameters.AddWithValue("thread", threadId);
            command.Parameters.AddWithValue("bot", botId);
            var found = await command.ExecuteScalarAsync(RunWorld.Token);
            (found is Guid).Should().BeTrue("the plain reply saved the session this lock holds");
        }

        private static async Task<Guid> LockPending(NpgsqlConnection connection, NpgsqlTransaction transaction, Guid runId)
        {
            await using var command = new NpgsqlCommand(
                """
                SELECT id
                FROM tool_calls
                WHERE run_id = @run
                  AND status = 'pending_approval'
                FOR UPDATE
                """,
                connection,
                transaction);
            command.Parameters.AddWithValue("run", runId);
            var found = await command.ExecuteScalarAsync(RunWorld.Token);

            if (found is Guid id)
            {
                return id;
            }

            var seen = await Statuses(connection, transaction, runId);
            (found is Guid).Should().BeTrue($"the pending tool call should be locked while the session save is blocked; saw [{seen}]");
            throw new InvalidOperationException($"The pending tool call was not locked; saw [{seen}].");
        }

        private async Task ReleaseSession()
        {
            if (sessionReleased)
            {
                return;
            }

            sessionReleased = true;
            await sessionTransaction.RollbackAsync(CancellationToken.None);
            await sessionTransaction.DisposeAsync();
            await sessionConnection.DisposeAsync();
        }

        private static async Task WaitForBlocker(RunWorld world, int blocker, string because)
        {
            var watch = Stopwatch.StartNew();

            while (!await world.Read(db => db.Database.SqlQuery<bool>(
                $"""
                SELECT EXISTS (
                    SELECT 1
                    FROM pg_stat_activity
                    WHERE {blocker} = ANY(pg_blocking_pids(pid))
                ) AS "Value"
                """).SingleAsync(RunWorld.Token)))
            {
                watch.Elapsed.Should().BeLessThan(TimeSpan.FromSeconds(15), because);
                await Task.Delay(5, RunWorld.Token);
            }
        }

        private static async Task<string> Statuses(NpgsqlConnection connection, NpgsqlTransaction transaction, Guid runId)
        {
            await using var command = new NpgsqlCommand("SELECT status FROM tool_calls WHERE run_id = @run", connection, transaction);
            command.Parameters.AddWithValue("run", runId);
            await using var reader = await command.ExecuteReaderAsync(RunWorld.Token);
            List<string> statuses = [];

            while (await reader.ReadAsync(RunWorld.Token))
            {
                statuses.Add(reader.GetString(0));
            }

            return string.Join(", ", statuses);
        }

        private static async Task<int> BackendPid(NpgsqlConnection connection, NpgsqlTransaction transaction)
        {
            await using var command = new NpgsqlCommand("SELECT pg_backend_pid()", connection, transaction);
            return (int)(await command.ExecuteScalarAsync(RunWorld.Token))!;
        }

        private static async Task SetTenant(NpgsqlConnection connection, NpgsqlTransaction transaction, RunWorld world)
        {
            await using var set = new NpgsqlCommand(
                "SELECT set_config('drover.space_id', @space, true), set_config('drover.user_id', @user, true)",
                connection,
                transaction);
            set.Parameters.AddWithValue("space", world.SpaceId.ToString());
            set.Parameters.AddWithValue("user", world.UserId.ToString());
            await set.ExecuteScalarAsync(RunWorld.Token);
        }

        private static string ConnectionString(EngineHost host)
        {
            using var scope = host.Services.CreateScope();
            return scope.ServiceProvider.GetRequiredService<DroverDbContext>().Database.GetConnectionString()
                ?? throw new InvalidOperationException("The host has no database connection string.");
        }

        #endregion
    }

    #endregion
}
