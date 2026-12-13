namespace Drover.Server.Tests;

/// <summary>
/// Clearing a conversation's context and putting it back, end to end over real PostgreSQL with the scripted model:
/// what the next run reads, that the messages stay, how the cleared part follows deletes and edits, and who may.
/// </summary>
public sealed class ConversationContextApiTests(PostgresServer postgres) : ServerTestBase(postgres)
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

    #region Clear And Restore

    [Fact]
    public async Task After_a_clear_the_model_reads_only_what_came_after_and_the_messages_stay()
    {
        script = new ScriptedModel([new TextOutput("One.")], [new TextOutput("Two.")]);
        var (client, alice, path) = await Start();
        await Say(client, alice, path, "First");

        var cleared = await Context(client, path, "clear");
        await Say(client, alice, path, "Second");
        var shown = await Messages(client, path);

        cleared.ContextFromPosition.Should().Be(2);
        script.Requests[1].Select(seen => seen.Summary).Should().Equal(["Second"], "nothing said before the clear is given to the model");
        shown.Select(message => message.Parts.Single().Text).Should().Equal("First", "One.", "Second", "Two.");
    }

    [Fact]
    public async Task A_restore_gives_the_model_the_whole_conversation_again()
    {
        script = new ScriptedModel([new TextOutput("One.")], [new TextOutput("Two.")]);
        var (client, alice, path) = await Start();
        await Say(client, alice, path, "First");
        await Context(client, path, "clear");

        var restored = await Context(client, path, "restore");
        await Say(client, alice, path, "Second");

        restored.ContextFromPosition.Should().BeNull();
        script.Requests[1].Select(seen => seen.Summary).Should().Equal("First", "One.", "Second");
    }

    [Fact]
    public async Task Deleting_a_cleared_message_keeps_the_context_starting_after_the_same_message()
    {
        script = new ScriptedModel([new TextOutput("One.")], [new TextOutput("Two.")], [new TextOutput("Three.")]);
        var (client, alice, path) = await Start();
        var first = await Say(client, alice, path, "First");
        await Say(client, alice, path, "Second");
        await Context(client, path, "clear");

        (await client.Delete($"{path}/messages/{first.Message.Id}")).EnsureSuccessStatusCode();
        var afterDelete = await GetFor<ThreadSummary>(client, path);
        await Say(client, alice, path, "Third");

        afterDelete.ContextFromPosition.Should().Be(3, "the message deleted was one of the four cleared");
        script.Requests[2].Select(seen => seen.Summary).Should().Equal("Third");
    }

    [Fact]
    public async Task Editing_a_cleared_message_is_read_and_what_was_cleared_before_it_stays_cleared()
    {
        script = new ScriptedModel([new TextOutput("One.")], [new TextOutput("Two.")], [new TextOutput("Two again.")]);
        var (client, alice, path) = await Start();
        await Say(client, alice, path, "First");
        var second = await Say(client, alice, path, "Second");
        await Context(client, path, "clear");

        var edited = await PostFor<SendMessageResponse>(client, $"{path}/messages/{second.Message.Id}/edit", new EditMessageRequest("Second, reworded"), HttpStatusCode.Accepted);
        await WaitForRun(client, alice.SpaceId, edited.Run.Id);

        script.Requests[2].Select(seen => seen.Summary).Should().Equal("Second, reworded");
        (await GetFor<ThreadSummary>(client, path)).ContextFromPosition.Should().Be(2);
    }

    [Fact]
    public async Task Only_the_owner_clears_a_conversation_and_not_while_the_bot_works()
    {
        var resume = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        script = new ScriptedModel([new WaitForInput(resume.Task), new TextOutput("One.")]);
        var (client, alice, path) = await Start();
        var bob = await SeedMember(alice.SpaceId, "bob", MembershipRole.Member);
        var asBob = NewClient();
        (await asBob.SignIn(bob.Email, bob.Password)).EnsureSuccessStatusCode();
        var (other, _, _) = await Start();
        var sent = await PostFor<SendMessageResponse>(client, $"{path}/messages", new SendMessageRequest("First"), HttpStatusCode.Accepted);
        await script.Paused.WaitAsync(patience, Token);

        var busy = await client.Post($"{path}/context/clear", new { });
        var fromBob = await asBob.Post($"{path}/context/clear", new { });
        var fromAnotherSpace = await other.Post($"{path}/context/clear", new { });
        var unknown = await client.Post($"{Space(alice.SpaceId)}/threads/{Guid.NewGuid()}/context/clear", new { });
        resume.SetResult();
        await WaitForRun(client, alice.SpaceId, sent.Run.Id);

        busy.StatusCode.Should().Be(HttpStatusCode.Conflict);
        fromBob.StatusCode.Should().BeOneOf(HttpStatusCode.NotFound, HttpStatusCode.Forbidden);
        fromAnotherSpace.StatusCode.Should().BeOneOf(HttpStatusCode.NotFound, HttpStatusCode.Forbidden);
        unknown.StatusCode.Should().Be(HttpStatusCode.NotFound);
        (await GetFor<ThreadSummary>(client, path)).ContextFromPosition.Should().BeNull();
    }

    #endregion

    #region Protocol Fixtures

    private static string Space(Guid spaceId) => $"/api/spaces/{spaceId}";

    private async Task<(ApiClient Client, (string Email, string Password, Guid UserId, Guid SpaceId) Person, string Path)> Start()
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
        return (client, person, $"{Space(person.SpaceId)}/threads/{thread.Id}");
    }

    private static Task<ThreadSummary> Context(ApiClient client, string path, string change) =>
        PostFor<ThreadSummary>(client, $"{path}/context/{change}", new { }, HttpStatusCode.OK);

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
