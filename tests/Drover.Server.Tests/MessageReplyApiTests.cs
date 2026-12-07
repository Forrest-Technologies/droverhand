namespace Drover.Server.Tests;

/// <summary>Reply snapshots and their access checks through the API and real tenant policies.</summary>
public sealed class MessageReplyApiTests(PostgresServer postgres) : ToolServerTestBase(postgres)
{
    #region Public Methods

    [Fact]
    public async Task A_reply_to_a_bot_message_stores_the_quote_and_returns_it()
    {
        var scene = await Prepare();
        var sent = await Reply(scene, scene.BotReply);
        var quote = sent.Message.Parts.Single(part => part.Kind is "quote");

        quote.QuotedMessageId.Should().Be(scene.BotReply.Id);
        quote.Author.Should().Be("Helper");
        quote.QuotedAuthorUserId.Should().BeNull();
        quote.Text.Should().Be("Earlier answer.");
        var reloaded = await Read(scene);
        reloaded.Single(message => message.Id == sent.Message.Id).Parts.Should().Contain(quote);
    }

    [Fact]
    public async Task A_reply_to_the_persons_own_message_stores_the_quote()
    {
        var scene = await Prepare();
        var sent = await Reply(scene, scene.Question);
        var quote = sent.Message.Parts.Single(part => part.Kind is "quote");

        quote.QuotedMessageId.Should().Be(scene.Question.Id);
        quote.QuotedAuthorUserId.Should().Be(scene.UserId);
        quote.Author.Should().NotBeNullOrWhiteSpace();
        quote.Text.Should().Be("Earlier question.");
    }

    [Fact]
    public async Task A_quote_from_another_thread_or_space_is_refused_the_same_way()
    {
        var scene = await Prepare();
        var other = await SeedPerson("other");
        var otherClient = await SignIn(other.Email, other.Password);
        var bot = await CreateBot(otherClient, other.SpaceId);
        var thread = await PostFor<ThreadSummary>(otherClient, $"/api/spaces/{other.SpaceId}/bots/{bot.Id}/threads", new CreateThreadRequest(null));
        var sent = await PostFor<SendMessageResponse>(otherClient, $"/api/spaces/{other.SpaceId}/threads/{thread.Id}/messages", new SendMessageRequest("Private words"));
        var otherThread = await PostFor<ThreadSummary>(scene.Client, $"/api/spaces/{scene.SpaceId}/bots/{scene.BotId}/threads", new CreateThreadRequest(null));
        var sameSpace = await PostFor<SendMessageResponse>(scene.Client, $"/api/spaces/{scene.SpaceId}/threads/{otherThread.Id}/messages", new SendMessageRequest("Other thread words"));

        QuoteRequest[] requests =
        [
            new QuoteRequest(scene.ThreadId, Guid.NewGuid()),
            new QuoteRequest(scene.ThreadId, sent.Message.Id),
            new QuoteRequest(otherThread.Id, sameSpace.Message.Id),
            new QuoteRequest(scene.ThreadId, sameSpace.Message.Id),
        ];
        foreach (var quote in requests)
        {
            var refused = await scene.Client.Post(MessagePath(scene), new SendMessageRequest("Reply", Quote: quote));
            refused.StatusCode.Should().Be(HttpStatusCode.BadRequest);
            var body = await refused.Content.ReadAsStringAsync(Token);
            body.Should().Contain("This message cannot be replied to.").And.NotContain("Private words").And.NotContain("Other thread words");
        }
    }

    [Fact]
    public async Task A_quote_of_a_pending_withheld_shelved_or_deleted_message_is_refused()
    {
        var scene = await Prepare();
        string[] states = ["pending", "withheld", "shelved", "deleted"];
        foreach (var state in states)
        {
            await Alter(scene, message =>
            {
                message.Position = state is "pending" ? null : scene.Question.Position;
                message.Withheld = state is "withheld";
                message.ShelvedAt = state is "shelved" or "deleted" ? DateTimeOffset.UtcNow : null;
                message.DeletedAt = state is "deleted" ? DateTimeOffset.UtcNow : null;
            });
            var refused = await scene.Client.Post(MessagePath(scene), new SendMessageRequest("Reply", Quote: new(scene.ThreadId, scene.Question.Id)));
            refused.StatusCode.Should().Be(HttpStatusCode.BadRequest);
            (await refused.Content.ReadAsStringAsync(Token)).Should().Contain("This message cannot be replied to.");
        }
    }

    [Fact]
    public async Task A_quote_with_a_card_answer_is_refused()
    {
        var scene = await Prepare();
        var refused = await scene.Client.Post(MessagePath(scene), new SendMessageRequest(null,
            Answer: new CardAnswer(Guid.NewGuid(), Choices: [0]), Quote: new(scene.ThreadId, scene.Question.Id)));

        refused.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await refused.Content.ReadAsStringAsync(Token)).Should().Contain("Only answer the fields shown on this card.");
    }

    [Fact]
    public async Task Edit_and_resend_and_edit_text_only_keep_the_quote()
    {
        var scene = await Prepare();
        var sent = await Reply(scene, scene.Question);
        var expected = sent.Message.Parts.Single(part => part.Kind is "quote");
        await WaitForRun(scene.Client, scene.SpaceId, sent.Run.Id);
        var edited = await PostFor<SendMessageResponse>(scene.Client, $"{MessagePath(scene)}/{sent.Message.Id}/edit", new EditMessageRequest("Edited reply"));
        edited.Message.Parts.Should().Contain(expected);
        await WaitForRun(scene.Client, scene.SpaceId, edited.Run.Id);
        // Only a pending person's message may be changed in place.
        await Alter(scene, message => message.Position = null, edited.Message.Id);
        await using var scope = Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(scene.SpaceId, scene.UserId);
        var service = scope.ServiceProvider.GetRequiredService<RunService>();
        var changed = await service.ChangeText(scene.ThreadId, edited.Message.Id, "Changed", null, scene.UserId, Token);
        changed.Outcome.Should().Be(MessageChangeOutcome.Done);
        changed.Message!.ToResponse().Parts.Should().Contain(expected);
    }

    [Fact]
    public async Task The_quote_survives_reload_after_the_source_is_deleted()
    {
        var scene = await Prepare();
        var sent = await Reply(scene, scene.Question);
        await WaitForRun(scene.Client, scene.SpaceId, sent.Run.Id);
        var deleted = await scene.Client.Delete($"{MessagePath(scene)}/{scene.Question.Id}");
        deleted.IsSuccessStatusCode.Should().BeTrue(await deleted.Content.ReadAsStringAsync(Token));
        var reloaded = await Read(scene);
        reloaded.Should().NotContain(message => message.Id == scene.Question.Id);
        reloaded.Single(message => message.Id == sent.Message.Id).Parts.Single(part => part.Kind is "quote")
            .Should().Be(sent.Message.Parts.Single(part => part.Kind is "quote"));
    }

    #endregion

    #region Private Methods

    private async Task<Scene> Prepare()
    {
        Script = new ScriptedModel([new TextOutput("Earlier answer.")], [new TextOutput("Done.")], [new TextOutput("Edited.")]);
        var person = await SeedPerson("reply");
        var client = await SignIn(person.Email, person.Password);
        var bot = await CreateBot(client, person.SpaceId);
        var thread = await PostFor<ThreadSummary>(client, $"/api/spaces/{person.SpaceId}/bots/{bot.Id}/threads", new CreateThreadRequest(null));
        var sent = await PostFor<SendMessageResponse>(client, $"/api/spaces/{person.SpaceId}/threads/{thread.Id}/messages", new SendMessageRequest("Earlier question."));
        await WaitForRun(client, person.SpaceId, sent.Run.Id);
        var rows = (await (await client.Get($"/api/spaces/{person.SpaceId}/threads/{thread.Id}/messages")).Content.ReadFromJsonAsync<List<MessageResponse>>(Token))!;
        return new(client, person.SpaceId, person.UserId, bot.Id, thread.Id, sent.Message, rows.Single(message => message.Role is "assistant"));
    }

    private static string MessagePath(Scene scene) => $"/api/spaces/{scene.SpaceId}/threads/{scene.ThreadId}/messages";

    private static Task<SendMessageResponse> Reply(Scene scene, MessageResponse source) =>
        PostFor<SendMessageResponse>(scene.Client, MessagePath(scene), new SendMessageRequest("My reply", Quote: new(scene.ThreadId, source.Id)));

    private static async Task<List<MessageResponse>> Read(Scene scene) =>
        (await (await scene.Client.Get(MessagePath(scene))).Content.ReadFromJsonAsync<List<MessageResponse>>(Token))!;

    private async Task Alter(Scene scene, Action<Message> change, Guid? messageId = null)
    {
        await using var scope = Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(scene.SpaceId, scene.UserId);
        await using var work = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        var db = scope.ServiceProvider.GetRequiredService<DroverDbContext>();
        change(await db.Messages.SingleAsync(message => message.Id == (messageId ?? scene.Question.Id), Token));
        await work.Commit(Token);
    }

    #endregion

    #region Nested Types

    private sealed record Scene(ApiClient Client, Guid SpaceId, Guid UserId, Guid BotId, Guid ThreadId,
        MessageResponse Question, MessageResponse BotReply);

    #endregion
}
