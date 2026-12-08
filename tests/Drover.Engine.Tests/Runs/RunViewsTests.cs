namespace Drover.Engine.Tests.Runs;

/// <summary>
/// The activity list on real PostgreSQL: root runs the caller can see, each filter, and a cursor that stays put when
/// a run changes. A private run of another member stays hidden, including from an admin.
/// </summary>
public sealed class RunViewsTests(PostgresServer postgres)
{
    #region Private Fields

    private static readonly DateTimeOffset started = new(2026, 12, 1, 15, 0, 0, TimeSpan.Zero);

    private static readonly int[] specialRunNumbers = [44, 43, 42, 41, 40];

    #endregion

    #region List

    [Fact]
    public async Task Each_filter_and_the_id_cursor_hide_another_members_private_runs()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var other = Guid.CreateVersion7();
        var scout = Guid.CreateVersion7();
        var scheduleId = Guid.CreateVersion7();
        var ownThread = Guid.CreateVersion7();
        var sharedThread = Guid.CreateVersion7();
        var childThread = Guid.CreateVersion7();
        var otherThread = Guid.CreateVersion7();
        var toolId = Guid.CreateVersion7();
        await AddPerson(world, other);

        await world.Transact(services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            db.Bots.Add(Bot(scout, "Scout", "scout", world.ConnectionId));
            db.Threads.Add(Conversation(ownThread, world.UserId, world.UserId, world.BotId));
            db.Threads.Add(Conversation(sharedThread, world.UserId, Audience.Everyone, world.BotId));
            db.Threads.Add(Conversation(childThread, world.UserId, world.UserId, world.BotId));
            db.Tools.Add(Tool(toolId));

            for (var number = 1; number <= 31; number++)
            {
                var runId = RunId(number);
                var messageId = MessageId(number);
                db.Messages.Add(Note(messageId, ownThread, world.UserId, number, $"Ask {number}"));
                db.Runs.Add(Root(runId, ownThread, world.BotId, world.UserId, messageId, RunTrigger.Message, RunStatus.Completed));
            }

            var scheduleMessage = MessageId(40);
            db.Messages.Add(Note(scheduleMessage, ownThread, world.UserId, 40, "Review the day\nThen stop", scheduleId));
            db.Runs.Add(Root(
                RunId(40),
                ownThread,
                scout,
                world.UserId,
                scheduleMessage,
                RunTrigger.Schedule,
                RunStatus.Failed,
                new RunError("step_limit", "The run stopped because it took too many steps.")));
            db.Messages.Add(Note(MessageId(42), ownThread, world.UserId, 42, "Hand this on"));
            db.Runs.Add(Root(RunId(42), ownThread, world.BotId, world.UserId, MessageId(42), RunTrigger.Delegation, RunStatus.Completed));
            db.Messages.Add(Note(MessageId(43), ownThread, world.UserId, 43, "Look around"));
            db.Runs.Add(Root(RunId(43), ownThread, world.BotId, world.UserId, MessageId(43), RunTrigger.Initiative, RunStatus.Completed));

            var waitingMessage = MessageId(41);
            db.Messages.Add(Note(waitingMessage, ownThread, world.UserId, 41, "Hold on"));
            db.Runs.Add(Root(RunId(41), ownThread, world.BotId, world.UserId, waitingMessage, RunTrigger.Message, RunStatus.Waiting, waitingSince: started));
            db.Runs.Add(new Run
            {
                Id = RunId(45),
                ThreadId = childThread,
                BotId = world.BotId,
                PrincipalUserId = world.UserId,
                RootRunId = RunId(41),
                ParentRunId = RunId(41),
                Depth = 1,
                Trigger = RunTrigger.Delegation,
                Status = RunStatus.Running,
            });

            var sharedMessage = MessageId(44);
            db.Messages.Add(Note(sharedMessage, sharedThread, Audience.Everyone, 1, "Shared ask"));
            db.Runs.Add(Root(RunId(44), sharedThread, world.BotId, world.UserId, sharedMessage, RunTrigger.Message, RunStatus.Waiting, waitingSince: started));
            db.ToolCalls.Add(Call(RunId(70), RunId(41), ownThread, world.UserId, toolId, "shell.run"));
            db.ToolCalls.Add(Call(RunId(71), RunId(44), sharedThread, Audience.Everyone, toolId, "shell.run"));
            return Task.FromResult(true);
        });

        await world.TransactAs(world.SpaceId, other, services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            db.Threads.Add(Conversation(otherThread, other, other, world.BotId));
            db.Messages.Add(Note(MessageId(46), otherThread, other, 1, "Bob's ask"));
            db.Runs.Add(Root(RunId(46), otherThread, world.BotId, other, MessageId(46), RunTrigger.Message, RunStatus.Completed));
            return Task.FromResult(true);
        });

        var visible = specialRunNumbers.Concat(Enumerable.Range(1, 31).Reverse()).Select(RunId).ToArray();
        var first = await List(world, world.UserId, admin: true);
        var byBot = await List(world, world.UserId, admin: true, botId: scout);
        var failed = await List(world, world.UserId, admin: true, outcome: RunStatus.Failed);
        var routines = await List(world, world.UserId, admin: true, started: RunTrigger.Schedule);
        var handed = await List(world, world.UserId, admin: true, started: RunTrigger.Delegation);
        var initiative = await List(world, world.UserId, admin: true, started: RunTrigger.Initiative);
        var asked = await List(world, world.UserId, admin: true, started: RunTrigger.Message);
        var messageIds = visible.Where(id => id != RunId(40) && id != RunId(42) && id != RunId(43)).ToArray();
        var waiting = await List(world, world.UserId, admin: true, waitingForCaller: true);
        var asMember = await List(world, other, admin: false);
        var memberWaiting = await List(world, other, admin: false, waitingForCaller: true);

        first.Runs.Select(run => run.Id).Should().Equal(visible.Take(ActivityService.PageSize));
        first.Next.Should().Be(visible[ActivityService.PageSize - 1]);
        first.Runs.Should().NotContain(run => run.Id == RunId(45) || run.Id == RunId(46));
        byBot.Runs.Should().ContainSingle().Which.Should().Match<RunRow>(run =>
            run.Id == RunId(40)
            && run.BotName == "Scout"
            && run.Status == "failed"
            && run.Started == "schedule"
            && run.ScheduleId == scheduleId
            && run.Asked == "Review the day"
            && run.Error!.Kind == "step_limit"
            && run.Error.Message == "The run stopped because it took too many steps."
            && run.StartedAt == started
            && run.FinishedAt == started.AddMinutes(2)
            && !run.WaitingForCaller);
        failed.Runs.Select(run => run.Id).Should().Equal(RunId(40));
        routines.Runs.Select(run => run.Id).Should().Equal(RunId(40));
        handed.Runs.Select(run => run.Id).Should().Equal(RunId(42));
        initiative.Runs.Select(run => run.Id).Should().Equal(RunId(43));
        asked.Runs.Select(run => run.Id).Should().Equal(messageIds.Take(ActivityService.PageSize));
        asked.Next.Should().Be(messageIds[ActivityService.PageSize - 1]);
        waiting.Runs.Select(run => run.Id).Should().Equal(RunId(44), RunId(41));
        waiting.Runs.Should().OnlyContain(run => run.WaitingForCaller);
        asMember.Runs.Select(run => run.Id).Should().Equal(RunId(46), RunId(44));
        asMember.Runs.Single(run => run.Id == RunId(44)).WaitingForCaller.Should().BeFalse();
        memberWaiting.Runs.Should().BeEmpty();

        await world.Transact(services => services.GetRequiredService<DroverDbContext>().Runs
            .Where(run => run.Id == RunId(31) || run.Id == RunId(41))
            .ExecuteUpdateAsync(
                set => set
                    .SetProperty(run => run.Status, RunStatus.Completed)
                    .SetProperty(run => run.FinishedAt, started.AddMinutes(3)),
                Token));

        var second = await List(world, world.UserId, admin: true, after: first.Next);
        var afterChange = await List(world, world.UserId, admin: true, waitingForCaller: true);

        second.Runs.Select(run => run.Id).Should().Equal(visible.Skip(ActivityService.PageSize));
        second.Next.Should().BeNull();
        second.Runs.Select(run => run.Id).Intersect(first.Runs.Select(run => run.Id)).Should().BeEmpty();
        afterChange.Runs.Select(run => run.Id).Should().Equal(RunId(44));
    }

    #endregion

    #region Waiting

    [Fact]
    public async Task Only_calls_the_caller_may_answer_are_listed_oldest_first()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var other = Guid.CreateVersion7();
        var ownThread = Guid.CreateVersion7();
        var sharedThread = Guid.CreateVersion7();
        var otherThread = Guid.CreateVersion7();
        var toolId = Guid.CreateVersion7();
        await AddPerson(world, other);

        await world.Transact(services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            db.Threads.Add(Conversation(ownThread, world.UserId, world.UserId, world.BotId));
            db.Threads.Add(Conversation(sharedThread, world.UserId, Audience.Everyone, world.BotId));
            db.Tools.Add(Tool(toolId));
            AddWaiting(db, 1, ownThread, world.UserId, world.BotId, world.UserId, toolId, "shell.run");
            AddWaiting(db, 2, ownThread, world.UserId, world.BotId, world.UserId, toolId, "computer.handover");
            AddWaiting(db, 3, sharedThread, Audience.Everyone, world.BotId, world.UserId, toolId, "shell.run");
            AddWaiting(db, 4, sharedThread, Audience.Everyone, world.BotId, world.UserId, toolId, "computer.ask_secret");
            AddWaiting(db, 6, sharedThread, Audience.Everyone, world.BotId, other, toolId, "shell.run");
            db.Runs.Add(Root(RunId(8), ownThread, world.BotId, world.UserId, null, RunTrigger.Message, RunStatus.Completed));
            db.ToolCalls.Add(Call(RunId(80), RunId(8), ownThread, world.UserId, toolId, "shell.run"));
            db.Runs.Add(Root(RunId(9), ownThread, world.BotId, world.UserId, null, RunTrigger.Message, RunStatus.Waiting, waitingSince: started, cancelRequested: true));
            db.ToolCalls.Add(Call(RunId(90), RunId(9), ownThread, world.UserId, toolId, "shell.run"));
            return Task.FromResult(true);
        });

        await world.TransactAs(world.SpaceId, other, services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            db.Threads.Add(Conversation(otherThread, other, other, world.BotId));
            AddWaiting(db, 5, otherThread, other, world.BotId, other, toolId, "shell.run");
            return Task.FromResult(true);
        });

        var owner = await Waiting(world, world.UserId, admin: true);
        var asMember = await Waiting(world, world.UserId, admin: false);
        var otherPerson = await Waiting(world, other, admin: false);

        owner.Select(call => call.Id).Should().Equal(RunId(1), RunId(2), RunId(3), RunId(4), RunId(6));
        owner.Single(call => call.Id == RunId(2)).Takeover.Should().BeTrue();
        owner.Where(call => call.Id != RunId(2)).Should().OnlyContain(call => !call.Takeover);
        owner.Should().OnlyContain(call => call.Since == started && call.BotName == "Helper");
        JsonElement.Parse(owner[0].Arguments).GetProperty("command").GetString().Should().Be("ls");
        asMember.Select(call => call.Id).Should().Equal(RunId(1), RunId(2), RunId(3), RunId(4));
        otherPerson.Select(call => call.Id).Should().Equal(RunId(5), RunId(6));
    }

    #endregion

    #region Private Methods

    private static async Task<RunPage> List(
        RunWorld world,
        Guid userId,
        bool admin,
        Guid? after = null,
        Guid? botId = null,
        RunStatus? outcome = null,
        RunTrigger? started = null,
        bool waitingForCaller = false) =>
        await world.TransactAs(world.SpaceId, userId, services => services.GetRequiredService<ActivityService>().ListRuns(
            userId,
            admin,
            after,
            botId,
            outcome,
            started,
            waitingForCaller,
            Token));

    private static Task<IReadOnlyList<WaitingOnCaller>> Waiting(RunWorld world, Guid userId, bool admin) =>
        world.TransactAs(world.SpaceId, userId, services => services.GetRequiredService<ActivityService>().ListWaiting(userId, admin, Token));

    private static Task<bool> AddPerson(RunWorld world, Guid userId) =>
        world.TransactAs(world.SpaceId, userId, services =>
        {
            services.GetRequiredService<DroverDbContext>().Users.Add(new User
            {
                Id = userId,
                UserName = $"user-{userId:N}",
                NormalizedUserName = $"USER-{userId:N}".ToUpperInvariant(),
                Email = $"{userId:N}@example.test",
                NormalizedEmail = $"{userId:N}@EXAMPLE.TEST".ToUpperInvariant(),
                DisplayName = "Other",
            });
            return Task.FromResult(true);
        });

    private static void AddWaiting(
        DroverDbContext db,
        int number,
        Guid threadId,
        Guid audience,
        Guid botId,
        Guid principal,
        Guid toolId,
        string toolName)
    {
        db.Runs.Add(Root(RunId(number), threadId, botId, principal, null, RunTrigger.Message, RunStatus.Waiting, waitingSince: started));
        db.ToolCalls.Add(Call(RunId(number), RunId(number), threadId, audience, toolId, toolName));
    }

    private static ChatThread Conversation(Guid id, Guid owner, Guid audience, Guid botId) => new()
    {
        Id = id,
        OwnerUserId = owner,
        AudienceUserId = audience,
        BotId = botId,
        LastActivityAt = started,
    };

    private static Bot Bot(Guid id, string name, string handle, Guid connectionId) => new()
    {
        Id = id,
        Name = name,
        Handle = handle,
        Model = "scripted",
        ModelConnectionId = connectionId,
    };

    private static Tool Tool(Guid id) => new()
    {
        Id = id,
        Name = "shell.run",
        Title = "Run a command",
        DefinitionHash = "test",
        SourceKind = ToolSourceKind.Builtin,
        InputSchema = JsonSerializer.SerializeToElement(new { }),
        FirstSeenAt = started,
        LastSeenAt = started,
    };

    private static Message Note(Guid id, Guid threadId, Guid audience, int position, string text, Guid? scheduleId = null) => new()
    {
        Id = id,
        ThreadId = threadId,
        AudienceUserId = audience,
        Position = position,
        Role = MessageRole.User,
        Parts = [new TextPart(text)],
        ScheduleId = scheduleId,
        CreatedAt = started,
    };

    private static Run Root(
        Guid id,
        Guid threadId,
        Guid botId,
        Guid principal,
        Guid? messageId,
        RunTrigger trigger,
        RunStatus status,
        RunError? error = null,
        DateTimeOffset? waitingSince = null,
        bool cancelRequested = false) => new()
        {
            Id = id,
            ThreadId = threadId,
            BotId = botId,
            PrincipalUserId = principal,
            RootRunId = id,
            Trigger = trigger,
            TriggerMessageId = messageId,
            Status = status,
            StatusReason = error?.Code,
            Error = error,
            StartedAt = started,
            FinishedAt = status is RunStatus.Completed or RunStatus.Failed ? started.AddMinutes(2) : null,
            WaitingSince = waitingSince,
            CancelRequestedAt = cancelRequested ? started : null,
        };

    private static ToolCall Call(Guid id, Guid runId, Guid threadId, Guid audience, Guid toolId, string toolName) => new()
    {
        Id = id,
        RunId = runId,
        ThreadId = threadId,
        AudienceUserId = audience,
        ToolId = toolId,
        ToolName = toolName,
        Arguments = JsonSerializer.SerializeToElement(new { command = "ls" }),
        Status = ToolCallStatus.PendingApproval,
        StartedAt = started,
    };

    private static Guid RunId(int number) => Guid.Parse($"0196f1a0-0000-7000-8000-{number:000000000000}");

    private static Guid MessageId(int number) => Guid.Parse($"0196f1a0-0000-7000-8001-{number:000000000000}");

    private static CancellationToken Token => TestContext.Current.CancellationToken;

    #endregion
}
