namespace Drover.Server.Tests;

/// <summary>
/// Forking a conversation at a message into a side chat, end to end over real PostgreSQL with the scripted model:
/// what the fork holds, what the next run in it reads, who owns its replies, and who may fork what.
/// </summary>
public sealed class ConversationForkApiTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Private Fields

    private const string BotModel = "scripted";

    private static readonly TimeSpan patience = TimeSpan.FromSeconds(30);

    private ScriptedModel script = new();

    private ScriptedModelProvider? model;

    #endregion

    #region Overrides

    protected override void ConfigureServices(IServiceCollection services) =>
        services.AddSingleton<IModelClientProvider>(_ => model ??= new ScriptedModelProvider(script));

    #endregion

    #region Fork

    [Fact]
    public async Task A_fork_holds_the_conversation_up_to_the_message_and_the_source_is_unchanged()
    {
        script = new ScriptedModel([new TextOutput("One.")], [new TextOutput("Two.")], [new TextOutput("Another way.")]);
        var (client, alice, path, _) = await Start();
        await Say(client, alice, path, "First");
        await Say(client, alice, path, "Second");
        var firstReply = (await Messages(client, path)).First(message => message.Role == "assistant");

        var fork = await Fork(client, path, firstReply.Id);
        var forkPath = $"{Space(alice.SpaceId)}/threads/{fork.Id}";
        var carried = await Messages(client, forkPath);
        await Say(client, alice, forkPath, "Go another way");
        var source = await Messages(client, path);

        fork.Should().Match<ThreadSummary>(found => !found.IsMain && !found.IsShared && found.Title == "Fork of First" && found.ActiveRunId == null);
        carried.Select(message => (message.Position!.Value, message.Role, message.Parts.Single().Text))
            .Should().Equal((1, "user", "First"), (2, "assistant", "One."));
        carried.Should().OnlyContain(message => message.ThreadId == fork.Id && message.RunId == null);
        carried.Select(message => message.Id).Should().NotIntersectWith(source.Select(message => message.Id));
        script.Requests[2].Select(seen => seen.Summary).Should().Equal(["First", "One.", "Go another way"], "the fork's run reads the fork and nothing after the message forked at");
        source.Select(message => message.Parts.Single().Text).Should().Equal("First", "One.", "Second", "Two.");
    }

    [Fact]
    public async Task A_fork_carries_a_replys_words_and_leaves_its_tool_work_behind()
    {
        script = new ScriptedModel([new TextOutput("Checking."), new ToolCallOutput("c1", "time_now")], [new TextOutput("It is noon.")]);
        var (client, alice, path, _) = await Start();
        await Say(client, alice, path, "What time is it?");
        var source = await Messages(client, path);

        var fork = await Fork(client, path, source[1].Id);
        var carried = await Messages(client, $"{Space(alice.SpaceId)}/threads/{fork.Id}");

        source.SelectMany(message => message.Parts).Should().Contain(part => part.Kind == "tool_result");
        carried.Select(message => message.Role).Should().Equal(["user", "assistant"], "a reply is taken whole, as one message");
        carried[1].Parts.Select(part => (part.Kind, part.Text)).Should().Equal(("text", "Checking."), ("text", "It is noon."));
    }

    [Fact]
    public async Task The_person_owns_the_replies_in_their_fork_and_can_delete_them()
    {
        script = new ScriptedModel([new TextOutput("One.")]);
        var (client, alice, path, _) = await Start();
        var asked = await Say(client, alice, path, "First");
        var fork = await Fork(client, path, asked.Message.Id);
        var whole = await Fork(client, path, (await Messages(client, path))[1].Id);
        var wholePath = $"{Space(alice.SpaceId)}/threads/{whole.Id}";
        var reply = (await Messages(client, wholePath)).Single(message => message.Role == "assistant");

        var deleted = await client.Delete($"{wholePath}/messages/{reply.Id}");

        (await Messages(client, $"{Space(alice.SpaceId)}/threads/{fork.Id}")).Should().ContainSingle("a fork at a person's message ends with it")
            .Which.Role.Should().Be("user");
        reply.RunPrincipalUserId.Should().Be(alice.UserId);
        deleted.StatusCode.Should().Be(HttpStatusCode.OK, await deleted.Content.ReadAsStringAsync(Token));
        (await Messages(client, wholePath)).Should().ContainSingle().Which.Role.Should().Be("user");
    }

    [Fact]
    public async Task A_message_a_rule_kept_from_the_bot_is_still_kept_from_it_in_a_fork()
    {
        script = new ScriptedModel([new TextOutput("One.")], [new TextOutput("Two.")]);
        var (client, alice, path, _) = await Start();
        var kept = await Say(client, alice, path, "A secret");
        await InSpace(alice, services => services.GetRequiredService<DroverDbContext>().Messages
            .Where(message => message.Id == kept.Message.Id)
            .ExecuteUpdateAsync(set => set.SetProperty(message => message.Withheld, true), Token));
        var reply = (await Messages(client, path)).Single(message => message.Role == "assistant");

        var fork = await Fork(client, path, reply.Id);
        var forkPath = $"{Space(alice.SpaceId)}/threads/{fork.Id}";
        await Say(client, alice, forkPath, "Next");

        (await Messages(client, forkPath))[0].Withheld.Should().BeTrue();
        script.Requests[1].Select(seen => seen.Summary).Should().NotContain("A secret");
    }

    [Fact]
    public async Task A_member_forks_a_shared_conversation_into_a_side_chat_only_they_can_read()
    {
        script = new ScriptedModel([new TextOutput("One.")]);
        var (client, alice, path, threadId) = await Start();
        var bob = await SeedMember(alice.SpaceId, "bob", MembershipRole.Member);
        var asBob = NewClient();
        (await asBob.SignIn(bob.Email, bob.Password)).EnsureSuccessStatusCode();
        var asked = await Say(client, alice, path, "First");
        var hidden = await asBob.Post($"{path}/messages/{asked.Message.Id}/fork", new { });
        await InSpace(alice, services => services.GetRequiredService<DroverDbContext>().Threads
            .Where(thread => thread.Id == threadId)
            .ExecuteUpdateAsync(set => set.SetProperty(thread => thread.AudienceUserId, Audience.Everyone), Token));

        var fork = await Fork(asBob, path, asked.Message.Id);
        var forkPath = $"{Space(alice.SpaceId)}/threads/{fork.Id}";
        var carried = await Messages(asBob, forkPath);
        var fromAlice = await client.Get($"{forkPath}/messages");

        hidden.StatusCode.Should().Be(HttpStatusCode.NotFound, "a private conversation of someone else is not there to fork");
        fork.IsShared.Should().BeFalse();
        carried.Should().ContainSingle().Which.AuthorUserId.Should().Be(alice.UserId, "who said it stays as it was");
        fromAlice.StatusCode.Should().Be(HttpStatusCode.NotFound, "the fork is private to the person who made it");
    }

    [Fact]
    public async Task A_message_from_another_space_or_another_conversation_cannot_be_forked()
    {
        script = new ScriptedModel([new TextOutput("One.")], [new TextOutput("Two.")]);
        var (client, alice, path, _) = await Start();
        var asked = await Say(client, alice, path, "First");
        var (other, eve, otherPath, _) = await Start();
        var elsewhere = await Say(other, eve, otherPath, "Private words");

        var acrossSpaces = await client.Post($"{path}/messages/{elsewhere.Message.Id}/fork", new { });
        var otherSpacePath = await other.Post($"{path}/messages/{asked.Message.Id}/fork", new { });
        var unknown = await client.Post($"{path}/messages/{Guid.NewGuid()}/fork", new { });

        acrossSpaces.StatusCode.Should().Be(HttpStatusCode.NotFound);
        otherSpacePath.StatusCode.Should().BeOneOf(HttpStatusCode.NotFound, HttpStatusCode.Forbidden);
        unknown.StatusCode.Should().Be(HttpStatusCode.NotFound);
        (await acrossSpaces.Content.ReadAsStringAsync(Token)).Should().NotContain("Private words");
    }

    [Fact]
    public async Task A_reply_still_being_written_cannot_be_forked()
    {
        var resume = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        script = new ScriptedModel(
            [new TextOutput("Checking."), new ToolCallOutput("c1", "time_now")],
            [new WaitForInput(resume.Task), new TextOutput("It is noon.")]);
        var (client, alice, path, _) = await Start();
        var sent = await PostFor<SendMessageResponse>(client, $"{path}/messages", new SendMessageRequest("What time is it?"), HttpStatusCode.Accepted);
        await script.Paused.WaitAsync(patience, Token);
        var writing = (await Messages(client, path)).First(message => message.Role == "assistant");

        var busy = await client.Post($"{path}/messages/{writing.Id}/fork", new { });
        var earlier = await client.Post($"{path}/messages/{sent.Message.Id}/fork", new { });
        resume.SetResult();
        await WaitForRun(client, alice.SpaceId, sent.Run.Id);

        busy.StatusCode.Should().Be(HttpStatusCode.Conflict);
        earlier.StatusCode.Should().Be(HttpStatusCode.Created, "what was said before the reply can be forked while it is written");
    }

    #endregion

    #region Protocol Fixtures

    private static string Space(Guid spaceId) => $"/api/spaces/{spaceId}";

    private async Task<(ApiClient Client, (string Email, string Password, Guid UserId, Guid SpaceId) Person, string Path, Guid ThreadId)> Start()
    {
        var person = await SeedPerson($"person{Guid.NewGuid().ToString("N")[..6]}");
        var client = NewClient();
        (await client.SignIn(person.Email, person.Password)).EnsureSuccessStatusCode();
        var connection = await PostFor<ModelConnectionSummary>(
            client,
            $"{Space(person.SpaceId)}/model-connections",
            new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, "Scripted", null, null, BotModel),
            HttpStatusCode.Created);
        var bot = await PostFor<BotSummary>(client, $"{Space(person.SpaceId)}/bots", new CreateBotRequest("Helper", "Answer briefly.", connection.Id, null), HttpStatusCode.Created);
        var thread = await PostFor<ThreadSummary>(client, $"{Space(person.SpaceId)}/bots/{bot.Id}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);
        return (client, person, $"{Space(person.SpaceId)}/threads/{thread.Id}", thread.Id);
    }

    private async Task InSpace((string Email, string Password, Guid UserId, Guid SpaceId) person, Func<IServiceProvider, Task> work)
    {
        await using var scope = Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(person.SpaceId, person.UserId);
        await using var tenant = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        await work(scope.ServiceProvider);
        await tenant.Commit(Token);
    }

    private static Task<ThreadSummary> Fork(ApiClient client, string path, Guid messageId) =>
        PostFor<ThreadSummary>(client, $"{path}/messages/{messageId}/fork", new { }, HttpStatusCode.Created);

    private static async Task<SendMessageResponse> Say(ApiClient client, (string Email, string Password, Guid UserId, Guid SpaceId) person, string path, string text)
    {
        var sent = await PostFor<SendMessageResponse>(client, $"{path}/messages", new SendMessageRequest(text), HttpStatusCode.Accepted);
        await WaitForRun(client, person.SpaceId, sent.Run.Id);
        return sent;
    }

    private static Task<List<MessageResponse>> Messages(ApiClient client, string path) => GetFor<List<MessageResponse>>(client, $"{path}/messages");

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

    private static async Task<RunSummary> WaitForRun(ApiClient client, Guid spaceId, Guid runId)
    {
        var watch = Stopwatch.StartNew();

        while (true)
        {
            var run = await GetFor<RunSummary>(client, $"{Space(spaceId)}/runs/{runId}");

            if (run.Status is "completed" or "failed" or "cancelled")
            {
                return run;
            }

            (watch.Elapsed < patience).Should().BeTrue($"run {runId} should finish; it is {run.Status}");
            await Task.Delay(25, Token);
        }
    }

    #endregion
}
