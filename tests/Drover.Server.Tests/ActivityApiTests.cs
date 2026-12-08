namespace Drover.Server.Tests;

/// <summary>
/// The activity reads over HTTP: pages of root runs, filters, and the calls waiting for the caller. A private run
/// stays hidden from another member and from an admin. Answering one call does not move the cursor, and a second
/// answer is refused.
/// </summary>
public sealed class ActivityApiTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Private Fields

    private static readonly DateTimeOffset started = new(2026, 12, 1, 15, 0, 0, TimeSpan.Zero);

    private static readonly int[] leadingRunNumbers = [44, 41, 40];

    #endregion

    #region Overrides

    protected override void ConfigureServices(IServiceCollection services) =>
        services.AddSingleton<IModelClientProvider>(_ => new ScriptedModelProvider(new ScriptedModel()));

    #endregion

    #region Runs

    [Fact]
    public async Task Pages_filters_hides_other_members_private_runs_and_handles_concurrent_approval()
    {
        var alice = await SeedPerson("alice");
        var bob = await SeedMember(alice.SpaceId, "bob", MembershipRole.Member);
        var asAlice = await SignIn(alice);
        var asBob = await SignIn(bob.Email, bob.Password);
        var helper = await CreateBot(asAlice, alice.SpaceId, "Helper");
        var scout = await CreateBot(asAlice, alice.SpaceId, "Scout");
        var ownThread = Guid.CreateVersion7();
        var sharedThread = Guid.CreateVersion7();
        var childThread = Guid.CreateVersion7();
        var bobThread = Guid.CreateVersion7();
        var scheduleId = Guid.CreateVersion7();
        var toolId = Guid.CreateVersion7();
        var callId = RunId(70);

        await InSpace(alice.SpaceId, alice.UserId, db =>
        {
            db.Threads.Add(Conversation(ownThread, alice.UserId, alice.UserId, helper));
            db.Threads.Add(Conversation(sharedThread, alice.UserId, Audience.Everyone, helper));
            db.Threads.Add(Conversation(childThread, alice.UserId, alice.UserId, helper));
            db.Tools.Add(Tool(toolId));

            for (var number = 1; number <= 31; number++)
            {
                db.Messages.Add(Note(MessageId(number), ownThread, alice.UserId, number, $"Ask {number}"));
                db.Runs.Add(Root(RunId(number), ownThread, helper, alice.UserId, MessageId(number), RunTrigger.Message, RunStatus.Completed));
            }

            db.Messages.Add(Note(MessageId(40), ownThread, alice.UserId, 40, "Review the day\nThen stop", scheduleId));
            db.Runs.Add(Root(
                RunId(40),
                ownThread,
                scout,
                alice.UserId,
                MessageId(40),
                RunTrigger.Schedule,
                RunStatus.Failed,
                new RunError("step_limit", "The run stopped because it took too many steps.")));
            db.Messages.Add(Note(MessageId(41), ownThread, alice.UserId, 41, "Hold on"));
            db.Runs.Add(Root(RunId(41), ownThread, helper, alice.UserId, MessageId(41), RunTrigger.Message, RunStatus.Waiting, waitingSince: started));
            db.Runs.Add(new Run
            {
                Id = RunId(45),
                ThreadId = childThread,
                BotId = helper,
                PrincipalUserId = alice.UserId,
                RootRunId = RunId(41),
                ParentRunId = RunId(41),
                Depth = 1,
                Trigger = RunTrigger.Delegation,
                Status = RunStatus.Running,
            });
            db.Messages.Add(Note(MessageId(44), sharedThread, Audience.Everyone, 1, "Shared ask"));
            db.Runs.Add(Root(RunId(44), sharedThread, helper, alice.UserId, MessageId(44), RunTrigger.Message, RunStatus.Completed));
            db.ToolCalls.Add(Call(callId, RunId(41), ownThread, alice.UserId, toolId, "shell.run"));
            return Task.FromResult(true);
        });

        await InSpace(alice.SpaceId, bob.UserId, db =>
        {
            db.Threads.Add(Conversation(bobThread, bob.UserId, bob.UserId, helper));
            db.Messages.Add(Note(MessageId(46), bobThread, bob.UserId, 1, "Bob's ask"));
            db.Runs.Add(Root(RunId(46), bobThread, helper, bob.UserId, MessageId(46), RunTrigger.Message, RunStatus.Completed));
            return Task.FromResult(true);
        });

        var visible = leadingRunNumbers.Concat(Enumerable.Range(1, 31).Reverse()).Select(RunId).ToArray();
        var path = $"{Space(alice.SpaceId)}/runs";
        var unknown = await asAlice.Get($"{path}?outcome=nope");
        var unknownStart = await asAlice.Get($"{path}?started=nope");
        var first = await GetFor<RunPage>(asAlice, path);
        var byBot = await GetFor<RunPage>(asAlice, $"{path}?botId={scout}&outcome=failed&started=schedule");
        var waiting = await GetFor<RunPage>(asAlice, $"{path}?waitingForMe=true");
        var bobSees = await GetFor<RunPage>(asBob, path);

        unknown.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        unknownStart.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(unknown)).Should().Be("Outcome is queued, running, waiting, completed, failed, or cancelled.");
        (await Title(unknownStart)).Should().Be("Started is message, schedule, delegation, or initiative.");
        first.Runs.Select(run => run.Id).Should().Equal(visible.Take(ActivityService.PageSize));
        first.Runs.Should().NotContain(run => run.Id == RunId(45) || run.Id == RunId(46));
        first.Next.Should().Be(visible[ActivityService.PageSize - 1]);
        byBot.Runs.Should().ContainSingle().Which.Asked.Should().Be("Review the day");
        byBot.Runs[0].Error!.Message.Should().Be("The run stopped because it took too many steps.");
        waiting.Runs.Select(run => run.Id).Should().Equal(RunId(41));
        bobSees.Runs.Select(run => run.Id).Should().Equal(RunId(46), RunId(44));

        var againClient = NewClient();
        againClient.TakeCookiesOf(asAlice);
        var decisions = await Task.WhenAll(
            asAlice.Post($"{Space(alice.SpaceId)}/tool-calls/{callId}/decision", new ToolDecisionRequest(true)),
            againClient.Post($"{Space(alice.SpaceId)}/tool-calls/{callId}/decision", new ToolDecisionRequest(false)));
        var second = await GetFor<RunPage>(asAlice, $"{path}?after={first.Next}");
        var stillWaiting = await GetFor<RunPage>(asAlice, $"{path}?waitingForMe=true");

        decisions.Select(response => response.StatusCode).Should().BeEquivalentTo([HttpStatusCode.OK, HttpStatusCode.Conflict]);
        second.Runs.Select(run => run.Id).Should().Equal(visible.Skip(ActivityService.PageSize));
        second.Runs.Select(run => run.Id).Intersect(first.Runs.Select(run => run.Id)).Should().BeEmpty();
        stillWaiting.Runs.Should().BeEmpty();
    }

    [Fact]
    public async Task An_admin_does_not_see_a_private_run_of_another_member()
    {
        var alice = await SeedPerson("alice");
        var admin = await SeedMember(alice.SpaceId, "admin", MembershipRole.Admin);
        var asAlice = await SignIn(alice);
        var asAdmin = await SignIn(admin.Email, admin.Password);
        var helper = await CreateBot(asAlice, alice.SpaceId, "Helper");
        var ownThread = Guid.CreateVersion7();
        var sharedThread = Guid.CreateVersion7();

        await InSpace(alice.SpaceId, alice.UserId, db =>
        {
            db.Threads.Add(Conversation(ownThread, alice.UserId, alice.UserId, helper));
            db.Threads.Add(Conversation(sharedThread, alice.UserId, Audience.Everyone, helper));
            db.Messages.Add(Note(MessageId(1), ownThread, alice.UserId, 1, "Private ask"));
            db.Messages.Add(Note(MessageId(2), sharedThread, Audience.Everyone, 1, "Shared ask"));
            db.Runs.Add(Root(RunId(1), ownThread, helper, alice.UserId, MessageId(1), RunTrigger.Message, RunStatus.Completed));
            db.Runs.Add(Root(RunId(2), sharedThread, helper, alice.UserId, MessageId(2), RunTrigger.Message, RunStatus.Completed));
            return Task.FromResult(true);
        });

        var listed = await GetFor<RunPage>(asAdmin, $"{Space(alice.SpaceId)}/runs");

        listed.Runs.Select(run => run.Id).Should().Equal(RunId(2));
        listed.Runs.Should().NotContain(run => run.Id == RunId(1));
    }

    [Fact]
    public async Task Waiting_lists_only_calls_the_caller_may_answer()
    {
        var alice = await SeedPerson("alice");
        var bob = await SeedMember(alice.SpaceId, "bob", MembershipRole.Member);
        var admin = await SeedMember(alice.SpaceId, "admin", MembershipRole.Admin);
        var asAlice = await SignIn(alice);
        var asBob = await SignIn(bob.Email, bob.Password);
        var asAdmin = await SignIn(admin.Email, admin.Password);
        var helper = await CreateBot(asAlice, alice.SpaceId, "Helper");
        var ownThread = Guid.CreateVersion7();
        var sharedThread = Guid.CreateVersion7();
        var bobThread = Guid.CreateVersion7();
        var toolId = Guid.CreateVersion7();

        await InSpace(alice.SpaceId, alice.UserId, db =>
        {
            db.Threads.Add(Conversation(ownThread, alice.UserId, alice.UserId, helper));
            db.Threads.Add(Conversation(sharedThread, alice.UserId, Audience.Everyone, helper));
            db.Tools.Add(Tool(toolId));
            AddWaiting(db, 1, ownThread, alice.UserId, helper, alice.UserId, toolId, "shell.run");
            AddWaiting(db, 2, ownThread, alice.UserId, helper, alice.UserId, toolId, "computer.handover");
            AddWaiting(db, 3, sharedThread, Audience.Everyone, helper, alice.UserId, toolId, "shell.run");
            AddWaiting(db, 4, sharedThread, Audience.Everyone, helper, alice.UserId, toolId, "computer.ask_secret");
            AddWaiting(db, 6, sharedThread, Audience.Everyone, helper, bob.UserId, toolId, "shell.run");
            return Task.FromResult(true);
        });

        await InSpace(alice.SpaceId, bob.UserId, db =>
        {
            db.Threads.Add(Conversation(bobThread, bob.UserId, bob.UserId, helper));
            AddWaiting(db, 5, bobThread, bob.UserId, helper, bob.UserId, toolId, "shell.run");
            return Task.FromResult(true);
        });

        var path = $"{Space(alice.SpaceId)}/runs/waiting";
        var owner = await GetFor<WaitingPage>(asAlice, path);
        var member = await GetFor<WaitingPage>(asBob, path);
        var asSpaceAdmin = await GetFor<WaitingPage>(asAdmin, path);

        owner.Calls.Select(call => call.Id).Should().Equal(RunId(1), RunId(2), RunId(3), RunId(4), RunId(6));
        owner.Calls.Single(call => call.Id == RunId(1)).Kind.Should().Be("approval");
        owner.Calls.Single(call => call.Id == RunId(2)).Kind.Should().Be("takeover");
        owner.Calls.Single(call => call.Id == RunId(4)).Kind.Should().Be("secret");
        owner.Next.Should().BeNull();
        JsonElement.Parse(owner.Calls[0].Arguments).GetProperty("command").GetString().Should().Be("ls");
        member.Calls.Select(call => call.Id).Should().Equal(RunId(5), RunId(6));
        asSpaceAdmin.Calls.Select(call => call.Id).Should().Equal(RunId(3), RunId(6));
        asSpaceAdmin.Calls.Should().NotContain(call => call.Kind == "secret");
        (await asAlice.Get($"{path}?after=not-a-cursor")).StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(await asAlice.Get($"{path}?after=not-a-cursor"))).Should().Be("The cursor is not one this list returned.");
    }

    [Fact]
    public async Task A_stranger_is_refused_and_a_bad_filter_is_refused()
    {
        var alice = await SeedPerson("alice");
        var eve = await SeedPerson("eve");
        var asAlice = await SignIn(alice);
        var asEve = await SignIn(eve);
        var runs = $"{Space(alice.SpaceId)}/runs";
        var waiting = $"{runs}/waiting";

        (await NewClient().Get(runs)).StatusCode.Should().Be(HttpStatusCode.Unauthorized);
        (await NewClient().Get(waiting)).StatusCode.Should().Be(HttpStatusCode.Unauthorized);
        (await asEve.Get(runs)).StatusCode.Should().Be(HttpStatusCode.NotFound);
        (await asEve.Get(waiting)).StatusCode.Should().Be(HttpStatusCode.NotFound);

        var badOutcome = await asAlice.Get($"{runs}?outcome=nope");
        var badStarted = await asAlice.Get($"{runs}?started=nope");

        badOutcome.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        badStarted.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(badOutcome)).Should().Be("Outcome is queued, running, waiting, completed, failed, or cancelled.");
        (await Title(badStarted)).Should().Be("Started is message, schedule, delegation, or initiative.");
    }

    #endregion

    #region Private Methods

    private async Task InSpace(Guid spaceId, Guid userId, Func<DroverDbContext, Task<bool>> work)
    {
        await using var scope = Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(spaceId, userId);
        await using var transaction = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        await work(scope.ServiceProvider.GetRequiredService<DroverDbContext>());
        await transaction.Commit(Token);
    }

    private Task<ApiClient> SignIn((string Email, string Password, Guid UserId, Guid SpaceId) person) =>
        SignIn(person.Email, person.Password);

    private async Task<ApiClient> SignIn(string email, string password)
    {
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        return client;
    }

    private static async Task<Guid> CreateBot(ApiClient client, Guid spaceId, string name)
    {
        var connection = await PostFor<ModelConnectionSummary>(
            client,
            $"{Space(spaceId)}/model-connections",
            new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, "Scripted", null, null, "scripted"));
        var bot = await PostFor<BotSummary>(client, $"{Space(spaceId)}/bots", new CreateBotRequest(name, "Answer briefly.", connection.Id, null));
        return bot.Id;
    }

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
        DateTimeOffset? waitingSince = null) => new()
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

    private static string Space(Guid spaceId) => $"/api/spaces/{spaceId}";

    private static async Task<string?> Title(HttpResponseMessage response) =>
        (await response.Content.ReadFromJsonAsync<JsonElement>(Token)).GetProperty("title").GetString();

    private static async Task<T> PostFor<T>(ApiClient client, string path, object body) =>
        await ReadAs<T>(await client.Post(path, body), HttpStatusCode.Created);

    private static async Task<T> GetFor<T>(ApiClient client, string path) =>
        await ReadAs<T>(await client.Get(path), HttpStatusCode.OK);

    private static async Task<T> ReadAs<T>(HttpResponseMessage response, HttpStatusCode expected)
    {
        response.StatusCode.Should().Be(expected, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    #endregion
}
