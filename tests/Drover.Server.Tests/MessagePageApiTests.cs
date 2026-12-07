namespace Drover.Server.Tests;

/// <summary>
/// Reading a long conversation a page at a time, over real PostgreSQL: a page starts where a turn starts, the
/// pending messages come with the newest page and a refresh of the loaded range, each page says whether more comes
/// before it, a cursor is a message id that survives a deletion before it, and the tool events of only the runs
/// asked for. The whole reads are unchanged.
/// </summary>
public sealed class MessagePageApiTests(PostgresServer postgres) : ServerTestBase(postgres)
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

    #region Message Pages

    [Fact]
    public async Task The_newest_page_starts_at_the_turn_it_would_cut_and_ends_with_the_pending_messages()
    {
        var (client, spaceId, threadId, seeded) = await SeedConversation();

        var two = await Page(client, spaceId, threadId, "limit=2");
        var three = await Page(client, spaceId, threadId, "limit=3");

        two.Messages.Select(Words).Should().Equal("10", "11", "Pending 1", "Pending 2");
        two.HasEarlier.Should().BeTrue();
        three.Messages.Select(Words).Should().Equal(
            ["6", "7", "8", "9", "10", "11", "Pending 1", "Pending 2"],
            "the third message from the end is inside the turn the person's message at 6 opens");
        three.HasEarlier.Should().BeTrue();
        two.Messages[1].Versions.Should().Equal(seeded.ElevenVersions, "a place's versions come with the message that stands in it");
        two.Messages[0].Versions.Should().BeNull();
    }

    [Fact]
    public async Task An_earlier_page_has_no_pending_messages_and_the_first_page_says_nothing_comes_before_it()
    {
        var (client, spaceId, threadId, seeded) = await SeedConversation();

        var middle = await Page(client, spaceId, threadId, $"before={seeded.At(6)}&limit=1");
        var first = await Page(client, spaceId, threadId, $"before={seeded.At(4)}&limit=50");

        middle.Messages.Select(Words).Should().Equal("4", "5");
        middle.HasEarlier.Should().BeTrue();
        first.Messages.Select(Words).Should().Equal("1", "2", "3");
        first.Messages.Select(message => message.Position).Should().Equal(1, 2, 3);
        first.HasEarlier.Should().BeFalse();
    }

    [Fact]
    public async Task A_page_from_a_message_holds_everything_after_it_with_the_pending_messages()
    {
        var (client, spaceId, threadId, seeded) = await SeedConversation();

        var fromSix = await Page(client, spaceId, threadId, $"from={seeded.At(6)}");
        var fromStart = await Page(client, spaceId, threadId, $"from={seeded.At(1)}");

        fromSix.Messages.Select(Words).Should().Equal("6", "7", "8", "9", "10", "11", "Pending 1", "Pending 2");
        fromSix.HasEarlier.Should().BeTrue();
        fromStart.Messages.Should().HaveCount(13);
        fromStart.HasEarlier.Should().BeFalse();
    }

    [Fact]
    public async Task A_page_around_a_message_starts_at_its_turn_and_one_the_conversation_does_not_show_is_not_found()
    {
        var (client, spaceId, threadId, seeded) = await SeedConversation();

        var aroundEight = await Page(client, spaceId, threadId, $"around={seeded.At(8)}");
        var aroundOpening = await Page(client, spaceId, threadId, $"around={seeded.At(6)}");

        aroundEight.Messages.Select(Words).Should().Equal("6", "7", "8", "9", "10", "11", "Pending 1", "Pending 2");
        aroundEight.HasEarlier.Should().BeTrue();
        aroundOpening.Messages.Select(Words).Should().Equal(aroundEight.Messages.Select(Words));
        (await client.Get($"{PagePath(spaceId, threadId)}?around={seeded.ElevenVersions[0]}")).StatusCode
            .Should().Be(HttpStatusCode.NotFound, "a version that was left is not in the conversation shown");
        (await client.Get($"{PagePath(spaceId, threadId)}?around={Guid.CreateVersion7()}")).StatusCode.Should().Be(HttpStatusCode.NotFound);
    }

    [Fact]
    public async Task A_deletion_before_a_cursor_moves_positions_and_the_cursor_still_names_the_same_message()
    {
        var (client, spaceId, threadId, seeded) = await SeedConversation();
        var newest = await Page(client, spaceId, threadId, "limit=3");
        var oldest = newest.Messages[0];

        var deleted = await client.Delete($"{Space(spaceId)}/threads/{threadId}/messages/{seeded.At(1)}");
        var again = await Page(client, spaceId, threadId, $"from={oldest.Id}");
        var before = await Page(client, spaceId, threadId, $"before={oldest.Id}&limit=50");

        deleted.StatusCode.Should().Be(HttpStatusCode.OK, await deleted.Content.ReadAsStringAsync(Token));
        again.Messages.Select(Words).Should().Equal(newest.Messages.Select(Words), "the range read is read again whole");
        again.Messages[0].Position.Should().Be(oldest.Position - 1, "every message after the deleted one moved up a place");
        before.Messages.Select(Words).Should().Equal("2", "3", "4", "5");
        before.Messages.Select(message => message.Id).Should().NotIntersectWith(again.Messages.Select(message => message.Id));
        (await client.Get($"{PagePath(spaceId, threadId)}?from={seeded.At(1)}")).StatusCode
            .Should().Be(HttpStatusCode.NotFound, "a deleted message is no cursor");
        (await client.Get($"{PagePath(spaceId, threadId)}?before={seeded.At(1)}")).StatusCode.Should().Be(HttpStatusCode.NotFound);
    }

    [Fact]
    public async Task The_whole_read_is_unchanged_and_a_bad_page_request_is_refused()
    {
        var (client, spaceId, threadId, seeded) = await SeedConversation();
        var outsider = await SeedPerson("outsider");
        var asOutsider = NewClient();
        (await asOutsider.SignIn(outsider.Email, outsider.Password)).EnsureSuccessStatusCode();

        var whole = await GetFor<List<MessageResponse>>(client, $"{Space(spaceId)}/threads/{threadId}/messages");

        whole.Select(Words).Should().Equal("1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "Pending 1", "Pending 2");
        whole[10].Versions.Should().Equal(seeded.ElevenVersions);
        (await client.Get($"{PagePath(spaceId, threadId)}?before={seeded.At(6)}&from={seeded.At(2)}")).StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await client.Get($"{PagePath(spaceId, threadId)}?from={seeded.At(6)}&around={seeded.At(2)}")).StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await client.Get($"{PagePath(spaceId, threadId)}?from=6")).StatusCode.Should().Be(HttpStatusCode.BadRequest, "a cursor is a message id");
        (await client.Get($"{PagePath(spaceId, threadId)}?limit=0")).StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await client.Get(PagePath(spaceId, Guid.CreateVersion7()))).StatusCode.Should().Be(HttpStatusCode.NotFound);
        (await asOutsider.Get(PagePath(spaceId, threadId))).StatusCode.Should().Be(HttpStatusCode.NotFound);
        (await asOutsider.Get(PagePath(outsider.SpaceId, threadId))).StatusCode.Should().Be(HttpStatusCode.NotFound);
    }

    [Fact]
    public async Task A_page_is_read_from_no_more_than_the_server_allows()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var bot = await CreateBot(client, alice.SpaceId);
        var main = await OpenMain(client, alice.SpaceId, bot.Id);
        await SeedMessages(alice.SpaceId, alice.UserId, bot.Id, main.Id, [.. Enumerable.Repeat(MessageRole.User, ConversationPages.MostMessages + 30)], shelvedAt: null, pending: 0);

        var page = await Page(client, alice.SpaceId, main.Id, "limit=100000");

        page.Messages.Should().HaveCount(ConversationPages.MostMessages);
        page.Messages[0].Position.Should().Be(31);
        page.HasEarlier.Should().BeTrue();
    }

    [Fact]
    public async Task A_turn_longer_than_the_server_reaches_back_is_cut()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var bot = await CreateBot(client, alice.SpaceId);
        var main = await OpenMain(client, alice.SpaceId, bot.Id);
        var seeded = await SeedMessages(
            alice.SpaceId,
            alice.UserId,
            bot.Id,
            main.Id,
            [MessageRole.User, .. Enumerable.Repeat(MessageRole.Assistant, ConversationPages.MostMessages + 29)],
            shelvedAt: null,
            pending: 0);
        var last = ConversationPages.MostMessages + 30;

        var newest = await Page(client, alice.SpaceId, main.Id, "limit=50");
        var before = await Page(client, alice.SpaceId, main.Id, $"before={seeded.At(last)}&limit=50");
        var around = await Page(client, alice.SpaceId, main.Id, $"around={seeded.At(last)}");

        newest.Messages.Should().HaveCount(ConversationPages.MostMessages, "the bot's long stretch has no person's message to start at");
        newest.Messages[0].Position.Should().Be(31);
        newest.HasEarlier.Should().BeTrue();
        before.Messages.Select(message => message.Position).Should().Equal(Enumerable.Range(30, ConversationPages.MostMessages).Select(position => (int?)position));
        around.Messages[0].Position.Should().Be(31);
        around.HasEarlier.Should().BeTrue();
    }

    #endregion

    #region Tool Events Of Some Runs

    [Fact]
    public async Task Tool_events_can_be_asked_for_by_run_and_every_run_is_listed_without_the_filter()
    {
        script = new ScriptedModel(
            [new ToolCallOutput("c1", "time_now")],
            [new TextOutput("Done.")],
            [new ToolCallOutput("c2", "time_now")],
            [new TextOutput("Noon.")]);
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var bot = await CreateBot(client, alice.SpaceId);
        var main = await OpenMain(client, alice.SpaceId, bot.Id);
        var other = await PostFor<ThreadSummary>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);
        var first = await Ask(client, alice.SpaceId, main.Id, "Which zone?");
        var second = await Ask(client, alice.SpaceId, main.Id, "And now?");
        var path = $"{Space(alice.SpaceId)}/threads/{main.Id}/tool-events";
        var tooMany = string.Join(',', Enumerable.Range(0, 101).Select(_ => Guid.CreateVersion7()));

        var all = await GetFor<List<RunEventResponse>>(client, path);
        var onlySecond = await GetFor<List<RunEventResponse>>(client, $"{path}?runs={second}");
        var both = await GetFor<List<RunEventResponse>>(client, $"{path}?runs={second},{first}");
        var elsewhere = await GetFor<List<RunEventResponse>>(client, $"{Space(alice.SpaceId)}/threads/{other.Id}/tool-events?runs={first}");
        var handedDown = await SeedHandedDownCall(alice.SpaceId, alice.UserId, first, other.Id);
        var firstTree = await GetFor<List<RunEventResponse>>(client, $"{path}?runs={first}");
        var secondTree = await GetFor<List<RunEventResponse>>(client, $"{path}?runs={second}");

        all.Select(found => found.RunId).Distinct().Should().Equal(first, second);
        onlySecond.Should().NotBeEmpty();
        onlySecond.Should().OnlyContain(found => found.RunId == second);
        both.Should().BeEquivalentTo(all, options => options.WithStrictOrdering(), "the runs come oldest first however they were named");
        elsewhere.Should().BeEmpty("a run of another thread is not this thread's");
        firstTree.Select(found => found.RunId).Distinct().Should().Equal([first, handedDown], "a root run comes with the work it handed down");
        secondTree.Should().NotContain(found => found.RunId == handedDown);
        (await client.Get($"{path}?runs=not-a-run")).StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await client.Get($"{path}?runs={tooMany}")).StatusCode.Should().Be(HttpStatusCode.BadRequest);
    }

    #endregion

    #region Test Setup

    private static string Words(MessageResponse message) =>
        string.Concat(message.Parts.Where(part => part.Kind == "text").Select(part => part.Text));

    // Eleven placed messages in four turns (people at 1, 4, 6 and 10), a second version of the eleventh that was
    // left, and two messages pending.
    private async Task<(ApiClient Client, Guid SpaceId, Guid ThreadId, Seeded Seeded)> SeedConversation()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var bot = await CreateBot(client, alice.SpaceId);
        var main = await OpenMain(client, alice.SpaceId, bot.Id);
        var u = MessageRole.User;
        var a = MessageRole.Assistant;
        var seeded = await SeedMessages(alice.SpaceId, alice.UserId, bot.Id, main.Id, [u, a, a, u, a, u, a, a, a, u, a], shelvedAt: 11, pending: 2);
        return (client, alice.SpaceId, main.Id, seeded);
    }

    private async Task<Seeded> SeedMessages(
        Guid spaceId,
        Guid userId,
        Guid botId,
        Guid threadId,
        IReadOnlyList<MessageRole> roles,
        int? shelvedAt,
        int pending)
    {
        await using var scope = Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(spaceId, userId);
        await using var work = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        var db = scope.ServiceProvider.GetRequiredService<DroverDbContext>();
        var thread = await db.Threads.SingleAsync(row => row.Id == threadId, Token);
        var started = DateTimeOffset.UtcNow.AddMinutes(-30);
        Guid? parentId = null;
        List<Guid> versions = [];
        List<Guid> shown = [];

        Message Placed(int position, string words, DateTimeOffset at) => new()
        {
            Id = Guid.CreateVersion7(),
            SpaceId = spaceId,
            AudienceUserId = thread.AudienceUserId,
            ThreadId = threadId,
            Position = position,
            ParentId = parentId,
            Role = roles[position - 1],
            AuthorUserId = roles[position - 1] is MessageRole.User ? userId : null,
            AuthorBotId = roles[position - 1] is MessageRole.User ? null : botId,
            Parts = [new TextPart(words)],
            CreatedAt = at,
        };

        for (var position = 1; position <= roles.Count; position++)
        {
            if (position == shelvedAt)
            {
                var left = Placed(position, "Left version", started.AddSeconds(position));
                left.ShelvedAt = started.AddSeconds(position + 1);
                db.Messages.Add(left);
                versions.Add(left.Id);
            }

            var message = Placed(position, $"{position}", started.AddSeconds(position + 2));
            db.Messages.Add(message);
            shown.Add(message.Id);
            if (position == shelvedAt)
            {
                versions.Add(message.Id);
            }

            parentId = message.Id;
        }

        for (var count = 1; count <= pending; count++)
        {
            db.Messages.Add(new Message
            {
                Id = Guid.CreateVersion7(),
                SpaceId = spaceId,
                AudienceUserId = thread.AudienceUserId,
                ThreadId = threadId,
                Role = MessageRole.User,
                AuthorUserId = userId,
                Parts = [new TextPart($"Pending {count}")],
                CreatedAt = started.AddSeconds(roles.Count + 10 + count),
            });
        }

        await work.Commit(Token);
        return new(versions, shown);
    }

    // A run the first run handed work to, in another thread, with one tool call in its log.
    private async Task<Guid> SeedHandedDownCall(Guid spaceId, Guid userId, Guid rootRunId, Guid childThreadId)
    {
        await using var scope = Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(spaceId, userId);
        await using var work = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        var db = scope.ServiceProvider.GetRequiredService<DroverDbContext>();
        var root = await db.Runs.AsNoTracking().SingleAsync(run => run.Id == rootRunId, Token);
        var call = await db.RunEvents.AsNoTracking()
            .Where(stored => stored.RunId == rootRunId && stored.Type == RunEventTypes.ToolRequested)
            .FirstAsync(Token);
        var lastSeq = await db.RunEvents.Where(stored => stored.RootRunId == rootRunId).MaxAsync(stored => stored.Seq, Token);
        var child = new Run
        {
            SpaceId = spaceId,
            ThreadId = childThreadId,
            BotId = root.BotId,
            PrincipalUserId = root.PrincipalUserId,
            Trigger = root.Trigger,
            ParentRunId = rootRunId,
            RootRunId = rootRunId,
            Depth = 1,
            Status = RunStatus.Completed,
        };
        db.Runs.Add(child);
        db.RunEvents.Add(new RunEvent
        {
            SpaceId = spaceId,
            RootRunId = rootRunId,
            Seq = lastSeq + 1,
            CreatedAt = DateTimeOffset.UtcNow,
            RunId = child.Id,
            ThreadId = childThreadId,
            AudienceUserId = call.AudienceUserId,
            Type = RunEventTypes.ToolRequested,
            Data = call.Data,
        });
        await work.Commit(Token);
        return child.Id;
    }

    private static string Space(Guid spaceId) => $"/api/spaces/{spaceId}";

    private static string PagePath(Guid spaceId, Guid threadId) => $"{Space(spaceId)}/threads/{threadId}/messages/page";

    private static Task<MessagePageResponse> Page(ApiClient client, Guid spaceId, Guid threadId, string query) =>
        GetFor<MessagePageResponse>(client, $"{PagePath(spaceId, threadId)}?{query}");

    private async Task<ApiClient> SignIn(string email, string password)
    {
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        return client;
    }

    private static async Task<BotSummary> CreateBot(ApiClient client, Guid spaceId)
    {
        var connection = await PostFor<ModelConnectionSummary>(
            client,
            $"{Space(spaceId)}/model-connections",
            new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, "Scripted", null, null, "scripted"),
            HttpStatusCode.Created);
        return await PostFor<BotSummary>(client, $"{Space(spaceId)}/bots", new CreateBotRequest("Helper", "Answer briefly.", connection.Id, null), HttpStatusCode.Created);
    }

    private static async Task<ThreadSummary> OpenMain(ApiClient client, Guid spaceId, Guid botId)
    {
        var response = await client.Put($"{Space(spaceId)}/bots/{botId}/main-thread");
        response.StatusCode.Should().Be(HttpStatusCode.OK, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<ThreadSummary>(Token))!;
    }

    // Sends one message and waits for the run that answers it to complete; the run's id.
    private static async Task<Guid> Ask(ApiClient client, Guid spaceId, Guid threadId, string words)
    {
        var sent = await PostFor<SendMessageResponse>(client, $"{Space(spaceId)}/threads/{threadId}/messages", new SendMessageRequest(words), HttpStatusCode.Accepted);
        var watch = Stopwatch.StartNew();

        while (true)
        {
            var run = await GetFor<RunSummary>(client, $"{Space(spaceId)}/runs/{sent.Run.Id}");

            if (run.Status is "completed" or "failed")
            {
                run.Status.Should().Be("completed", run.Error?.Message);
                return run.Id;
            }

            (watch.Elapsed < patience).Should().BeTrue($"run {run.Id} should end; it is {run.Status}");
            await Task.Delay(25, Token);
        }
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

    #endregion

    #region Nested Types

    private sealed record Seeded(IReadOnlyList<Guid> ElevenVersions, IReadOnlyList<Guid> Shown)
    {
        // The id of the message shown at the position.
        public Guid At(int position) => Shown[position - 1];
    }

    #endregion
}
