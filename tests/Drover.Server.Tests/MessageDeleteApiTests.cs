namespace Drover.Server.Tests;

/// <summary>
/// Deleting, putting back, and rewriting messages, end to end over real PostgreSQL with the scripted model: what the
/// next run reads, who may, and when it is refused.
/// </summary>
public sealed class MessageDeleteApiTests(PostgresServer postgres) : ServerTestBase(postgres)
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

    #region Delete

    [Fact]
    public async Task A_deleted_exchange_leaves_the_conversation_and_the_next_run_never_reads_it()
    {
        script = new ScriptedModel([new TextOutput("One.")], [new TextOutput("Two.")], [new TextOutput("Three.")]);
        var (client, alice, path) = await Start();
        var first = await Say(client, alice, path, "First");
        var second = await Say(client, alice, path, "Second");
        var firstReply = (await Messages(client, path)).First(message => message.Role == "assistant");

        var deletedReply = await client.Delete($"{path}/messages/{firstReply.Id}");
        var deletedAsk = await client.Delete($"{path}/messages/{first.Message.Id}");
        var afterDelete = await Messages(client, path);
        var third = await Say(client, alice, path, "Third");
        var afterThird = await Messages(client, path);

        deletedReply.StatusCode.Should().Be(HttpStatusCode.OK);
        deletedAsk.StatusCode.Should().Be(HttpStatusCode.OK);
        afterDelete.Select(message => (message.Position!.Value, message.Parts.Single().Text)).Should().Equal((1, "Second"), (2, "Two."));
        afterThird.Select(message => message.Position!.Value).Should().Equal([1, 2, 3, 4], "the positions run without a gap");
        script.Requests[2].Select(seen => seen.Summary).Should().Equal(["Second", "Two.", "Third"], "the model never reads what was deleted");
        second.Message.Id.Should().NotBe(third.Message.Id);
    }

    [Fact]
    public async Task A_deletion_can_be_undone_until_the_conversation_moves_on_or_the_window_passes()
    {
        script = new ScriptedModel([new TextOutput("One.")], [new TextOutput("Two.")]);
        var (client, alice, path) = await Start();
        var first = await Say(client, alice, path, "First");
        var deleted = await Delete(client, path, first.Message.Id);

        var back = await client.Post($"{path}/messages/{first.Message.Id}/restore", new { });
        var restored = await Messages(client, path);
        var again = await Delete(client, path, first.Message.Id);
        Time.Advance(TimeSpan.FromSeconds(5));
        await Say(client, alice, path, "Next");
        var late = await client.Post($"{path}/messages/{first.Message.Id}/restore", new { });

        deleted.UndoUntil.Should().NotBeNull();
        back.StatusCode.Should().Be(HttpStatusCode.NoContent);
        restored.Select(message => (message.Position!.Value, message.Role)).Should().Equal((1, "user"), (2, "assistant"));
        again.Ids.Should().NotBeEmpty();
        late.StatusCode.Should().Be(HttpStatusCode.Conflict, "the conversation moved on after the delete");
    }

    [Fact]
    public async Task A_deletion_cannot_be_undone_after_the_window()
    {
        script = new ScriptedModel([new TextOutput("One.")]);
        var (client, alice, path) = await Start();
        var ask = await Say(client, alice, path, "Old");
        await Delete(client, path, ask.Message.Id);
        Time.Advance(RunService.UndoWindow + TimeSpan.FromSeconds(1));

        var expired = await client.Post($"{path}/messages/{ask.Message.Id}/restore", new { });

        expired.StatusCode.Should().Be(HttpStatusCode.Conflict);
    }

    [Fact]
    public async Task Deleting_a_reply_that_has_another_version_shows_the_other_version()
    {
        script = new ScriptedModel([new TextOutput("Old.")], [new TextOutput("New.")]);
        var (client, alice, path) = await Start();
        var sent = await Say(client, alice, path, "Hello");
        var old = (await Messages(client, path)).Single(message => message.Role == "assistant");
        var again = await PostFor<SendMessageResponse>(client, $"{path}/messages/{old.Id}/regenerate", new { }, HttpStatusCode.Accepted);
        await WaitForRun(client, alice.SpaceId, again.Run.Id);

        await Delete(client, path, (await Messages(client, path)).Single(message => message.Role == "assistant").Id);
        var shown = await Messages(client, path);
        var restore = await client.Post($"{path}/messages/{old.Id}/show", new { });

        shown.Select(message => message.Parts.Single().Text).Should().Equal(["Hello", "Old."], "the version that was left comes back");
        shown.Last().Versions.Should().BeNull("the deleted version is not offered");
        restore.StatusCode.Should().Be(HttpStatusCode.NoContent);
        sent.Message.Id.Should().NotBe(Guid.Empty);
    }

    [Fact]
    public async Task Nothing_is_deleted_while_the_bot_works_and_only_the_owner_may()
    {
        script = new ScriptedModel([new TextOutput("Done.")], [new TextOutput("Thinking"), new PauseOutput()]);
        var alice = await SeedPerson("alice");
        var bob = await SeedMember(alice.SpaceId, "bob", MembershipRole.Member);
        var client = await SignIn(alice);
        var bobs = await SignIn((bob.Email, bob.Password, bob.UserId, alice.SpaceId));
        var bot = await CreateBot(client, alice.SpaceId);
        var path = await NewThread(client, alice.SpaceId, bot.Id);
        var sent = await PostFor<SendMessageResponse>(client, $"{path}/messages", new SendMessageRequest("Hello"), HttpStatusCode.Accepted);
        await WaitForRun(client, alice.SpaceId, sent.Run.Id);
        var reply = (await Messages(client, path)).Single(message => message.Role == "assistant");
        var working = await PostFor<SendMessageResponse>(client, $"{path}/messages", new SendMessageRequest("More"), HttpStatusCode.Accepted);
        await script.Paused.WaitAsync(patience, Token);

        var busy = await client.Delete($"{path}/messages/{reply.Id}");
        var busyChange = await client.Put($"{path}/messages/{reply.Id}", new ChangeMessageRequest("Changed"));
        var byBob = await bobs.Delete($"{path}/messages/{reply.Id}");
        var unknown = await client.Delete($"{path}/messages/{Guid.CreateVersion7()}");
        await client.Post($"{Space(alice.SpaceId)}/runs/{working.Run.Id}/cancel", null);

        busy.StatusCode.Should().Be(HttpStatusCode.Conflict);
        busyChange.StatusCode.Should().Be(HttpStatusCode.Conflict);
        byBob.StatusCode.Should().Be(HttpStatusCode.NotFound, "Bob cannot see Alice's private conversation");
        unknown.StatusCode.Should().Be(HttpStatusCode.NotFound);
    }

    #endregion

    #region Change

    [Fact]
    public async Task Rewriting_a_reply_keeps_it_in_place_marks_it_edited_and_the_next_run_reads_the_new_words()
    {
        script = new ScriptedModel([new TextOutput("Four.")], [new TextOutput("Okay.")]);
        var (client, alice, path) = await Start();
        var sent = await Say(client, alice, path, "2 + 2?");
        var reply = (await Messages(client, path)).Single(message => message.Role == "assistant");

        var stale = await client.Put($"{path}/messages/{reply.Id}", new ChangeMessageRequest("Five.", "Something else"));
        var changed = await PutFor<MessageResponse>(client, $"{path}/messages/{reply.Id}", new ChangeMessageRequest("Four, exactly.", "Four."));
        var sentAgain = await client.Put($"{path}/messages/{sent.Message.Id}", new ChangeMessageRequest("3 + 3?"));
        var empty = await client.Put($"{path}/messages/{reply.Id}", new ChangeMessageRequest("  "));
        await Say(client, alice, path, "Thanks");
        var messages = await Messages(client, path);

        stale.StatusCode.Should().Be(HttpStatusCode.Conflict);
        changed.Edited.Should().BeTrue();
        changed.Parts.Single().Text.Should().Be("Four, exactly.");
        sentAgain.StatusCode.Should().Be(HttpStatusCode.BadRequest, "a sent message is edited and sent again instead");
        empty.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        messages.Select(message => message.Edited).Should().Equal(false, true, false, false);
        script.Requests[1].Select(seen => seen.Summary).Should().Equal(["2 + 2?", "Four, exactly.", "Thanks"]);
    }

    #endregion

    #region Protocol Fixtures

    private static string Space(Guid spaceId) => $"/api/spaces/{spaceId}";

    private async Task<ApiClient> SignIn((string Email, string Password, Guid UserId, Guid SpaceId) person)
    {
        var client = NewClient();
        (await client.SignIn(person.Email, person.Password)).EnsureSuccessStatusCode();
        return client;
    }

    private static async Task<BotSummary> CreateBot(ApiClient client, Guid spaceId)
    {
        var connection = await PostFor<ModelConnectionSummary>(
            client,
            $"{Space(spaceId)}/model-connections",
            new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, "Scripted", null, null, BotModel),
            HttpStatusCode.Created);
        return await PostFor<BotSummary>(client, $"{Space(spaceId)}/bots", new CreateBotRequest("Helper", "Answer briefly.", connection.Id, null), HttpStatusCode.Created);
    }

    private Task SeedModel((string Email, string Password, Guid UserId, Guid SpaceId) person, Guid connectionId, string modelId, string name) =>
        InSpace(person, services =>
        {
            services.GetRequiredService<DroverDbContext>().ModelCatalog.Add(new ModelCatalogEntry
            {
                ModelConnectionId = connectionId,
                Model = modelId,
                DisplayName = name,
                Pricing = new(),
                State = AvailabilityState.Available,
                LastSeenAt = Time.GetUtcNow(),
            });
            return Task.CompletedTask;
        });

    private async Task InSpace((string Email, string Password, Guid UserId, Guid SpaceId) person, Func<IServiceProvider, Task> work)
    {
        await using var scope = Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(person.SpaceId, person.UserId);
        await using var tenant = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        await work(scope.ServiceProvider);
        await tenant.Commit(Token);
    }

    private static async Task<string> NewThread(ApiClient client, Guid spaceId, Guid botId)
    {
        var thread = await PostFor<ThreadSummary>(client, $"{Space(spaceId)}/bots/{botId}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);
        return $"{Space(spaceId)}/threads/{thread.Id}";
    }

    private static async Task<T> PostFor<T>(ApiClient client, string path, object body, HttpStatusCode expected)
    {
        var response = await client.Post(path, body);
        response.StatusCode.Should().Be(expected, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    private static async Task<T> PutFor<T>(ApiClient client, string path, object body)
    {
        var response = await client.Put(path, body);
        response.StatusCode.Should().Be(HttpStatusCode.OK, await response.Content.ReadAsStringAsync(Token));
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

    private async Task<(ApiClient Client, (string Email, string Password, Guid UserId, Guid SpaceId) Alice, string Path)> Start()
    {
        var alice = await SeedPerson($"alice{Guid.NewGuid().ToString("N")[..6]}");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        return (client, alice, await NewThread(client, alice.SpaceId, bot.Id));
    }

    private static async Task<SendMessageResponse> Say(ApiClient client, (string Email, string Password, Guid UserId, Guid SpaceId) alice, string path, string text)
    {
        var sent = await PostFor<SendMessageResponse>(client, $"{path}/messages", new SendMessageRequest(text), HttpStatusCode.Accepted);
        await WaitForRun(client, alice.SpaceId, sent.Run.Id);
        return sent;
    }

    private static Task<List<MessageResponse>> Messages(ApiClient client, string path) => GetFor<List<MessageResponse>>(client, $"{path}/messages");

    private static async Task<DeletedMessagesResponse> Delete(ApiClient client, string path, Guid messageId)
    {
        var response = await client.Delete($"{path}/messages/{messageId}");
        response.StatusCode.Should().Be(HttpStatusCode.OK, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<DeletedMessagesResponse>(Token))!;
    }

    #endregion
}
