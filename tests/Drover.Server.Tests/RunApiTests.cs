namespace Drover.Server.Tests;

/// <summary>
/// Bots, threads, messages, runs, and cancel through the API, end to end over real PostgreSQL: the real worker and
/// agent runtime inside the server, with the scripted model in place of a provider.
/// </summary>
public sealed class RunApiTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Private Fields

    private static readonly TimeSpan patience = TimeSpan.FromSeconds(30);

    private ScriptedModel script = new();

    private ScriptedModelProvider? model;

    #endregion

    #region Overrides

    protected override void ConfigureServices(IServiceCollection services) =>
        services.AddSingleton<IModelClientProvider>(_ => model ??= new ScriptedModelProvider(script));

    #endregion

    #region Chat

    [Fact]
    public async Task Sending_a_message_starts_a_run_that_a_worker_finishes_and_the_reply_is_in_the_thread()
    {
        script = new ScriptedModel([new ToolCallOutput("c1", "time_now")], [new TextOutput("It is noon.")]);
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);

        var thread = await PostFor<ThreadSummary>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);
        var sent = await client.Post($"{Space(alice.SpaceId)}/threads/{thread.Id}/messages", new SendMessageRequest("What time is it?"));
        var accepted = (await sent.Content.ReadFromJsonAsync<SendMessageResponse>(Token))!;
        var run = await WaitForRun(client, alice.SpaceId, accepted.Run.Id, "completed", "failed");
        var messages = await GetFor<List<MessageResponse>>(client, $"{Space(alice.SpaceId)}/threads/{thread.Id}/messages");
        var threads = await GetFor<List<ThreadSummary>>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads");

        sent.StatusCode.Should().Be(HttpStatusCode.Accepted);
        accepted.Run.Status.Should().Be("queued");
        accepted.Message.Should().Match<MessageResponse>(message => message.Role == "user" && message.Position == 1);
        run.Status.Should().Be("completed", run.Error?.Message);
        run.Usage.Should().Be(new UsageTotals(20, 10, 0, 0m));
        messages.Select(message => message.Role).Should().Equal("user", "assistant", "tool", "assistant");
        messages[1].Parts.Should().ContainSingle(part => part.Kind == "tool_call" && part.ToolName == "time_now");
        messages[2].Parts.Should().ContainSingle(part => part.Kind == "tool_result" && !part.IsError && part.Result!.Contains("utc"));
        messages[3].Parts.Should().ContainSingle(part => part.Kind == "text" && part.Text == "It is noon.");
        threads.Should().ContainSingle().Which.Should().Match<ThreadSummary>(found =>
            found.Id == thread.Id && found.Title == "What time is it?" && !found.IsShared && found.ActiveRunId == null);
        var automationTools = AutomationTools.AllowedByDefault.Concat(AutomationTools.AskedByDefault)
            .Select(BuiltinTool.ModelName);
        model!.ToolsOffered[0].Should().BeEquivalentTo(
            ["time_now", "conversation_show", "conversation_reply_to", "crew_list", "crew_add", "crew_change", "crew_remove",
                "plan_read", "plan_update", "conversation_read", "conversation_search", LookupTools.ReadResultName, .. automationTools],
            "a new bot at the top starts with these");
    }

    [Fact]
    public async Task The_longest_message_fits_the_request_limit_even_when_every_character_is_escaped()
    {
        script = new ScriptedModel([new TextOutput("Read it.")]);
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        var thread = await PostFor<ThreadSummary>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);

        // The serializer writes '<' as six bytes, the most any character costs.
        var text = new string('<', RunService.MaxMessageLength);
        var body = JsonSerializer.SerializeToUtf8Bytes(new SendMessageRequest(text));
        var content = new ByteArrayContent(body);
        content.Headers.ContentType = new("application/json");
        var sent = await client.PostContent($"{Space(alice.SpaceId)}/threads/{thread.Id}/messages", content);

        body.Length.Should().BeGreaterThan(500_000);
        sent.StatusCode.Should().Be(HttpStatusCode.Accepted, await sent.Content.ReadAsStringAsync(Token));
    }

    [Fact]
    public async Task A_thread_shows_its_active_run_and_keeps_a_message_sent_meanwhile_for_the_next_run()
    {
        script = new ScriptedModel([new TextOutput("Thinking"), new PauseOutput()], [new TextOutput("Second answer.")]);
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        var thread = await PostFor<ThreadSummary>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads", new CreateThreadRequest("Plans"), HttpStatusCode.Created);
        var first = await PostFor<SendMessageResponse>(client, $"{Space(alice.SpaceId)}/threads/{thread.Id}/messages", new SendMessageRequest("First"), HttpStatusCode.Accepted);
        await script.Paused.WaitAsync(patience, Token);

        var during = await GetFor<ThreadSummary>(client, $"{Space(alice.SpaceId)}/threads/{thread.Id}");
        var second = await PostFor<SendMessageResponse>(
            client,
            $"{Space(alice.SpaceId)}/threads/{thread.Id}/messages",
            new SendMessageRequest("Second", BusyModes.Queue),
            HttpStatusCode.Accepted);
        var unknownMode = await client.Post($"{Space(alice.SpaceId)}/threads/{thread.Id}/messages", new SendMessageRequest("Third", "later"));
        var pending = await GetFor<List<MessageResponse>>(client, $"{Space(alice.SpaceId)}/threads/{thread.Id}/messages");
        var cancelled = await client.Post($"{Space(alice.SpaceId)}/runs/{first.Run.Id}/cancel");
        var run = await WaitForRun(client, alice.SpaceId, first.Run.Id, "cancelled", "completed", "failed");
        var next = await WaitForNextRun(client, alice.SpaceId, thread.Id, first.Run.Id);
        await WaitForRun(client, alice.SpaceId, next, "completed", "failed");
        var after = await GetFor<ThreadSummary>(client, $"{Space(alice.SpaceId)}/threads/{thread.Id}");
        var messages = await GetFor<List<MessageResponse>>(client, $"{Space(alice.SpaceId)}/threads/{thread.Id}/messages");

        during.ActiveRunId.Should().Be(first.Run.Id);
        during.Title.Should().Be("Plans", "a title the person gave is kept");
        second.Run.Id.Should().Be(first.Run.Id, "the answer names the run under way");
        second.Message.Position.Should().BeNull("the message is stored and waits");
        unknownMode.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        pending[^1].Should().Match<MessageResponse>(message => message.Id == second.Message.Id && message.Position == null && !message.Steers);
        cancelled.StatusCode.Should().Be(HttpStatusCode.OK);
        run.Status.Should().Be("cancelled");
        run.StatusReason.Should().Be("cancelled_by_user");
        after.ActiveRunId.Should().BeNull();
        messages.Should().OnlyContain(message => message.Position != null);
        messages[^1].Parts.Should().ContainSingle(part => part.Text == "Second answer.");
    }

    [Fact]
    public async Task A_queued_message_can_be_promoted_to_steer_only_by_the_run_principal()
    {
        var resume = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        script = new ScriptedModel(
            [new WaitForInput(resume.Task), new ToolCallOutput("c1", "time_now")],
            [new TextOutput("Second answer.")]);
        var alice = await SeedPerson("alice");
        var bob = await SeedMember(alice.SpaceId, "bob", MembershipRole.Member);
        var client = await SignIn(alice);
        var asBob = NewClient();
        await asBob.SignIn(bob.Email, bob.Password);
        var bot = await CreateBot(client, alice.SpaceId);
        var thread = await PostFor<ThreadSummary>(
            client,
            $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads",
            new CreateThreadRequest("Plans"),
            HttpStatusCode.Created);
        await ShareThread(alice.SpaceId, alice.UserId, thread.Id);
        var first = await PostFor<SendMessageResponse>(
            client,
            $"{Space(alice.SpaceId)}/threads/{thread.Id}/messages",
            new SendMessageRequest("First"),
            HttpStatusCode.Accepted);
        await script.Paused.WaitAsync(patience, Token);
        var second = await PostFor<SendMessageResponse>(
            client,
            $"{Space(alice.SpaceId)}/threads/{thread.Id}/messages",
            new SendMessageRequest("Second", BusyModes.Queue),
            HttpStatusCode.Accepted);

        var steerPath = $"{Space(alice.SpaceId)}/threads/{thread.Id}/messages/{second.Message.Id}/steer";
        second.Message.SteerableRunId.Should().Be(first.Run.Id);
        var path = $"{Space(alice.SpaceId)}/threads/{thread.Id}/messages";
        var forAlice = await GetFor<List<MessageResponse>>(client, path);
        var forBob = await GetFor<List<MessageResponse>>(asBob, path);
        forAlice.Single(message => message.Id == second.Message.Id).SteerableRunId.Should().Be(first.Run.Id);
        forBob.Single(message => message.Id == second.Message.Id).SteerableRunId.Should().BeNull();
        var byAnotherMember = await asBob.Post($"{steerPath}?runId={first.Run.Id}");
        var wrongRun = await client.Post($"{steerPath}?runId={Guid.CreateVersion7()}");
        var alreadySent = await client.Post(
            $"{Space(alice.SpaceId)}/threads/{thread.Id}/messages/{first.Message.Id}/steer?runId={first.Run.Id}");
        var unsigned = await client.PostWithoutToken($"{steerPath}?runId={first.Run.Id}");
        var api = new DroverApi(NewRelay(client)) { AntiforgeryToken = client.Cookie("XSRF-TOKEN") };
        var promoted = await api.SteerMessage(alice.SpaceId, thread.Id, second.Message.Id, first.Run.Id, Token);
        var promotedAgain = await api.SteerMessage(alice.SpaceId, thread.Id, second.Message.Id, first.Run.Id, Token);
        var pending = await GetFor<List<MessageResponse>>(client, $"{Space(alice.SpaceId)}/threads/{thread.Id}/messages");

        second.Message.Should().Match<MessageResponse>(message => message.Position == null && !message.Steers);
        byAnotherMember.StatusCode.Should().Be(HttpStatusCode.Forbidden, "only the message author and run principal may steer");
        wrongRun.StatusCode.Should().Be(HttpStatusCode.NotFound, "an unrelated run id reveals nothing");
        alreadySent.StatusCode.Should().Be(HttpStatusCode.Conflict, "only a message still pending can be promoted");
        unsigned.StatusCode.Should().Be(HttpStatusCode.BadRequest, "a state-changing request needs the antiforgery token");
        promoted.Should().Match<MessageResponse>(message => message.Id == second.Message.Id && message.Position == null && message.Steers);
        promotedAgain.Should().BeEquivalentTo(promoted, "repeating the promotion changes no message or run");
        pending.Where(message => message.Id == second.Message.Id).Should().BeEquivalentTo(
            [promoted],
            options => options.Excluding(message => message.Reactions));

        resume.SetResult();
        var finished = await WaitForRun(client, alice.SpaceId, first.Run.Id, "completed", "failed");
        finished.Status.Should().Be("completed");
        script.Requests.Should().HaveCount(2);
        script.Requests[^1].Should().ContainSingle(message => message.Summary == "Second");
        var messages = await GetFor<List<MessageResponse>>(client, $"{Space(alice.SpaceId)}/threads/{thread.Id}/messages");
        messages.Should().ContainSingle(message => message.Id == second.Message.Id);
    }

    [Fact]
    public async Task A_person_answers_an_approval_through_the_api_and_the_run_goes_on()
    {
        script = new ScriptedModel(
            [new ToolCallOutput("c1", "crew_add", """{"name":"Scout","description":"Finds sources.","instructions":"Search."}""")],
            [new TextOutput("Scout is ready.")]);
        var alice = await SeedPerson("alice");
        var member = await SeedMember(alice.SpaceId, "member", MembershipRole.Member);
        var client = await SignIn(alice);
        var asMember = NewClient();
        await asMember.SignIn(member.Email, member.Password);
        var bot = await CreateBot(client, alice.SpaceId);
        var thread = await PostFor<ThreadSummary>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);
        var sent = await PostFor<SendMessageResponse>(client, $"{Space(alice.SpaceId)}/threads/{thread.Id}/messages", new SendMessageRequest("Make a Scout bot."), HttpStatusCode.Accepted);
        var waiting = await WaitForRun(client, alice.SpaceId, sent.Run.Id, "waiting", "completed", "failed");
        var asked = (await GetFor<List<MessageResponse>>(client, $"{Space(alice.SpaceId)}/threads/{thread.Id}/messages"))
            .SelectMany(message => message.Parts).Single(part => part.Kind == "tool_call");

        var byMember = await asMember.Post($"{Space(alice.SpaceId)}/tool-calls/{asked.ToolCallId}/decision", new ToolDecisionRequest(true));
        var unsigned = await client.PostWithoutToken($"{Space(alice.SpaceId)}/tool-calls/{asked.ToolCallId}/decision", new ToolDecisionRequest(true));
        var unknown = await client.Post($"{Space(alice.SpaceId)}/tool-calls/{Guid.CreateVersion7()}/decision", new ToolDecisionRequest(true));
        var approved = await client.Post($"{Space(alice.SpaceId)}/tool-calls/{asked.ToolCallId}/decision", new ToolDecisionRequest(true));
        var again = await client.Post($"{Space(alice.SpaceId)}/tool-calls/{asked.ToolCallId}/decision", new ToolDecisionRequest(false));
        var run = await WaitForRun(client, alice.SpaceId, sent.Run.Id, "completed", "failed");

        waiting.Should().Match<RunSummary>(found => found.Status == "waiting" && found.StatusReason == "awaiting_approval");
        byMember.StatusCode.Should().Be(HttpStatusCode.NotFound, "a member cannot see a call in another member's private thread");
        unsigned.StatusCode.Should().Be(HttpStatusCode.BadRequest, "a state-changing request needs the antiforgery token");
        unknown.StatusCode.Should().Be(HttpStatusCode.NotFound);
        approved.StatusCode.Should().Be(HttpStatusCode.OK);
        again.StatusCode.Should().Be(HttpStatusCode.Conflict, "a call is answered once");
        run.Status.Should().Be("completed", run.Error?.Message);
        (await GetFor<List<MessageResponse>>(client, $"{Space(alice.SpaceId)}/threads/{thread.Id}/messages"))
            .SelectMany(message => message.Parts).Should().ContainSingle(part => part.Kind == "tool_result" && !part.IsError);
    }

    [Fact]
    public async Task An_empty_or_oversized_message_is_refused_and_nothing_is_stored()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        var thread = await PostFor<ThreadSummary>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);

        var empty = await client.Post($"{Space(alice.SpaceId)}/threads/{thread.Id}/messages", new SendMessageRequest("  "));
        var missing = await client.Post($"{Space(alice.SpaceId)}/threads/{Guid.CreateVersion7()}/messages", new SendMessageRequest("Hello"));
        var unsigned = await client.PostWithoutToken($"{Space(alice.SpaceId)}/threads/{thread.Id}/messages", new SendMessageRequest("Hello"));

        empty.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        missing.StatusCode.Should().Be(HttpStatusCode.NotFound);
        unsigned.StatusCode.Should().Be(HttpStatusCode.BadRequest, "a state-changing request needs the antiforgery token");
        (await GetFor<List<MessageResponse>>(client, $"{Space(alice.SpaceId)}/threads/{thread.Id}/messages")).Should().BeEmpty();
    }

    #endregion

    #region Bots

    [Fact]
    public async Task An_admin_creates_a_bot_and_a_member_can_see_it_but_not_create_one()
    {
        var alice = await SeedPerson("alice");
        var member = await SeedMember(alice.SpaceId, "member", MembershipRole.Member);
        var asOwner = await SignIn(alice);
        var asMember = NewClient();
        await asMember.SignIn(member.Email, member.Password);
        var connection = await CreateConnection(asOwner, alice.SpaceId);

        var created = await asOwner.Post($"{Space(alice.SpaceId)}/bots", new CreateBotRequest("Atlas", "Be brief.", connection.Id, null));
        var bot = (await created.Content.ReadFromJsonAsync<BotSummary>(Token))!;
        var refused = await asMember.Post($"{Space(alice.SpaceId)}/bots", new CreateBotRequest("Mine", string.Empty, connection.Id, null));
        var unnamed = await asOwner.Post($"{Space(alice.SpaceId)}/bots", new CreateBotRequest(" ", string.Empty, connection.Id, null));
        var elsewhere = await asOwner.Post($"{Space(alice.SpaceId)}/bots", new CreateBotRequest("Lost", string.Empty, Guid.CreateVersion7(), null));
        var listed = await GetFor<List<BotSummary>>(asMember, $"{Space(alice.SpaceId)}/bots");
        var second = await PostFor<BotSummary>(asOwner, $"{Space(alice.SpaceId)}/bots", new CreateBotRequest("Atlas", string.Empty, connection.Id, "other-model"), HttpStatusCode.Created);

        created.StatusCode.Should().Be(HttpStatusCode.Created);
        bot.Should().Match<BotSummary>(found => found.Name == "Atlas" && found.Handle == "atlas" && found.Model == "scripted" && found.Status == "active");
        refused.StatusCode.Should().Be(HttpStatusCode.Forbidden);
        unnamed.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        elsewhere.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        listed.Should().ContainSingle(found => found.Id == bot.Id);
        second.Should().Match<BotSummary>(found => found.Handle == "atlas-2" && found.Model == "other-model");
    }

    #endregion

    #region Access

    [Fact]
    public async Task Another_member_cannot_read_or_post_to_a_private_thread_and_a_person_outside_the_space_gets_404()
    {
        script = new ScriptedModel([new TextOutput("Private answer.")]);
        var alice = await SeedPerson("alice");
        var member = await SeedMember(alice.SpaceId, "member", MembershipRole.Member);
        var outsider = await SeedPerson("outsider");
        var asOwner = await SignIn(alice);
        var asMember = NewClient();
        await asMember.SignIn(member.Email, member.Password);
        var asOutsider = await SignIn(outsider);
        var bot = await CreateBot(asOwner, alice.SpaceId);
        var thread = await PostFor<ThreadSummary>(asOwner, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);
        var sent = await PostFor<SendMessageResponse>(asOwner, $"{Space(alice.SpaceId)}/threads/{thread.Id}/messages", new SendMessageRequest("A private question"), HttpStatusCode.Accepted);
        await WaitForRun(asOwner, alice.SpaceId, sent.Run.Id, "completed", "failed");

        var memberThread = await asMember.Get($"{Space(alice.SpaceId)}/threads/{thread.Id}");
        var memberMessages = await asMember.Get($"{Space(alice.SpaceId)}/threads/{thread.Id}/messages");
        var memberPost = await asMember.Post($"{Space(alice.SpaceId)}/threads/{thread.Id}/messages", new SendMessageRequest("Let me in"));
        var memberThreads = await GetFor<List<ThreadSummary>>(asMember, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads");
        var memberCancel = await asMember.Post($"{Space(alice.SpaceId)}/runs/{sent.Run.Id}/cancel");
        var memberRun = await asMember.Get($"{Space(alice.SpaceId)}/runs/{sent.Run.Id}");
        var admin = await SeedMember(alice.SpaceId, "admin", MembershipRole.Admin);
        var asAdmin = NewClient();
        await asAdmin.SignIn(admin.Email, admin.Password);
        var adminRun = await asAdmin.Get($"{Space(alice.SpaceId)}/runs/{sent.Run.Id}");
        var adminThread = await asAdmin.Get($"{Space(alice.SpaceId)}/threads/{thread.Id}");
        var outsiderThread = await asOutsider.Get($"{Space(alice.SpaceId)}/threads/{thread.Id}");
        var outsiderRun = await asOutsider.Get($"{Space(alice.SpaceId)}/runs/{sent.Run.Id}");
        var outsiderOwnSpace = await asOutsider.Get($"{Space(outsider.SpaceId)}/runs/{sent.Run.Id}");
        var outsiderCancel = await asOutsider.Post($"{Space(outsider.SpaceId)}/runs/{sent.Run.Id}/cancel");

        memberThread.StatusCode.Should().Be(HttpStatusCode.NotFound);
        memberMessages.StatusCode.Should().Be(HttpStatusCode.NotFound);
        memberPost.StatusCode.Should().Be(HttpStatusCode.NotFound);
        memberThreads.Should().BeEmpty();
        memberCancel.StatusCode.Should().Be(HttpStatusCode.NotFound, "a member who cannot see the thread learns nothing about its run, not even that it exists");
        memberRun.StatusCode.Should().Be(HttpStatusCode.NotFound, "a run id tells a member nothing about another member's private thread");
        adminRun.StatusCode.Should().Be(HttpStatusCode.OK, "an admin sees activity and cost");
        adminThread.StatusCode.Should().Be(HttpStatusCode.NotFound, "and still cannot read the private thread itself");
        outsiderThread.StatusCode.Should().Be(HttpStatusCode.NotFound);
        outsiderRun.StatusCode.Should().Be(HttpStatusCode.NotFound);
        outsiderOwnSpace.StatusCode.Should().Be(HttpStatusCode.NotFound, "a run id from another space finds nothing in one's own");
        outsiderCancel.StatusCode.Should().Be(HttpStatusCode.NotFound);
        (await GetFor<List<MessageResponse>>(asOwner, $"{Space(alice.SpaceId)}/threads/{thread.Id}/messages")).Should().HaveCount(2);
    }

    [Fact]
    public async Task A_threads_tool_events_come_back_redacted_run_by_run_and_only_to_those_who_can_read_the_thread()
    {
        // A key-shaped value made up for this test; the redactor knows the shape.
        var key = $"ghp_{Convert.ToHexString(RandomNumberGenerator.GetBytes(20))}";
        script = new ScriptedModel(
            [new ToolCallOutput("c1", "time_now", $$"""{"time_zone":"{{key}}"}""")],
            [new TextOutput("Done.")],
            [new ToolCallOutput("c2", "time_now")],
            [new TextOutput("Noon.")]);
        var alice = await SeedPerson("alice");
        var member = await SeedMember(alice.SpaceId, "member", MembershipRole.Member);
        var admin = await SeedMember(alice.SpaceId, "admin", MembershipRole.Admin);
        var outsider = await SeedPerson("outsider");
        var asOwner = await SignIn(alice);
        var asMember = NewClient();
        await asMember.SignIn(member.Email, member.Password);
        var asAdmin = NewClient();
        await asAdmin.SignIn(admin.Email, admin.Password);
        var asOutsider = await SignIn(outsider);
        var bot = await CreateBot(asOwner, alice.SpaceId);
        var thread = await PostFor<ThreadSummary>(asOwner, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);
        var first = await PostFor<SendMessageResponse>(asOwner, $"{Space(alice.SpaceId)}/threads/{thread.Id}/messages", new SendMessageRequest("Which zone?"), HttpStatusCode.Accepted);
        await WaitForRun(asOwner, alice.SpaceId, first.Run.Id, "completed", "failed");
        var second = await PostFor<SendMessageResponse>(asOwner, $"{Space(alice.SpaceId)}/threads/{thread.Id}/messages", new SendMessageRequest("And now?"), HttpStatusCode.Accepted);
        await WaitForRun(asOwner, alice.SpaceId, second.Run.Id, "completed", "failed");
        var path = $"{Space(alice.SpaceId)}/threads/{thread.Id}/tool-events";

        var response = await asOwner.Get(path);
        var body = await response.Content.ReadAsStringAsync(Token);
        var events = (await response.Content.ReadFromJsonAsync<List<RunEventResponse>>(Token))!;
        var requested = events.Where(found => found.Type == RunEventTypes.ToolRequested).Select(RunEventTypes.Read<ToolRequested>).ToList();
        var completed = events.Where(found => found.Type == RunEventTypes.ToolCompleted).Select(RunEventTypes.Read<ToolCompleted>).ToList();
        var calls = (await GetFor<List<MessageResponse>>(asOwner, $"{Space(alice.SpaceId)}/threads/{thread.Id}/messages"))
            .SelectMany(message => message.Parts).Where(part => part.Kind == "tool_call").Select(part => part.ToolCallId!.Value).ToList();

        response.StatusCode.Should().Be(HttpStatusCode.OK);
        events.Select(found => found.RunId).Distinct().Should().Equal(first.Run.Id, second.Run.Id);
        events.Should().OnlyContain(found => found.Type.StartsWith("tool.", StringComparison.Ordinal), "only what the tool cards are built from");
        events.Where(found => found.RunId == first.Run.Id).Select(found => found.Type)
            .Should().Equal(RunEventTypes.ToolRequested, RunEventTypes.ToolStarted, RunEventTypes.ToolCompleted);
        events.GroupBy(found => found.RunId).Should().OnlyContain(run => run.Select(found => found.Seq).SequenceEqual(run.Select(found => found.Seq).Order()));
        requested.Select(call => call.ToolCallId).Should().Equal(calls, "each card is found by the id of the call part in the messages");
        requested.Should().OnlyContain(call => call.ToolName == "time.now");
        requested[0].Arguments.Should().Contain(Redactor.Mark);
        completed[0].Preview.Should().Contain(Redactor.Mark);
        body.Should().NotContain(key, "arguments and results were stored redacted, and are returned as stored");
        (await asMember.Get(path)).StatusCode.Should().Be(HttpStatusCode.NotFound, "a member cannot read another member's private thread");
        (await asAdmin.Get(path)).StatusCode.Should().Be(HttpStatusCode.NotFound, "nor can an admin: reading tool events is reading the thread");
        (await asOutsider.Get(path)).StatusCode.Should().Be(HttpStatusCode.NotFound);
        (await asOutsider.Get($"{Space(outsider.SpaceId)}/threads/{thread.Id}/tool-events")).StatusCode.Should().Be(HttpStatusCode.NotFound);
        (await asOwner.Get($"{Space(alice.SpaceId)}/threads/{Guid.CreateVersion7()}/tool-events")).StatusCode.Should().Be(HttpStatusCode.NotFound);
    }

    [Fact]
    public async Task Posting_into_a_delegation_conversation_answers_409_with_a_sentence_and_another_space_gets_404()
    {
        var alice = await SeedPerson("alice");
        var member = await SeedMember(alice.SpaceId, "member", MembershipRole.Member);
        var outsider = await SeedPerson("outsider");
        var asOwner = await SignIn(alice);
        var asMember = NewClient();
        await asMember.SignIn(member.Email, member.Password);
        var asOutsider = await SignIn(outsider);
        var space = Space(alice.SpaceId);
        var connection = await CreateConnection(asOwner, alice.SpaceId);
        var lead = await PostFor<BotSummary>(asOwner, $"{space}/bots",
            new CreateBotRequest("Lead", "Hand work down.", connection.Id, null), HttpStatusCode.Created);
        var helper = await PostFor<BotSummary>(asOwner, $"{space}/bots",
            new CreateBotRequest("Helper", "Answer briefly.", connection.Id, null, lead.Id), HttpStatusCode.Created);
        await Grant(alice.SpaceId, alice.UserId, lead.Id, DelegateTool.Name);
        var thread = await PostFor<ThreadSummary>(asOwner, $"{space}/bots/{lead.Id}/threads",
            new CreateThreadRequest(null), HttpStatusCode.Created);
        script.Then(
            [new ToolCallOutput("d1", DelegateTool.Name, JsonSerializer.Serialize(
                new { bot_id = helper.Id, task = "Say what you found." }))],
            [new TextOutput("The helper's answer.")],
            [new TextOutput("Done.")]);
        var sent = await PostFor<SendMessageResponse>(asOwner, $"{space}/threads/{thread.Id}/messages",
            new SendMessageRequest("Ask the helper."), HttpStatusCode.Accepted);
        await WaitForRun(asOwner, alice.SpaceId, sent.Run.Id, "completed");

        var child = await DelegationChild(alice.SpaceId, alice.UserId);
        var messagesPath = $"{space}/threads/{child.ThreadId}";
        var retryPath = $"{space}/runs/{child.RunId}/retry";

        HttpResponseMessage[] writes =
        [
            await asOwner.Post($"{messagesPath}/messages", new SendMessageRequest("Let me help.")),
            await asOwner.Post($"{messagesPath}/messages/{child.ReplyId}/regenerate"),
            await asOwner.Post($"{messagesPath}/messages/{child.TaskId}/edit",
                new EditMessageRequest("Change the task.")),
            await asOwner.Post($"{messagesPath}/messages/{child.TaskId}/show"),
            await asOwner.Post(retryPath),
        ];

        for (var index = 0; index < writes.Length; index++)
        {
            writes[index].StatusCode.Should().Be(HttpStatusCode.Conflict,
                $"write {index} into a bot's conversation is refused");
        }

        foreach (var response in writes)
        {
            using var body = JsonDocument.Parse(await response.Content.ReadAsStringAsync(Token));
            body.RootElement.GetProperty("title").GetString().Should().Be(RunService.HandoffIsReadOnly);
        }

        HttpResponseMessage[] memberWrites =
        [
            await asMember.Post($"{messagesPath}/messages", new SendMessageRequest("Let me in")),
            await asMember.Post($"{messagesPath}/messages/{child.ReplyId}/regenerate"),
            await asMember.Post($"{messagesPath}/messages/{child.TaskId}/edit", new EditMessageRequest("Let me in")),
            await asMember.Post($"{messagesPath}/messages/{child.TaskId}/show"),
            await asMember.Post(retryPath),
        ];
        var outsiderSpace = Space(outsider.SpaceId);
        HttpResponseMessage[] outsiderWrites =
        [
            await asOutsider.Post($"{outsiderSpace}/threads/{child.ThreadId}/messages",
                new SendMessageRequest("Let me in")),
            await asOutsider.Post($"{outsiderSpace}/threads/{child.ThreadId}/messages/{child.ReplyId}/regenerate"),
            await asOutsider.Post($"{outsiderSpace}/threads/{child.ThreadId}/messages/{child.TaskId}/edit",
                new EditMessageRequest("Let me in")),
            await asOutsider.Post($"{outsiderSpace}/threads/{child.ThreadId}/messages/{child.TaskId}/show"),
            await asOutsider.Post($"{outsiderSpace}/runs/{child.RunId}/retry"),
        ];

        memberWrites.Should().OnlyContain(response => response.StatusCode == HttpStatusCode.NotFound,
            "someone outside the audience learns nothing about the conversation");
        outsiderWrites.Should().OnlyContain(response => response.StatusCode == HttpStatusCode.NotFound,
            "another space cannot reach the conversation or its run");
    }

    #endregion

    #region Test Setup

    private static string Space(Guid spaceId) => $"/api/spaces/{spaceId}";

    private async Task<ApiClient> SignIn((string Email, string Password, Guid UserId, Guid SpaceId) person)
    {
        var client = NewClient();
        (await client.SignIn(person.Email, person.Password)).EnsureSuccessStatusCode();
        return client;
    }

    private static Task<ModelConnectionSummary> CreateConnection(ApiClient client, Guid spaceId) =>
        PostFor<ModelConnectionSummary>(
            client,
            $"{Space(spaceId)}/model-connections",
            new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, "Scripted", null, null, "scripted"),
            HttpStatusCode.Created);

    private static async Task<BotSummary> CreateBot(ApiClient client, Guid spaceId)
    {
        var connection = await CreateConnection(client, spaceId);
        return await PostFor<BotSummary>(client, $"{Space(spaceId)}/bots", new CreateBotRequest("Helper", "Answer briefly.", connection.Id, null), HttpStatusCode.Created);
    }

    private async Task Grant(Guid spaceId, Guid userId, Guid botId, string toolName)
    {
        await using var scope = Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(spaceId, userId);
        await using var work = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        var db = scope.ServiceProvider.GetRequiredService<DroverDbContext>();
        var tool = await db.Tools.SingleAsync(found => found.Name == toolName, Token);
        db.ToolGrants.Add(new ToolGrant
        {
            BotId = botId,
            ToolId = tool.Id,
            Effect = GrantEffect.Allow,
            GrantedByUserId = userId,
        });
        await db.SaveChangesAsync(Token);
        await work.Commit(Token);
    }

    private async Task ShareThread(Guid spaceId, Guid ownerUserId, Guid threadId)
    {
        await using var scope = Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(spaceId, ownerUserId);
        await using var work = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        var db = scope.ServiceProvider.GetRequiredService<DroverDbContext>();
        await db.Threads
            .Where(thread => thread.Id == threadId)
            .ExecuteUpdateAsync(set => set.SetProperty(thread => thread.AudienceUserId, Audience.Everyone), Token);
        await work.Commit(Token);
    }

    private async Task<(Guid ThreadId, Guid RunId, Guid TaskId, Guid ReplyId)> DelegationChild(
        Guid spaceId,
        Guid userId)
    {
        await using var scope = Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(spaceId, userId);
        await using var work = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        var db = scope.ServiceProvider.GetRequiredService<DroverDbContext>();
        var child = await db.Runs.AsNoTracking().SingleAsync(run => run.ParentRunId != null, Token);
        var messages = await db.Messages.AsNoTracking()
            .Where(message => message.ThreadId == child.ThreadId)
            .OrderBy(message => message.Position)
            .Select(message => message.Id)
            .ToListAsync(Token);
        return (child.ThreadId, child.Id, messages[0], messages[^1]);
    }

    private static async Task<T> PostFor<T>(ApiClient client, string path, object body, HttpStatusCode expected)
    {
        var response = await client.Post(path, body);
        response.StatusCode.Should().Be(expected, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    private static async Task<T> GetFor<T>(ApiClient client, string path)
    {
        var response = await client.Get(path);
        response.StatusCode.Should().Be(HttpStatusCode.OK, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    /// <summary>The thread's next active run after <paramref name="previous"/>, which a message that waited starts.</summary>
    private static async Task<Guid> WaitForNextRun(ApiClient client, Guid spaceId, Guid threadId, Guid previous)
    {
        var watch = Stopwatch.StartNew();

        while (true)
        {
            var thread = await GetFor<ThreadSummary>(client, $"{Space(spaceId)}/threads/{threadId}");

            if (thread.ActiveRunId is { } next && next != previous)
            {
                return next;
            }

            (watch.Elapsed < patience).Should().BeTrue("the message that waited should start the next run");
            await Task.Delay(25, Token);
        }
    }

    private static async Task<RunSummary> WaitForRun(ApiClient client, Guid spaceId, Guid runId, params string[] statuses)
    {
        var watch = Stopwatch.StartNew();

        while (true)
        {
            var run = await GetFor<RunSummary>(client, $"{Space(spaceId)}/runs/{runId}");

            if (statuses.Contains(run.Status))
            {
                return run;
            }

            (watch.Elapsed < patience).Should().BeTrue($"run {runId} should reach {string.Join(" or ", statuses)}; it is {run.Status}");
            await Task.Delay(25, Token);
        }
    }

    #endregion
}
