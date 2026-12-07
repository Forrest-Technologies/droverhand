namespace Drover.Server.Tests;

/// <summary>
/// Reactions over real PostgreSQL with the scripted model: adding and removing one, good and bad excluding each
/// other, the keys that combine, refusals, a shared thread, versions, and the signal every reader hears.
/// </summary>
public sealed class MessageReactionApiTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Private Fields

    private const string BotModel = "scripted";

    private const string ClearMessageSql =
        "UPDATE messages SET position = CASE WHEN role = 'user' THEN 1 ELSE 2 END, withheld = false, shelved_at = NULL, deleted_at = NULL WHERE id = {0}";

    private static readonly TimeSpan patience = TimeSpan.FromSeconds(30);

    private ScriptedModel script = new();

    private ScriptedModelProvider? model;

    private readonly List<CancellationTokenSource> signalStops = [];

    #endregion

    #region Overrides

    protected override void ConfigureServices(IServiceCollection services) =>
        services.AddSingleton<IModelClientProvider>(_ => model ??= new ScriptedModelProvider(script));

    #endregion

    #region Adding And Removing

    [Fact]
    public async Task Put_adds_and_delete_removes_the_callers_reaction_and_both_are_idempotent()
    {
        script = new ScriptedModel([new TextOutput("One.")]);
        var (client, alice, path) = await Start();
        await Say(client, alice, path, "Hello");
        var reply = (await Messages(client, path)).Single(message => message.Role == "assistant");
        var love = $"{path}/messages/{reply.Id}/reactions/love";

        var first = await PutFor<List<ReactionSummary>>(client, love);
        var again = await PutFor<List<ReactionSummary>>(client, love);
        var removed = await DeleteFor<List<ReactionSummary>>(client, love);
        var removedAgain = await DeleteFor<List<ReactionSummary>>(client, love);

        first.Should().Equal(new ReactionSummary("love", 1, true));
        again.Should().Equal(first);
        removed.Should().BeEmpty();
        removedAgain.Should().BeEmpty();
        (await GetFor<List<ReactionSummary>>(client, $"{path}/messages/{reply.Id}/reactions")).Should().BeEmpty();
    }

    [Fact]
    public async Task Good_and_bad_exclude_each_other()
    {
        script = new ScriptedModel([new TextOutput("One.")]);
        var (client, alice, path) = await Start();
        await Say(client, alice, path, "Hello");
        var reply = (await Messages(client, path)).Single(message => message.Role == "assistant");

        var good = await PutFor<List<ReactionSummary>>(client, $"{path}/messages/{reply.Id}/reactions/good");
        var bad = await PutFor<List<ReactionSummary>>(client, $"{path}/messages/{reply.Id}/reactions/bad");
        var both = await GetFor<List<ReactionSummary>>(client, $"{path}/messages/{reply.Id}/reactions");

        good.Should().Equal(new ReactionSummary("good", 1, true));
        bad.Should().Equal(new ReactionSummary("bad", 1, true));
        both.Should().Equal(bad);
    }

    [Fact]
    public async Task Love_laugh_emphasis_and_question_combine_freely()
    {
        script = new ScriptedModel([new TextOutput("One.")]);
        var (client, alice, path) = await Start();
        await Say(client, alice, path, "Hello");
        var reply = (await Messages(client, path)).Single(message => message.Role == "assistant");

        string[] keys = ["love", "laugh", "emphasis", "question"];

        foreach (var key in keys)
        {
            (await PutFor<List<ReactionSummary>>(client, $"{path}/messages/{reply.Id}/reactions/{key}"))
                .Should().Contain(summary => summary.Key == key && summary.Mine);
        }

        var all = await GetFor<List<ReactionSummary>>(client, $"{path}/messages/{reply.Id}/reactions");

        all.Select(summary => (summary.Key, summary.Count, summary.Mine)).Should().Equal(
            ("love", 1, true),
            ("laugh", 1, true),
            ("emphasis", 1, true),
            ("question", 1, true));
    }

    [Fact]
    public async Task An_unknown_key_is_400_and_stores_nothing()
    {
        script = new ScriptedModel([new TextOutput("One.")]);
        var (client, alice, path) = await Start();
        await Say(client, alice, path, "Hello");
        var reply = (await Messages(client, path)).Single(message => message.Role == "assistant");

        var refused = await client.Put($"{path}/messages/{reply.Id}/reactions/star");
        var messages = await Messages(client, path);

        refused.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        messages.Single(message => message.Id == reply.Id).Reactions.Should().BeEmpty();
        (await GetFor<List<ReactionSummary>>(client, $"{path}/messages/{reply.Id}/reactions")).Should().BeEmpty();
    }

    [Fact]
    public async Task A_pending_streaming_withheld_shelved_or_deleted_message_is_409()
    {
        script = new ScriptedModel([new TextOutput("One.")]);
        var (client, alice, path) = await Start();
        var sent = await Say(client, alice, path, "Hello");
        var reply = (await Messages(client, path)).Single(message => message.Role == "assistant");

        var states = new (string Name, Guid Message, string Set, string Clear)[]
        {
            ("pending", sent.Message.Id, "UPDATE messages SET position = NULL WHERE id = {0}", ClearMessageSql),
            ("streaming", reply.Id, "UPDATE messages SET position = NULL, role = 'assistant' WHERE id = {0}", ClearMessageSql),
            ("withheld", reply.Id, "UPDATE messages SET withheld = true WHERE id = {0}", ClearMessageSql),
            ("shelved", reply.Id, "UPDATE messages SET shelved_at = now() WHERE id = {0}", ClearMessageSql),
            ("deleted", reply.Id, "UPDATE messages SET deleted_at = now(), shelved_at = now() WHERE id = {0}", ClearMessageSql),
        };

        foreach (var state in states)
        {
            await SetMessage(alice, state.Message, state.Set);
            var refused = await client.Put($"{path}/messages/{state.Message}/reactions/good");

            refused.StatusCode.Should().Be(HttpStatusCode.Conflict, state.Name);
            (await refused.Content.ReadFromJsonAsync<JsonElement>(Token)).GetProperty("title").GetString()
                .Should().Be("This message cannot take a reaction now.");
            await SetMessage(alice, state.Message, state.Clear);
        }

        (await PutFor<List<ReactionSummary>>(client, $"{path}/messages/{reply.Id}/reactions/good"))
            .Should().Equal(new ReactionSummary("good", 1, true));
    }

    #endregion

    #region Shared Threads And Versions

    [Fact]
    public async Task A_member_removes_only_their_own_reaction_in_a_shared_thread()
    {
        script = new ScriptedModel([new TextOutput("One.")]);
        var (client, alice, path, _) = await StartForSharing();
        var bob = await SeedMember(alice.SpaceId, "bob", MembershipRole.Member);
        var bobs = await SignIn(bob.Email, bob.Password);
        await Share(alice, path);
        await Say(client, alice, path, "Hello");
        var reply = (await Messages(client, path)).Single(message => message.Role == "assistant");
        var good = $"{path}/messages/{reply.Id}/reactions/good";

        await PutFor<List<ReactionSummary>>(client, good);
        await PutFor<List<ReactionSummary>>(bobs, good);
        await DeleteFor<List<ReactionSummary>>(bobs, good);

        (await GetFor<List<ReactionSummary>>(client, $"{path}/messages/{reply.Id}/reactions"))
            .Should().Equal(new ReactionSummary("good", 1, true));
        (await GetFor<List<ReactionSummary>>(bobs, $"{path}/messages/{reply.Id}/reactions"))
            .Should().Equal(new ReactionSummary("good", 1, false));
    }

    [Fact]
    public async Task List_messages_returns_reactions_with_mine_set_for_the_reader()
    {
        script = new ScriptedModel([new TextOutput("One.")]);
        var (client, alice, path, _) = await StartForSharing();
        var bob = await SeedMember(alice.SpaceId, "bob", MembershipRole.Member);
        var bobs = await SignIn(bob.Email, bob.Password);
        await Share(alice, path);
        await Say(client, alice, path, "Hello");
        var reply = (await Messages(client, path)).Single(message => message.Role == "assistant");

        await PutFor<List<ReactionSummary>>(client, $"{path}/messages/{reply.Id}/reactions/love");
        await PutFor<List<ReactionSummary>>(bobs, $"{path}/messages/{reply.Id}/reactions/good");

        var asAlice = (await Messages(client, path)).Single(message => message.Id == reply.Id);
        var asBob = (await Messages(bobs, path)).Single(message => message.Id == reply.Id);

        asAlice.Reactions.Should().Equal(new ReactionSummary("love", 1, true), new ReactionSummary("good", 1, false));
        asBob.Reactions.Should().Equal(new ReactionSummary("love", 1, false), new ReactionSummary("good", 1, true));
    }

    [Fact]
    public async Task A_new_version_starts_with_no_reactions_and_the_earlier_version_keeps_its_own()
    {
        script = new ScriptedModel([new TextOutput("One.")], [new TextOutput("Two.")]);
        var (client, alice, path) = await Start();
        await Say(client, alice, path, "Hello");
        var old = (await Messages(client, path)).Single(message => message.Role == "assistant");
        await PutFor<List<ReactionSummary>>(client, $"{path}/messages/{old.Id}/reactions/love");

        var again = await PostFor<SendMessageResponse>(client, $"{path}/messages/{old.Id}/regenerate", new { }, HttpStatusCode.Accepted);
        await WaitForRun(client, alice.SpaceId, again.Run.Id);
        var newReply = (await Messages(client, path)).Single(message => message.Role == "assistant");

        newReply.Id.Should().NotBe(old.Id);
        newReply.Reactions.Should().BeEmpty("a new version starts with no reactions");

        (await client.Post($"{path}/messages/{old.Id}/show", new { })).StatusCode.Should().Be(HttpStatusCode.NoContent);
        (await Messages(client, path)).Single(message => message.Role == "assistant").Reactions
            .Should().Equal(new ReactionSummary("love", 1, true));
    }

    #endregion

    #region Signals

    [Fact]
    public async Task A_reaction_publishes_message_changed_to_every_reader_of_the_thread()
    {
        script = new ScriptedModel([new TextOutput("One.")]);
        var (client, alice, path, _) = await StartForSharing();
        var bob = await SeedMember(alice.SpaceId, "bob", MembershipRole.Member);
        var bobs = await SignIn(bob.Email, bob.Password);
        await Share(alice, path);
        await Say(client, alice, path, "Hello");
        var reply = (await Messages(client, path)).Single(message => message.Role == "assistant");

        var aliceSignals = await Follow(client, alice.SpaceId);
        var bobSignals = await Follow(bobs, alice.SpaceId);
        await WaitForSignalWatchers(alice, bob, alice.SpaceId);

        await PutFor<List<ReactionSummary>>(client, $"{path}/messages/{reply.Id}/reactions/love");

        await Until(() => Snapshot(aliceSignals).Any(signal => signal.Kind == UserSignalKinds.MessageChanged && signal.MessageId == reply.Id));
        await Until(() => Snapshot(bobSignals).Any(signal => signal.Kind == UserSignalKinds.MessageChanged && signal.MessageId == reply.Id));
        Snapshot(aliceSignals).Should().Contain(signal => signal.Kind == UserSignalKinds.MessageChanged && signal.ThreadId == reply.ThreadId);
    }

    #endregion

    #region Test Setup

    private static string Space(Guid spaceId) => $"/api/spaces/{spaceId}";

    private async Task<(ApiClient Client, (string Email, string Password, Guid UserId, Guid SpaceId) Alice, string Path)> Start()
    {
        var alice = await SeedPerson($"alice{Guid.NewGuid().ToString("N")[..6]}");
        var client = await SignIn(alice.Email, alice.Password);
        var bot = await CreateBot(client, alice.SpaceId);
        return (client, alice, await NewThread(client, alice.SpaceId, bot.Id));
    }

    private async Task<(ApiClient Client, (string Email, string Password, Guid UserId, Guid SpaceId) Alice, string Path, Guid Bot)> StartForSharing()
    {
        var alice = await SeedPerson($"alice{Guid.NewGuid().ToString("N")[..6]}");
        var client = await SignIn(alice.Email, alice.Password);
        var bot = await CreateBot(client, alice.SpaceId);
        return (client, alice, await NewThread(client, alice.SpaceId, bot.Id), bot.Id);
    }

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
            new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, "Scripted", null, null, BotModel),
            HttpStatusCode.Created);
        return await PostFor<BotSummary>(client, $"{Space(spaceId)}/bots", new CreateBotRequest("Helper", "Answer briefly.", connection.Id, null), HttpStatusCode.Created);
    }

    private static async Task<string> NewThread(ApiClient client, Guid spaceId, Guid botId)
    {
        var thread = await PostFor<ThreadSummary>(client, $"{Space(spaceId)}/bots/{botId}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);
        return $"{Space(spaceId)}/threads/{thread.Id}";
    }

    private static async Task<SendMessageResponse> Say(
        ApiClient client,
        (string Email, string Password, Guid UserId, Guid SpaceId) alice,
        string path,
        string text)
    {
        var sent = await PostFor<SendMessageResponse>(client, $"{path}/messages", new SendMessageRequest(text), HttpStatusCode.Accepted);
        await WaitForRun(client, alice.SpaceId, sent.Run.Id);
        return sent;
    }

    private static Task<List<MessageResponse>> Messages(ApiClient client, string path) => GetFor<List<MessageResponse>>(client, $"{path}/messages");

    private async Task Share((string Email, string Password, Guid UserId, Guid SpaceId) alice, string path)
    {
        var threadId = Guid.Parse(path[(path.LastIndexOf('/') + 1)..]);
        await InSpace(alice, db => db.Threads
            .Where(thread => thread.Id == threadId)
            .ExecuteUpdateAsync(set => set.SetProperty(thread => thread.AudienceUserId, Audience.Everyone), Token));
    }

    private async Task SetMessage((string Email, string Password, Guid UserId, Guid SpaceId) alice, Guid messageId, string sql)
    {
        await InSpace(alice, db => db.Database.ExecuteSqlRawAsync(sql, messageId));
    }

    private async Task InSpace((string Email, string Password, Guid UserId, Guid SpaceId) person, Func<DroverDbContext, Task<int>> work)
    {
        await using var scope = Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(person.SpaceId, person.UserId);
        await using var tenant = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        _ = await work(scope.ServiceProvider.GetRequiredService<DroverDbContext>());
        await tenant.Commit(Token);
    }

    private async Task WaitForSignalWatchers(
        (string Email, string Password, Guid UserId, Guid SpaceId) alice,
        (string Email, string Password, Guid UserId) bob,
        Guid spaceId)
    {
        var hub = Services.GetRequiredService<UserSignalHub>();
        await Until(() => hub.IsWatched(spaceId, alice.UserId) && hub.IsWatched(spaceId, bob.UserId));
    }

    private async Task<List<UserSignal>> Follow(ApiClient client, Guid spaceId)
    {
        var api = new DroverApi(NewRelay(client));
        List<UserSignal> signals = [];
        var stop = new CancellationTokenSource();
        signalStops.Add(stop);
        _ = Task.Run(async () =>
        {
            await foreach (var signal in api.WatchSignals(spaceId, cancellationToken: stop.Token))
            {
                lock (signals)
                {
                    signals.Add(signal);
                }
            }
        }, Token);
        await Task.Delay(100, Token);
        return signals;
    }

    private static List<UserSignal> Snapshot(List<UserSignal> shared)
    {
        lock (shared)
        {
            return [.. shared];
        }
    }

    private static async Task Until(Func<bool> reached)
    {
        var watch = Stopwatch.StartNew();

        while (!reached())
        {
            (watch.Elapsed < patience).Should().BeTrue("the awaited thing should happen");
            await Task.Delay(25, Token);
        }
    }

    private static async Task<T> PostFor<T>(ApiClient client, string path, object body, HttpStatusCode expected)
    {
        var response = await client.Post(path, body);
        response.StatusCode.Should().Be(expected, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    private static async Task<T> PutFor<T>(ApiClient client, string path)
    {
        var response = await client.Put(path);
        response.StatusCode.Should().Be(HttpStatusCode.OK, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    private static async Task<T> DeleteFor<T>(ApiClient client, string path)
    {
        var response = await client.Delete(path);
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

    #endregion
}
