namespace Drover.Server.Tests;

/// <summary>
/// A message may name a bot or bring in another conversation, but only one the sender may use. The server checks the
/// span, resolves the id in the sender's space, and refuses with a plain sentence before anything is stored.
/// </summary>
public sealed class MessageReferenceTests(PostgresServer postgres) : ToolServerTestBase(postgres)
{
    #region Bot Mentions

    [Fact]
    public async Task Mentioning_a_bot_the_person_cannot_message_is_refused()
    {
        var alice = await SeedPerson("alice");
        var bob = await SeedPerson("bob");
        var aliceClient = await SignIn(alice.Email, alice.Password);
        var bobClient = await SignIn(bob.Email, bob.Password);
        var aliceBot = await CreateBot(aliceClient, alice.SpaceId);
        var bobBot = await CreateBot(bobClient, bob.SpaceId);
        var thread = await PostFor<ThreadSummary>(
            aliceClient,
            $"/api/spaces/{alice.SpaceId}/bots/{aliceBot.Id}/threads",
            new CreateThreadRequest(null));

        var refused = await aliceClient.Post(
            $"/api/spaces/{alice.SpaceId}/threads/{thread.Id}/messages",
            new SendMessageRequest(
                "Ask @Other",
                References: [new MessageReferenceRequest(MessageReferenceKinds.Bot, bobBot.Id, 4, 6)]));

        refused.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await refused.Content.ReadAsStringAsync(Token))
            .Should().Contain("You cannot mention a bot you cannot message.");
    }

    [Fact]
    public async Task A_bot_mention_the_person_can_use_is_stored_as_a_part()
    {
        Script = new ScriptedModel([new TextOutput("Done.")]);
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var bot = await CreateBot(client, alice.SpaceId);
        var thread = await PostFor<ThreadSummary>(
            client,
            $"/api/spaces/{alice.SpaceId}/bots/{bot.Id}/threads",
            new CreateThreadRequest(null));

        var sent = await PostFor<SendMessageResponse>(
            client,
            $"/api/spaces/{alice.SpaceId}/threads/{thread.Id}/messages",
            new SendMessageRequest(
                "Ask @Helper",
                References: [new MessageReferenceRequest(MessageReferenceKinds.Bot, bot.Id, 4, 7)]));

        var mention = sent.Message.Parts.Single(part => part.Kind == "bot_mention").BotMention;
        mention.Should().Be(new BotMentionPartResponse(bot.Id, "Helper"));
    }

    #endregion

    #region Thread References

    [Fact]
    public async Task Referencing_a_conversation_the_person_cannot_see_is_refused()
    {
        var alice = await SeedPerson("alice");
        var bob = await SeedMember(alice.SpaceId, "bob", MembershipRole.Member);
        var aliceClient = await SignIn(alice.Email, alice.Password);
        var bobClient = await SignIn(bob.Email, bob.Password);
        var bot = await CreateBot(aliceClient, alice.SpaceId);
        var aliceThread = await PostFor<ThreadSummary>(
            aliceClient,
            $"/api/spaces/{alice.SpaceId}/bots/{bot.Id}/threads",
            new CreateThreadRequest(null));
        var bobThread = await PostFor<ThreadSummary>(
            bobClient,
            $"/api/spaces/{alice.SpaceId}/bots/{bot.Id}/threads",
            new CreateThreadRequest("Private notes"));

        var refused = await aliceClient.Post(
            $"/api/spaces/{alice.SpaceId}/threads/{aliceThread.Id}/messages",
            new SendMessageRequest(
                "Read #Notes",
                References: [new MessageReferenceRequest(MessageReferenceKinds.Conversation, bobThread.Id, 5, 6)]));

        refused.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await refused.Content.ReadAsStringAsync(Token))
            .Should().Contain("You cannot reference a conversation you cannot see.");
    }

    [Fact]
    public async Task A_conversation_reference_the_person_can_see_is_stored_with_its_title_at_the_time()
    {
        Script = new ScriptedModel([new TextOutput("Done.")]);
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var bot = await CreateBot(client, alice.SpaceId);
        var source = await PostFor<ThreadSummary>(
            client,
            $"/api/spaces/{alice.SpaceId}/bots/{bot.Id}/threads",
            new CreateThreadRequest("Plans"));
        var thread = await PostFor<ThreadSummary>(
            client,
            $"/api/spaces/{alice.SpaceId}/bots/{bot.Id}/threads",
            new CreateThreadRequest(null));

        var sent = await PostFor<SendMessageResponse>(
            client,
            $"/api/spaces/{alice.SpaceId}/threads/{thread.Id}/messages",
            new SendMessageRequest(
                "Read #Plans",
                References: [new MessageReferenceRequest(MessageReferenceKinds.Conversation, source.Id, 5, 6)]));

        var reference = sent.Message.Parts.Single(part => part.Kind == "thread_reference").ThreadReference;
        reference.Should().Be(new ThreadReferencePartResponse(source.Id, "Plans", false));
    }

    [Fact]
    public async Task A_reference_that_does_not_match_the_text_is_refused()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var bot = await CreateBot(client, alice.SpaceId);
        var thread = await PostFor<ThreadSummary>(
            client,
            $"/api/spaces/{alice.SpaceId}/bots/{bot.Id}/threads",
            new CreateThreadRequest(null));

        var refused = await client.Post(
            $"/api/spaces/{alice.SpaceId}/threads/{thread.Id}/messages",
            new SendMessageRequest(
                "Ask @Helper",
                References: [new MessageReferenceRequest(MessageReferenceKinds.Bot, bot.Id, 4, 40)]));

        refused.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await refused.Content.ReadAsStringAsync(Token))
            .Should().Contain("A reference does not match the message text.");
    }

    #endregion
}
