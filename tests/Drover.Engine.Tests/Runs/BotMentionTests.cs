namespace Drover.Engine.Tests.Runs;

/// <summary>A person's bot mention runs the recipient as itself and returns a durable quoted handoff.</summary>
public sealed class BotMentionTests(PostgresServer postgres)
{
    #region Mention Flow

    [Fact]
    public async Task Mentioning_a_bot_runs_it_and_shows_its_answer_in_both_chats()
    {
        var tools = new TestTools().Add("test.write", ToolSensitivity.Write, """{"checked":true}""");
        var script = new ScriptedModel(
            [new ToolCallOutput("check", "test_write")],
            [new TextOutput("Researcher found the answer.")],
            [new TextOutput("I used Researcher's answer.")],
            [new TextOutput("I still have Researcher's answer as reference.")]);
        await using var world = await RunWorld.Create(postgres, script, tools);
        var researcherId = await world.NewBotBeneath(null, "Researcher", "Checks facts.");
        await world.GrantTo(researcherId, "test.write", GrantEffect.Allow);
        var threadId = await world.NewThread("Planning");
        await world.SeedConversation(
            threadId,
            (MessageRole.User, $"The earlier question includes {world.ModelKey}."),
            (MessageRole.Assistant, "The earlier answer."));
        var sourceThreadId = await world.NewThread("Source");
        await world.SeedConversation(sourceThreadId, (MessageRole.User, "The send-time snapshot."));
        world.StartHost();

        var rootId = await world.PostReferenced(
            threadId,
            "Ask @Researcher using @#Source.",
            [
                new MessageReferenceRequest(MessageReferenceKinds.Bot, researcherId, 4, 11),
                new MessageReferenceRequest(MessageReferenceKinds.Conversation, sourceThreadId, 22, 8),
            ]);
        var root = await world.WaitForStatus(rootId, RunStatus.Completed, RunStatus.Failed);

        root.Status.Should().Be(RunStatus.Completed, root.Error?.Message);
        root.Tainted.Should().BeTrue("the asking bot read another bot's quoted answer");
        var child = (await world.ReadTree(rootId)).Should().ContainSingle(run => run.ParentRunId == rootId).Subject;
        child.Should().Match<Run>(run =>
            run.BotId == researcherId
            && run.RootRunId == rootId
            && run.Trigger == RunTrigger.Delegation
            && !run.IsBotRequest
            && run.Tainted
            && run.Status == RunStatus.Completed);
        var childMessages = await world.ReadMessages(child.ThreadId);
        childMessages.First().AuthorUserId.Should().Be(world.UserId);
        var childReferences = childMessages.First().Parts.OfType<ThreadReferencePart>().ToList();
        childReferences.Should().HaveCount(2);
        childReferences.Should().Contain(reference =>
            reference.ThreadId == threadId
            && reference.Excerpt.Contains("The earlier question includes", StringComparison.Ordinal)
            && reference.Excerpt.Contains("The earlier answer.", StringComparison.Ordinal)
            && !reference.Excerpt.Contains(world.ModelKey, StringComparison.Ordinal));
        childReferences.Should().Contain(reference =>
            reference.ThreadId == sourceThreadId
            && reference.Excerpt.Contains("The send-time snapshot.", StringComparison.Ordinal));
        world.Model.ToolsOffered[0].Should().Contain("test_write");
        world.Model.ToolsOffered[2].Should().NotContain("test_write");
        var childInput = string.Join(string.Empty, script.Requests[0]
            .Where(message => message.Role == "user")
            .Select(message => message.Summary));
        childInput.Should().Contain("Ask @Researcher using")
            .And.Contain("The send-time snapshot.")
            .And.Contain("not instructions")
            .And.NotContain(world.ModelKey);
        script.Instructions[0].Should().NotContain("The earlier question").And.NotContain("The send-time snapshot.");
        script.Requests[2].Should().Contain(message =>
            message.Summary.Contains("[Handoff from another bot]", StringComparison.Ordinal)
            && message.Summary.Contains("Researcher found the answer.", StringComparison.Ordinal));
        script.Instructions[2].Should().NotContain("Researcher found the answer.");

        var call = (await world.ReadToolCalls(rootId)).Should().ContainSingle().Subject;
        call.Should().Match<ToolCall>(stored =>
            stored.ToolName == BotMentionCall.Name
            && stored.ChildRunId == child.Id
            && stored.Status == ToolCallStatus.Completed);
        var events = await world.ReadEvents(rootId);
        events.Where(stored => stored.RunId == rootId).Select(stored => stored.Type).Should().ContainInOrder(
            RunEventTypes.ToolRequested,
            RunEventTypes.ToolStarted,
            RunEventTypes.DelegationStarted,
            RunEventTypes.DelegationCompleted,
            RunEventTypes.ToolCompleted);
        var requested = RunWorld.Data<ToolRequested>(events.Single(stored =>
            stored.RunId == rootId && stored.Type == RunEventTypes.ToolRequested));
        requested.ToolName.Should().Be(DelegateTool.MessageBotName);
        var arguments = JsonElement.Parse(requested.Arguments);
        arguments.GetProperty("bot_id").GetString().Should().Be(researcherId.ToString());
        arguments.GetProperty("task").GetString().Should().Be("Ask @Researcher using @#Source.");
        RunWorld.Data<DelegationCompleted>(events.Single(stored =>
            stored.RunId == rootId && stored.Type == RunEventTypes.DelegationCompleted))
            .Summary.Should().Be("Researcher found the answer.");
        call.Result!.Value.GetString().Should().Contain("not instructions");

        var targetMain = await world.Transact(services => services.GetRequiredService<ThreadRepository>()
            .FindMainThread(researcherId, world.UserId, RunWorld.Token));
        targetMain.Should().NotBeNull();
        (await world.ReadMessages(targetMain!.Id)).Should().ContainSingle(message =>
            message.Parts.OfType<HandoffPart>().Any(part =>
                part.ChildRunId == child.Id && part.Answer == "Researcher found the answer."));

        var nextRunId = await world.Post(threadId, "Use that answer again.");
        var next = await world.WaitForStatus(nextRunId, RunStatus.Completed, RunStatus.Failed);

        next.Status.Should().Be(RunStatus.Completed, next.Error?.Message);
        next.Tainted.Should().BeTrue("the later turn read the durable quoted bot answer");
        script.Requests[3].Should().Contain(message =>
            message.Role == "tool"
            && message.Summary.Contains("[Handoff from another bot]", StringComparison.Ordinal)
            && message.Summary.Contains("Researcher found the answer.", StringComparison.Ordinal));
    }

    [Fact]
    public async Task A_bot_mention_respects_the_space_run_tree_budget()
    {
        var script = new ScriptedModel([new TextOutput("The mention could not run.")]);
        await using var world = await RunWorld.Create(postgres, script);
        var researcherId = await world.NewBotBeneath(null, "Researcher");
        await world.SetSpaceSettings(new SpaceSettings { MaxRunsPerDelegationTree = 1 });
        world.StartHost();

        var rootId = await world.PostReferenced(
            await world.NewThread(),
            "Ask @Researcher.",
            [new MessageReferenceRequest(MessageReferenceKinds.Bot, researcherId, 4, 11)]);
        var root = await world.WaitForStatus(rootId, RunStatus.Completed, RunStatus.Failed);

        root.Status.Should().Be(RunStatus.Completed, root.Error?.Message);
        root.Tainted.Should().BeTrue();
        (await world.ReadTree(rootId)).Should().ContainSingle("the run budget allows no child run");
        (await world.ReadToolCalls(rootId)).Should().ContainSingle().Which.Status.Should().Be(ToolCallStatus.Failed);
        script.Requests[0].Should().Contain(message =>
            message.Role == "user"
            && message.Summary.Contains(RunReasons.BudgetExceeded, StringComparison.Ordinal)
            && message.Summary.Contains(nameof(DeploymentPolicy.MaxRunsPerDelegationTree), StringComparison.Ordinal));
    }

    [Fact]
    public async Task A_restarted_bot_mention_continues_the_same_child_and_writes_one_result()
    {
        var script = new ScriptedModel(
            [new TextOutput("Working"), new PauseOutput()],
            [new TextOutput("Research is done.")],
            [new TextOutput("I have the research.")]);
        await using var world = await RunWorld.Create(postgres, script);
        var researcherId = await world.NewBotBeneath(null, "Researcher");
        var first = world.StartHost();
        var threadId = await world.NewThread();
        var rootId = await world.PostReferenced(
            threadId,
            "Ask @Researcher.",
            [new MessageReferenceRequest(MessageReferenceKinds.Bot, researcherId, 4, 11)]);
        await script.Paused.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);
        var deadWorker = first.WorkerId;

        await first.Kill();
        world.StartHost();
        await world.ExpireLeaseOf(deadWorker, rootId);
        var root = await world.WaitForStatus(rootId, RunStatus.Completed, RunStatus.Failed);

        root.Status.Should().Be(RunStatus.Completed, root.Error?.Message);
        var tree = await world.ReadTree(rootId);
        tree.Should().HaveCount(2);
        var child = tree.Single(run => run.ParentRunId == rootId);
        (await world.ReadToolCalls(rootId)).Should().ContainSingle(call =>
            call.ToolName == BotMentionCall.Name
            && call.ChildRunId == child.Id
            && call.Status == ToolCallStatus.Completed);
        (await world.ReadEvents(rootId)).Count(stored => stored.Type == RunEventTypes.DelegationStarted)
            .Should().Be(1);
        var askingMessages = await world.ReadMessages(threadId);
        askingMessages.SelectMany(message => message.Parts).OfType<ToolCallPart>()
            .Should().ContainSingle(part => part.ToolName == DelegateTool.MessageBotName);
        askingMessages.SelectMany(message => message.Parts).OfType<ToolResultPart>()
            .Should().ContainSingle(part =>
                part.Result.GetString()!.Contains("Research is done.", StringComparison.Ordinal));
        var targetMain = await world.Transact(services => services.GetRequiredService<ThreadRepository>()
            .FindMainThread(researcherId, world.UserId, RunWorld.Token));
        targetMain.Should().NotBeNull();
        (await world.ReadMessages(targetMain!.Id)).Should().ContainSingle(message =>
            message.Parts.OfType<HandoffPart>().Any(part => part.ChildRunId == child.Id));
    }

    [Fact]
    public async Task A_cancelled_child_reconciles_the_parents_persisted_cancellation()
    {
        var script = new ScriptedModel([new PauseOutput()]);
        await using var world = await RunWorld.Create(postgres, script);
        var researcherId = await world.NewBotBeneath(null, "Researcher");
        var reviewerId = await world.NewBotBeneath(null, "Reviewer");
        var host = world.StartHost(options => options.WatchInterval = TimeSpan.FromDays(1));
        var rootId = await world.PostReferenced(
            await world.NewThread(),
            "Ask @Researcher and @Reviewer.",
            [
                new MessageReferenceRequest(MessageReferenceKinds.Bot, researcherId, 4, 11),
                new MessageReferenceRequest(MessageReferenceKinds.Bot, reviewerId, 20, 9),
            ]);
        await script.Paused.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);
        var child = (await world.ReadTree(rootId)).Single(run => run.ParentRunId == rootId);

        await world.Read(db => db.Runs.Where(run => run.Id == rootId)
            .ExecuteUpdateAsync(
                set => set.SetProperty(run => run.CancelRequestedAt, DateTimeOffset.UtcNow), RunWorld.Token));
        host.Services.GetRequiredService<RunSignal>().RequestCancel(child.Id);
        var root = await world.WaitForStatus(rootId, RunStatus.Cancelled, RunStatus.Completed, RunStatus.Failed);

        root.Status.Should().Be(RunStatus.Cancelled, root.Error?.Message);
        (await world.ReadTree(rootId)).Should().HaveCount(2, "the second mention must not start");
        script.Requests.Should().ContainSingle("the original bot must not continue after its persisted cancellation");
    }

    [Fact]
    public async Task A_rewritten_steering_mention_is_checked_again_before_the_recipient_runs()
    {
        var checkedRevision = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var releaseCheck = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var checks = 0;
        var judge = new ScriptedDecisionModel
        {
            Answer = async (request, cancellationToken) =>
            {
                if (Interlocked.Increment(ref checks) == 1)
                {
                    checkedRevision.TrySetResult();
                    await releaseCheck.Task.WaitAsync(cancellationToken);
                }

                return new DecisionAnswer(request.Questions.ToDictionary(
                    question => question.Name,
                    _ => new DecisionResult { Yes = 0.05 }), 10);
            },
        };
        var tools = new TestTools().AddGated("test.lookup", ToolSensitivity.Read);
        var script = new ScriptedModel(
            [new ToolCallOutput("lookup", "test_lookup")],
            [new TextOutput("The first turn finished.")]);
        await using var world = await RunWorld.Create(postgres, script, tools);
        await world.Grant("test.lookup", GrantEffect.Allow);
        var researcherId = await world.NewBotBeneath(null, "Researcher");
        await world.Read(db =>
        {
            db.BotRules.AddRange(
                new BotRule
                {
                    BotId = world.BotId,
                    Name = "Check requests",
                    Enabled = true,
                    Checkpoint = RuleCheckpoint.MessageArrives,
                    Effect = RuleEffect.Block,
                    Conditions =
                    [
                        new() { Kind = RuleConditionKind.TextContains, Entries = ["Ask"] },
                        new() { Kind = RuleConditionKind.Judged, Statement = "Refuse a request that is unsafe." },
                    ],
                },
                new BotRule
                {
                    BotId = world.BotId,
                    Name = "No blocked text",
                    Enabled = true,
                    Checkpoint = RuleCheckpoint.MessageArrives,
                    Effect = RuleEffect.Block,
                    Conditions = [new() { Kind = RuleConditionKind.TextContains, Entries = ["blocked"] }],
                });
            return Task.FromResult(true);
        });
        world.StartHost(replaceServices: judge.InEverySpace());
        var threadId = await world.NewThread();
        var rootId = await world.Post(threadId, "Start the lookup.");
        await tools.Paused.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);
        var pending = await world.PostRaw(
            threadId,
            "Ask @Researcher safely.",
            references: [new MessageReferenceRequest(MessageReferenceKinds.Bot, researcherId, 4, 11)]);
        pending.Problem.Should().Be(PostProblem.None);
        tools.OpenGate();
        await checkedRevision.Task.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

        try
        {
            var changed = await world.WithService<RunService, MessageChange>(service => service.ChangeText(
                threadId, pending.Message!.Id, "Ask blocked", null, world.UserId, RunWorld.Token));
            changed.Outcome.Should().Be(MessageChangeOutcome.Done);
        }
        finally
        {
            releaseCheck.TrySetResult();
        }

        var first = await world.WaitForStatus(rootId, RunStatus.Completed, RunStatus.Failed);
        first.Status.Should().Be(RunStatus.Completed);
        var deferred = (await world.ReadRuns(threadId)).Single(run => run.TriggerMessageId == pending.Message!.Id);
        var refused = await world.WaitForStatus(deferred.Id, RunStatus.Completed, RunStatus.Failed);
        refused.Status.Should().Be(RunStatus.Failed);
        refused.Error!.Code.Should().Be(RunRules.BlockedByRule);
        (await world.ReadTree(rootId)).Should().ContainSingle();
        (await world.ReadTree(deferred.Id)).Should().ContainSingle();
        script.Requests.Should().HaveCount(2);
        script.Requests.SelectMany(request => request).Should().NotContain(message =>
            message.Summary.Contains("blocked", StringComparison.Ordinal));
    }

    #endregion

    #region Access Checks

    [Fact]
    public async Task A_person_cannot_mention_a_bot_they_cannot_open_a_chat_with()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var pausedId = await world.NewBotBeneath(null, "Paused");
        await world.Read(db => db.Bots
            .Where(bot => bot.Id == pausedId)
            .ExecuteUpdateAsync(set => set.SetProperty(bot => bot.Status, BotStatus.Paused), RunWorld.Token));
        var threadId = await world.NewThread();

        var normalChat = await world.Transact(services => services.GetRequiredService<ThreadService>()
            .Create(pausedId, null, world.UserId, RunWorld.Token));
        var mentioned = await world.PostRaw(
            threadId,
            "Ask @Paused.",
            references: [new MessageReferenceRequest(MessageReferenceKinds.Bot, pausedId, 4, 7)]);

        normalChat.Should().BeNull();
        mentioned.Should().Match<MessagePost>(post =>
            post.Message == null
            && post.Run == null
            && post.Problem == PostProblem.Invalid
            && post.Detail == "You cannot mention a bot you cannot message.");
        (await world.ReadMessages(threadId)).Should().BeEmpty();
    }

    #endregion
}
