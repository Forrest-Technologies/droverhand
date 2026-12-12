namespace Drover.Data.Tests;

/// <summary>Literal bot search stays inside the active shown conversation and the tenant policies.</summary>
[Collection(PostgresFixtureDefinition.Name)]
public sealed class BotConversationSearchTests(PostgresFixture postgres)
{
    #region Public Methods

    [Fact]
    public async Task Searches_only_current_thread_escapes_wildcards_excludes_shelved_and_isolates_spaces()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var threadA = await SeedConversation(provider, world.SpaceA, world.UserA1);
        var threadB = await SeedConversation(provider, world.SpaceB, world.UserB1);

        await using var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        var repository = new MessageRepository(session.Db);
        var page = await repository.ListConversationMessages(threadA, null, 100, true, Token);
        var found = await repository.SearchConversationMessages(
            threadA,
            ["100%", "under_score"],
            false,
            null,
            10,
            100,
            Token);
        var otherSpace = await repository.SearchConversationMessages(
            threadB,
            ["100%", "under_score"],
            false,
            null,
            10,
            100,
            Token);
        await session.Commit();
        await using var otherPersonSession = await TenantSession.Open(provider, world.SpaceA, world.UserA2);
        var otherPerson = await new MessageRepository(otherPersonSession.Db).SearchConversationMessages(
            threadA,
            ["100%", "under_score"],
            false,
            null,
            10,
            100,
            Token);

        page.Messages.Select(message => message.Position).Should().Equal(1, 2, 5, 6, 7);
        found.Matches.Should().ContainSingle().Which.Position.Should().Be(1);
        found.Matches[0].Text.Should().Contain("100% under_score");
        otherSpace.Matches.Should().BeEmpty("row-level security hides another space even when its thread id is known");
        otherPerson.Matches.Should().BeEmpty("row-level security hides another person's private thread");
    }

    [Fact]
    public async Task Search_continues_past_five_thousand_visible_messages()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var thread = await SeedConversation(provider, world.SpaceA, world.UserA1, 5_000);
        await using var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        var repository = new MessageRepository(session.Db);

        var first = await repository.SearchConversationMessages(thread, ["literal"], false, null, 8, 5_000, Token);
        var second = await repository.SearchConversationMessages(
            thread,
            ["literal"],
            false,
            first.SearchedBackTo,
            8,
            5_000,
            Token);

        first.Matches.Should().BeEmpty();
        first.SearchedBackTo.Should().Be(8);
        first.More.Should().BeTrue();
        second.Matches.Should().ContainSingle().Which.Position.Should().Be(1);
        second.More.Should().BeFalse();
    }

    #endregion

    #region Test Setup

    private static CancellationToken Token => TestContext.Current.CancellationToken;

    private static async Task<Guid> SeedConversation(
        IServiceProvider provider,
        Guid spaceId,
        Guid userId,
        int extraMessages = 0)
    {
        await using var session = await TenantSession.Open(provider, spaceId, userId);
        var connection = CoreRows.NewConnection();
        var bot = CoreRows.NewBot(connection);
        session.Db.ModelConnections.Add(connection);
        CoreRows.AddBot(session.Db, bot, []);
        var thread = new ChatThread
        {
            BotId = bot.Id,
            OwnerUserId = userId,
            AudienceUserId = userId,
            LastActivityAt = DateTimeOffset.UtcNow,
        };
        session.Db.Threads.Add(thread);
        Message[] messages =
        [
            Message(MessageRole.User, "literal 100% under_score"),
            Message(MessageRole.Assistant, "ordinary words"),
            Message(MessageRole.Assistant, "100% under_score withheld", withheld: true),
            Message(MessageRole.Assistant, "100% under_score shelved", shelved: true),
            new()
            {
                Role = MessageRole.Assistant,
                CreatedAt = DateTimeOffset.UtcNow,
                Parts = [new ReasoningPart("100% under_score reasoning"), new TextPart("visible words")],
            },
            Message(MessageRole.User, "1000 under_score"),
            Message(MessageRole.User, "100% underXscore"),
            .. Enumerable.Range(0, extraMessages).Select(index => Message(MessageRole.User, $"row {index}")),
        ];
        var repository = new MessageRepository(session.Db);
        await repository.AppendMessages(thread, messages, Token);
        repository.AddPending(thread, Message(MessageRole.User, "100% under_score pending"));
        await session.Commit();
        return thread.Id;
    }

    private static Message Message(MessageRole role, string text, bool withheld = false, bool shelved = false) =>
        new()
        {
            Role = role,
            CreatedAt = DateTimeOffset.UtcNow,
            Parts = [new TextPart(text)],
            Withheld = withheld,
            ShelvedAt = shelved ? DateTimeOffset.UtcNow : null,
        };

    #endregion
}
