namespace Drover.Server.Tests;

/// <summary>
/// What a message a bot wrote on its own carries in the conversation, and the two answers a person can give it: whether
/// it was useful, and putting it down. Both belong to the person it was written to and to nobody else.
/// </summary>
public sealed class OutreachApiTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Private Fields

    private const string Said = "The sample review is at ten.";

    #endregion

    #region Overrides

    protected override void ConfigureServices(IServiceCollection services) =>
        services.AddSingleton<IModelClientProvider>(_ => new ScriptedModelProvider(new ScriptedModel()));

    #endregion

    #region What A Message Carries

    [Fact]
    public async Task A_message_the_bot_wrote_on_its_own_says_what_it_is_and_another_message_says_nothing()
    {
        var (client, alice, thread, bot) = await Start();
        var said = await Reach(alice, thread, bot, OutreachKind.OpenLoop, Said);
        var plain = await Plain(alice, thread, bot, "A plain reply.");

        var listed = await GetFor<List<MessageResponse>>(client, $"{Space(alice.SpaceId)}/threads/{thread}/messages");

        listed.Single(message => message.Id == said.MessageId).Outreach.Should().Be(new OutreachResponse("open_loop", "sent", null, null));
        listed.Single(message => message.Id == plain).Outreach.Should().BeNull();
    }

    [Fact]
    public async Task A_prepared_draft_names_the_conversation_that_holds_its_approval_card()
    {
        var (client, alice, thread, bot) = await Start();
        var holder = Guid.CreateVersion7();
        var said = await Reach(alice, thread, bot, OutreachKind.DraftReady, "A draft waits for your approval.", draftThread: holder);

        var listed = await GetFor<List<MessageResponse>>(client, $"{Space(alice.SpaceId)}/threads/{thread}/messages");

        listed.Single(message => message.Id == said.MessageId).Outreach.Should().Be(new OutreachResponse("draft_ready", "sent", null, holder));
    }

    #endregion

    #region Answers

    [Fact]
    public async Task Useful_and_less_of_this_are_saved_and_the_same_answer_can_be_taken_back()
    {
        var (client, alice, thread, bot) = await Start();
        var said = await Reach(alice, thread, bot, OutreachKind.HeadsUp, Said);
        var api = Api(client);

        var useful = await api.GiveOutreachFeedback(alice.SpaceId, thread, said.MessageId!.Value, "useful", Token);
        var less = await api.GiveOutreachFeedback(alice.SpaceId, thread, said.MessageId!.Value, "less_of_this", Token);
        var listed = await GetFor<List<MessageResponse>>(client, $"{Space(alice.SpaceId)}/threads/{thread}/messages");
        var back = await api.GiveOutreachFeedback(alice.SpaceId, thread, said.MessageId!.Value, null, Token);

        useful.Feedback.Should().Be("useful");
        less.Feedback.Should().Be("less_of_this");
        listed.Single(message => message.Id == said.MessageId).Outreach!.Feedback.Should().Be("less_of_this");
        back.Feedback.Should().BeNull();
    }

    [Fact]
    public async Task An_answer_that_is_not_one_of_the_two_is_refused()
    {
        var (client, alice, thread, bot) = await Start();
        var said = await Reach(alice, thread, bot, OutreachKind.HeadsUp, Said);

        var response = await client.Put(
            $"{Space(alice.SpaceId)}/threads/{thread}/messages/{said.MessageId!.Value}/outreach/feedback",
            new OutreachFeedbackRequest("love"));

        response.StatusCode.Should().Be(HttpStatusCode.BadRequest);
    }

    [Fact]
    public async Task Not_now_puts_the_message_down_and_leaves_the_topic_alone()
    {
        var (client, alice, thread, bot) = await Start();
        var said = await Reach(alice, thread, bot, OutreachKind.OpenLoop, "You promised Sam the sample notes.", reference: "plan:7");

        var put = await Api(client).DismissOutreach(alice.SpaceId, thread, said.MessageId!.Value, stopReminding: false, Token);

        put.State.Should().Be("dismissed");
        var settings = await GetFor<BotInitiativeResponse>(client, $"{Space(alice.SpaceId)}/bots/{bot}/initiative");
        settings.MutedTopics.Should().BeEmpty();
    }

    [Fact]
    public async Task Stop_reminding_me_puts_it_down_and_adds_its_topic_to_the_persons_muted_topics()
    {
        var (client, alice, thread, bot) = await Start();
        var said = await Reach(alice, thread, bot, OutreachKind.OpenLoop, "You promised Sam the sample notes.", reference: "plan:7");

        var put = await Api(client).DismissOutreach(alice.SpaceId, thread, said.MessageId!.Value, stopReminding: true, Token);

        put.State.Should().Be("dismissed");
        var settings = await GetFor<BotInitiativeResponse>(client, $"{Space(alice.SpaceId)}/bots/{bot}/initiative");
        settings.MutedTopics.Should().Equal("plan:7");
    }

    #endregion

    #region Whose It Is

    [Fact]
    public async Task A_message_that_is_not_outreach_or_not_in_that_thread_is_not_found()
    {
        var (client, alice, thread, bot) = await Start();
        var said = await Reach(alice, thread, bot, OutreachKind.HeadsUp, Said);
        var plain = await Plain(alice, thread, bot, "A plain reply.");
        var other = (await PostFor<ThreadSummary>(client, $"{Space(alice.SpaceId)}/bots/{bot}/threads", new CreateThreadRequest("Side"), HttpStatusCode.Created)).Id;

        var notOutreach = await client.Put($"{Space(alice.SpaceId)}/threads/{thread}/messages/{plain}/outreach/feedback", new OutreachFeedbackRequest("useful"));
        var wrongThread = await client.Put($"{Space(alice.SpaceId)}/threads/{other}/messages/{said.MessageId!.Value}/outreach/feedback", new OutreachFeedbackRequest("useful"));
        var dismissWrongThread = await client.Post($"{Space(alice.SpaceId)}/threads/{other}/messages/{said.MessageId!.Value}/outreach/dismiss", new OutreachDismissRequest(false));

        notOutreach.StatusCode.Should().Be(HttpStatusCode.NotFound);
        wrongThread.StatusCode.Should().Be(HttpStatusCode.NotFound);
        dismissWrongThread.StatusCode.Should().Be(HttpStatusCode.NotFound);
    }

    [Fact]
    public async Task Another_person_cannot_answer_for_someone_elses_outreach()
    {
        var (_, alice, thread, bot) = await Start();
        var said = await Reach(alice, thread, bot, OutreachKind.HeadsUp, Said);
        var bob = await SeedMember(alice.SpaceId, "bob", MembershipRole.Admin);
        var asBob = await SignIn(bob.Email, bob.Password);

        var feedback = await asBob.Put($"{Space(alice.SpaceId)}/threads/{thread}/messages/{said.MessageId!.Value}/outreach/feedback", new OutreachFeedbackRequest("useful"));
        var dismiss = await asBob.Post($"{Space(alice.SpaceId)}/threads/{thread}/messages/{said.MessageId!.Value}/outreach/dismiss", new OutreachDismissRequest(true));

        feedback.StatusCode.Should().Be(HttpStatusCode.NotFound, "the main conversation is private to the person it is with");
        dismiss.StatusCode.Should().Be(HttpStatusCode.NotFound);
        await using var scope = Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(alice.SpaceId, alice.UserId);
        await using var tenant = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        var stored = await scope.ServiceProvider.GetRequiredService<DroverDbContext>().Outreach.AsNoTracking().SingleAsync(Token);
        stored.Feedback.Should().BeNull();
        stored.State.Should().Be(OutreachState.Sent);
    }

    #endregion

    #region Test Data And Calls

    private DroverApi Api(ApiClient client) => new(NewRelay(client)) { AntiforgeryToken = client.Cookie("XSRF-TOKEN") };

    private static string Space(Guid spaceId) => $"/api/spaces/{spaceId}";

    private async Task<ApiClient> SignIn(string email, string password)
    {
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        return client;
    }

    /// <summary>A person, their signed in client, their main conversation with a bot, and the bot.</summary>
    private async Task<(ApiClient Client, (string Email, string Password, Guid UserId, Guid SpaceId) Alice, Guid Thread, Guid Bot)> Start()
    {
        var alice = await SeedPerson($"alice{Guid.NewGuid().ToString("N")[..6]}");
        var client = await SignIn(alice.Email, alice.Password);
        var connection = await PostFor<ModelConnectionSummary>(
            client,
            $"{Space(alice.SpaceId)}/model-connections",
            new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, "Scripted", null, null, "scripted"),
            HttpStatusCode.Created);
        var bot = await PostFor<BotSummary>(
            client,
            $"{Space(alice.SpaceId)}/bots",
            new CreateBotRequest("Helper", "Answer briefly.", connection.Id, null),
            HttpStatusCode.Created);
        var response = await client.Put($"{Space(alice.SpaceId)}/bots/{bot.Id}/main-thread");
        response.StatusCode.Should().Be(HttpStatusCode.OK, await response.Content.ReadAsStringAsync(Token));
        var main = (await response.Content.ReadFromJsonAsync<ThreadSummary>(Token))!;
        return (client, alice, main.Id, bot.Id);
    }

    /// <summary>Stores a message the bot wrote on its own in the conversation, with what the person is told about it.</summary>
    private async Task<OutreachItem> Reach(
        (string Email, string Password, Guid UserId, Guid SpaceId) alice,
        Guid thread,
        Guid bot,
        OutreachKind kind,
        string text,
        string? reference = null,
        Guid? draftThread = null)
    {
        var item = new OutreachItem
        {
            SpaceId = alice.SpaceId,
            BotId = bot,
            AudienceUserId = alice.UserId,
            Kind = kind,
            Text = text,
            Ref = reference,
            Fingerprint = Guid.NewGuid().ToString("N"),
            State = OutreachState.Sent,
            DraftThreadId = draftThread,
        };
        await InSpace(alice, async (db, messages) =>
        {
            var main = await db.Threads.SingleAsync(found => found.Id == thread, Token);
            var message = new Message
            {
                Role = MessageRole.Assistant,
                AuthorBotId = bot,
                Mark = MessageMark.Initiative,
                Parts = [new TextPart(text)],
            };
            await messages.AppendMessages(main, [message], Token);
            item.MessageId = message.Id;
            db.Outreach.Add(item);

            // A bot only reaches out to a person who has settings for it.
            if (!await db.BotInitiative.AnyAsync(found => found.BotId == bot, Token))
            {
                db.BotInitiative.Add(new BotInitiative
                {
                    BotId = bot,
                    AudienceUserId = alice.UserId,
                    Level = InitiativeLevel.Draft,
                    UpdatedAt = DateTimeOffset.UtcNow,
                });
            }
        });
        return item;
    }

    private async Task<Guid> Plain((string Email, string Password, Guid UserId, Guid SpaceId) alice, Guid thread, Guid bot, string text)
    {
        var message = new Message { Role = MessageRole.Assistant, AuthorBotId = bot, Parts = [new TextPart(text)] };
        await InSpace(alice, async (db, messages) =>
        {
            var main = await db.Threads.SingleAsync(found => found.Id == thread, Token);
            await messages.AppendMessages(main, [message], Token);
        });
        return message.Id;
    }

    private async Task InSpace(
        (string Email, string Password, Guid UserId, Guid SpaceId) person,
        Func<DroverDbContext, MessageRepository, Task> work)
    {
        await using var scope = Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(person.SpaceId, person.UserId);
        await using var tenant = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        var db = scope.ServiceProvider.GetRequiredService<DroverDbContext>();
        await work(db, scope.ServiceProvider.GetRequiredService<MessageRepository>());
        await db.SaveChangesAsync(Token);
        await tenant.Commit(Token);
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
}
